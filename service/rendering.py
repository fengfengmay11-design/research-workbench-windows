"""Render a confirmed model reply into user-requested, locally owned files."""
from io import BytesIO
import os
from pathlib import Path, PureWindowsPath
from xml.sax.saxutils import escape

from .client_results import atomic_output
from .protocol import require

FORMATS = frozenset({'docx', 'pdf', 'txt', 'md'})


def render(body, fmt):
    if fmt in ('txt', 'md'):
        return body.encode('utf-8')
    output = BytesIO()
    if fmt == 'docx':
        from docx import Document
        from docx.oxml.ns import qn
        document = Document()
        normal = document.styles['Normal']
        normal.font.name = 'Microsoft YaHei'
        normal._element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
        for line in body.splitlines():
            document.add_paragraph(line)
        document.save(output)
    elif fmt == 'pdf':
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate
        font = 'STSong-Light'
        font_dir = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        for name in ('simhei.ttf', 'simsun.ttc', 'msyh.ttc'):
            candidate = font_dir / name
            if candidate.is_file():
                pdfmetrics.registerFont(TTFont('WorkbenchCJK', str(candidate)))
                font = 'WorkbenchCJK'
                break
        if font == 'STSong-Light':
            pdfmetrics.registerFont(UnicodeCIDFont(font))
        style = ParagraphStyle('Body', fontName=font, fontSize=11, leading=17,
                               wordWrap='CJK', splitLongWords=1, spaceAfter=3)
        paragraphs = [Paragraph(escape(line) or '&#160;', style) for line in body.splitlines()]
        SimpleDocTemplate(output, pagesize=A4, title='研究工作台').build(paragraphs)
    else:
        raise ValueError('不支持此导出格式。')
    return output.getvalue()


def attachments(attempt, body):
    env = attempt['envelope']
    formats = env.get('requested_formats', [])
    names = list(env.get('expected_files', []))
    if not formats and not names:
        return []
    require(set(formats) <= FORMATS, '此版本支持 Word、PDF、Markdown 和纯文本。')
    for fmt in formats:
        if not any(n.lower().endswith('.' + fmt) for n in names):
            names.append('回复.' + fmt)
    items = []
    for name in names:
        if name == 'report.md':
            continue
        path = PureWindowsPath(name)
        fmt = path.suffix.lower().lstrip('.')
        require(name == path.name and fmt in FORMATS and not path.is_reserved()
                and ':' not in name and len(name) < 160, '交付物名称或格式不受支持。')
        atomic_output(Path(attempt['directory'])/'outputs', name, render(body, fmt))
        items.append(dict(path=name, format=fmt, purpose='本轮正文'))
    return items
