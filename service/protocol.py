"""Workbench-owned 0.1 exchange protocol. Never interpret sources as commands."""
import hashlib
import json
import os
import re
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

VERSION = '0.1'
COST_POLICY = {'existing_account_only': True, 'allow_paid_api': False, 'allow_credit_purchase': False}
TASK_TYPES = {'collect', 'extract', 'analyze', 'verify', 'report'}
DEFAULT_AGENTS = ('codex', 'workbuddy', 'doubao')
PROJECT_AGENTS = (*DEFAULT_AGENTS, 'qianwen', 'deepseek_harness')
CLIENT_AGENTS = frozenset(PROJECT_AGENTS) - {'codex'}
ADAPTERS = {*PROJECT_AGENTS, 'sample'}
TERMINAL = {'succeeded', 'failed', 'cancelled'}
TRANSITIONS = {
    'queued': {'awaiting_start', 'waiting', 'cancelled'},
    'awaiting_start': {'running', 'waiting', 'reconciling', 'verifying', 'cancel_requested'},
    'running': {'verifying', 'waiting', 'reconciling', 'cancel_requested', 'failed', 'cancelled'},
    'waiting': {'queued', 'awaiting_start', 'reconciling', 'cancel_requested', 'verifying', 'cancelled'},
    'reconciling': {'running', 'verifying', 'failed', 'cancelled', 'cancel_requested', 'waiting'},
    'verifying': {'succeeded', 'failed', 'reconciling', 'cancel_requested', 'cancelled'},
    'cancel_requested': {'cancelled', 'verifying', 'reconciling', 'failed'},
    'failed': {'queued', 'verifying'}, 'cancelled': {'queued'}, 'succeeded': set(),
}

class Problem(Exception):
    def __init__(self, message, code='invalid', status=400):
        super().__init__(message)
        self.code, self.status = code, status

def require(condition, message, code='invalid', status=400):
    if not condition:
        raise Problem(message, code, status)

def now():
    return datetime.now(timezone.utc).isoformat()

def external_id(value):
    return isinstance(value, str) and re.fullmatch(r'external_[a-f0-9]{20}', value) is not None


def uid(prefix):
    return prefix + '_' + uuid.uuid4().hex[:20]

def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def text(value, label, limit=20000):
    require(isinstance(value, str) and bool(value.strip()) and len(value) <= limit, f'{label}不能为空，且长度不能超过 {limit}。')
    return value.strip()

def version(data):
    require(data.get('schema_version') == VERSION, '不支持此任务包协议版本。', 'schema_version')

def safe_relative(value):
    require(isinstance(value, str) and value and '\x00' not in value and '\\' not in value, '产物路径无效。', 'path')
    p = PurePosixPath(value)
    require(not p.is_absolute() and '..' not in p.parts and p.parts and str(p) == value, '仅允许规范化的相对路径，禁止目录上跳。', 'path')
    return p

def read_controlled(root, relative, limit=32 * 1024 * 1024):
    """Use directory FDs + O_NOFOLLOW at every component, avoiding symlink TOCTOU."""
    parts = safe_relative(relative).parts
    if os.name == "nt":
        from .windows_io import read_file
        return read_file(root, parts, limit)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, 'rb') as f:
            st = os.fstat(f.fileno())
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, '只接受普通文件，不接受链接或设备。', 'path')
            require(st.st_size <= limit, '单个产物超过 32 MB。', 'size')
            content = f.read(limit + 1)
            require(len(content) <= limit, '产物过大。', 'size')
            return content
    except OSError as e:
        raise Problem('产物不存在或包含不允许的链接。', 'path') from e
    finally:
        os.close(fd)

