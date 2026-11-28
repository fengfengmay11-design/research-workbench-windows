"""Detect file deliverables in chat requests and materialize common documents.

The workbench never asks a model to invent binary bytes. When a user asks for
PDF/Word and the agent only returns text, the service renders the confirmed
reply into real documents with macOS' built-in converters. Other files created
by file-capable agents are collected from the attempt's outputs directory.
"""
import csv
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import uuid
import zipfile
from pathlib import Path

from .protocol import Problem, require

# Keep in sync with the manifest's deliverables.allowed_formats.
ALLOWED_FORMATS = (
    'md', 'txt', 'json', 'csv', 'pdf', 'docx', 'png', 'jpg', 'xlsx', 'pptx',
    'py', 'js', 'jsx', 'ts', 'tsx', 'html', 'css', 'sh', 'java', 'go', 'rs',
    'c', 'cpp', 'h', 'sql', 'xml', 'yaml', 'yml', 'toml', 'tex',
)
DOCUMENT_FORMATS = frozenset({'pdf', 'docx'})
# Office/PDF containers must be real archives or PDF streams. A model that
# hand-writes "[Content_Types].xml ... PK" into a .docx creates a text file
# that WPS happily opens as garbage; never present those as generated files.
BINARY_FORMATS = frozenset({'pdf', 'docx', 'xlsx', 'pptx'})
OFFICE_ROOTS = {
    'docx': ('[Content_Types].xml', 'word/document.xml'),
    'xlsx': ('[Content_Types].xml', 'xl/workbook.xml'),
    'pptx': ('[Content_Types].xml', 'ppt/presentation.xml'),
}
MAX_ARTIFACTS = 30
MAX_FILE_SIZE = 32 * 1024 * 1024

_ACTION_WORDS = (
    '生成', '创建', '制作', '写一个', '写个', '给我', '来一份', '导出', '保存', '产出',
    '发我', '做个', '做一份', '写一份', '输出', 'build', 'create', 'generate', 'export',
    'save', 'write', 'make',
)
_FORMAT_PATTERNS = {
    'txt': ('.txt', 'txt 文件', 'txt文件'),
    'pdf': ('pdf',),
    'docx': ('word', 'docx', '.doc', 'word文档', 'word 文档', '微软文档'),
    'xlsx': ('xlsx', 'excel', '电子表格', '表格文件'),
    'pptx': ('pptx', 'ppt', '演示文稿', '幻灯片文件'),
    'md': ('markdown', '.md'),
    'csv': ('csv',),
    'json': ('json',),
    'py': ('python', '.py'),
    'js': ('javascript', '.js'),
    'ts': ('typescript', '.ts'),
    'html': ('html', '.htm', '网页文件'),
    'css': ('css',),
    'java': ('java',),
    'go': ('golang', '.go'),
    'rs': ('rust', '.rs'),
    'sh': ('shell', '.sh'),
    'sql': ('sql',),
    'code': ('源代码', '源码', '代码文件', '脚本文件', 'source code'),
}


def _mentions(value, token):
    # ASCII tokens need ASCII-aware boundaries: Chinese neighbours such as
    # "的pdf" are valid, while "password" must not imply a Word document.
    if token.isascii() and token[:1].isalnum() and token[-1:].isalnum():
        return re.search(r'(?<![A-Za-z0-9])' + re.escape(token) + r'(?![A-Za-z0-9])', value) is not None
    return token in value


def detect_requested_formats(message):
    """Return normalized output formats explicitly requested in a chat message.

    Only messages with a creation verb count: asking "what is PDF?" must not
    silently produce a PDF. The result is intentionally conservative; agents
    can still create any other allowed format when the request is unambiguous.
    """
    if not isinstance(message, str) or not message.strip():
        return []
    value = message.lower()
    if not any(word in value for word in _ACTION_WORDS):
        return []
    if re.search(r'(不要|不用|别|无需|不需要).{0,8}(生成|创建|写|做|导出|保存|文件|文档)', value):
        return []
    # Formats mentioned before the requested operation frequently describe input files.
    action = re.search('|'.join(re.escape(word) for word in _ACTION_WORDS), value)
    value = value[action.end():]
    if re.search(r'(只|直接).{0,5}(回复|回答|显示).{0,5}(json|csv)|不(要|用|需要).{0,3}(附件|文件)', value):
        return []
    found = set()
    for fmt, patterns in _FORMAT_PATTERNS.items():
        if any(_mentions(value, pattern) for pattern in patterns):
            found.add('py' if fmt == 'code' else fmt)
    # A plain "文档" request is delivered as an editable Word document.
    if not found and '文档' in value and not re.search(r'(根据|参考|读取|分析).{0,30}文档', value):
        found.add('docx')
    return [fmt for fmt in ALLOWED_FORMATS if fmt in found][:MAX_ARTIFACTS]


def requested_filenames(message):
    """Bind an explicit output basename following a delivery verb, excluding input references."""
    verbs = r'生成|创建|导出(?:为)?|保存为|另存为|命名为|文件名为|写入|输出(?:为)?|\bcreate|\bsave as|\bexport to|\bwrite'
    extensions = '|'.join(ALLOWED_FORMATS)
    name = rf'[`"“「]?([\w.-]+\.(?:{extensions}))(?![a-zA-Z0-9_./])[`"”」]?'
    first = re.compile(rf'(?:{verbs})\s*(?:(?:一个|一份)?(?:名为|叫作|叫做)\s*)?{name}', re.I)
    more = re.compile(rf'\s*(?:、|和|及|与|,|，|\band\b)\s*{name}', re.I)
    names = []
    for match in first.finditer(message):
        if re.search(r'(不要|无需|不用|不需要|别|do not|don.t)\s*$', message[:match.start()], re.I):
            continue
        group = match
        while group:
            filename = group[1]
            if not filename.startswith('.') and filename not in names:
                names.append(filename)
            group = more.match(message, group.end())
    return names


def check_delivery(result, envelope):
    """Compare the submitted inventory with the user's explicit deliverables."""
    if 'expected_files' not in envelope or result['outcome'] != 'complete':
        return result
    paths = {a['path'] for a in result['artifacts']}
    formats = {a['format'] for a in result['artifacts'] if a['path'] != 'report.md'}
    if 'report.md' in envelope.get('expected_files', []) and 'report.md' in paths:
        formats.add('md')
    missing = [name for name in envelope.get('expected_files', []) if name not in paths]
    for fmt in envelope.get('requested_formats', []):
        if fmt not in formats and not any(name.lower().endswith('.' + fmt) for name in missing):
            missing.append(fmt.upper())
    if not missing:
        return result
    reason = '缺少本轮要求的交付物：' + '、'.join(missing)
    result = {**result, 'outcome': 'partial', 'errors': [*result['errors'], {'code': 'missing_delivery', 'message': reason}]}
    # Receipt of text cannot establish that all required files were delivered.
    if envelope.get('conversation_input'):
        checks = [dict(row, status='unknown', basis=reason) for row in result['validation']]
        result['validation'] = checks
    return result