def ensure_dir(path):
    """mkdir(exist_ok=True) wrapper that also works under host-mediated sandboxes."""
    path = Path(path)
    if not path.exists():
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            require(path.is_dir(), '目标路径不是文件夹。', 'path')
    return path


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def redact(value):
    if isinstance(value, dict):
        return {k: ('[REDACTED]' if re.search(r'password|secret|authorization|api.?key|access.?token|refresh.?token', k, re.I) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return re.sub(r'(?i)(bearer\s+\S+|sk-[A-Za-z0-9_-]{12,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)', '[REDACTED]', value)
    return value

def result_template(envelope):
    return {
        **{k: envelope[k] for k in ['schema_version', 'project_id', 'task_id', 'attempt_id', 'lease_epoch']},
        'adapter_id': envelope['assignment']['adapter_id'],
        'account_ref': envelope['assignment']['account_ref'], 'actual_model': 'unknown',
        'outcome': 'complete', 'started_at': now(), 'ended_at': now(),
        'context_revision': envelope['context_snapshot']['revision'],
        'artifacts': [{'path': 'report.md', 'format': 'md', 'purpose': '任务成果'}],
        'evidence_updates': [], 'claim_updates': [], 'changes': [],
        'validation': [{'id': c['id'], 'status': 'unknown', 'basis': '待执行者填写'} for c in envelope['acceptance_criteria']],
        'usage': {'value': None, 'unit': 'unknown', 'source': 'manual', 'collected_at': now(), 'coverage': 'this_attempt', 'reason': '客户端未提供'},
        'side_effects': [], 'errors': [], 'checkpoint_ref': None, 'handoff_ref': None,
    }

def validate_result(result, envelope):
    require(isinstance(result, dict), '结果清单必须是 JSON 对象。')
    version(result)
    for key in ['project_id', 'task_id', 'attempt_id', 'lease_epoch']:
        require(result.get(key) == envelope[key], f'结果身份不匹配：{key}。', 'identity')
    for key in ['adapter_id', 'account_ref']:
        require(result.get(key) == envelope['assignment'][key], f'执行者不匹配：{key}。', 'identity')
    require(result.get('context_revision') == envelope['context_snapshot']['revision'], '结果快照与派发时不符。', 'revision')
    require(result.get('outcome') in {'complete', 'partial', 'error', 'cancelled'}, 'outcome 无效。')
    text(result.get('actual_model'), '实际模型（未知请填 unknown）', 200)
    dates = []
    for key in ['started_at', 'ended_at']:
        try:
            dt = datetime.fromisoformat(result[key].replace('Z', '+00:00'))
            require(dt.tzinfo is not None, '时间必须包含时区。')
            dates.append(dt)
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            raise Problem(f'{key} 必须为带时区的 ISO 时间。') from e
    require(dates[1] >= dates[0], '结束时间早于开始时间。')
    for key in ['artifacts', 'evidence_updates', 'claim_updates', 'changes', 'validation', 'side_effects', 'errors']:
        require(isinstance(result.get(key), list), f'{key} 必须为数组。')
    require(isinstance(result.get('usage'), dict), 'usage 必须保留来源、单位和未知说明。')
    usage = result['usage']
    require(usage.get('source') in {'official', 'client_ui', 'manual', 'local_counter', 'estimate'}, 'usage.source 无效。')
    for key in ['unit', 'collected_at', 'coverage']:
        text(usage.get(key), 'usage.' + key, 4000)
    require('value' in usage, '未知用量也必须保留 value:null。')
    require('checkpoint_ref' in result and 'handoff_ref' in result, '缺少检查点或交接引用，未知时填 null。')
    require(len(result['artifacts']) <= 30, '每次最多提交 30 个产物。')
    paths = []
    for artifact in result['artifacts']:
        require(isinstance(artifact, dict), '产物必须为对象。')
        p = str(safe_relative(artifact.get('path')))
        require(Path(p).suffix.lower().lstrip('.') in envelope['deliverables']['allowed_formats'], '产物格式不在允许范围内。')
        require(artifact.get('format') == Path(p).suffix.lower().lstrip('.'), '产物 format 必须与文件扩展名一致。')
        text(artifact.get('purpose'), '产物用途')
        paths.append(p)
    require(len(paths) == len(set(paths)), '产物路径重复。')
    if result['outcome'] == 'complete':
        require(paths and result['changes'], '完成结果必须有产物和修改摘要。')
    require(not result['side_effects'], '本研究任务没有对外动作权限；请人工核对副作用后另行处理。', 'side_effects')
    criteria = {c['id'] for c in envelope['acceptance_criteria']}
    checks = result['validation']
    require(all(isinstance(v, dict) for v in checks), '验收项格式错误。')
    require({v.get('id') for v in checks} == criteria and len(checks) == len(criteria), '验收项必须完整且不重复。')
    for item in checks:
        require(item.get('status') in {'pass', 'fail', 'unknown'}, '验收状态必须是 pass、fail 或 unknown（不是 passed）。')
        text(item.get('basis'), '验收依据')
