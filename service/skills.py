"""Shared skill registry across agents. Enabled skills are copied into every task bundle.

Discovery covers user-downloaded skills from Codex, WorkBuddy, the shared
.agents directory, CodeBuddy plugin marketplaces and user-added directories.
Client directories are read only; workbench-managed copies live under the
service root. Copying SKILL.md into each run makes the same skill callable by
Codex, WorkBuddy and Doubao without a client-specific Skill tool.
"""
import json
import re
import shutil
from pathlib import Path

from .protocol import Problem, digest, now, read_controlled, require, safe_relative, uid

WORKBUDDY_ROOT = Path.home() / '.workbuddy' / 'skills'
CODEX_ROOT = Path.home() / '.codex' / 'skills'
AGENTS_ROOT = Path.home() / '.agents' / 'skills'
CODEBUDDY_ROOT = Path.home() / '.codebuddy' / 'plugins' / 'marketplaces'
WORKBUDDY_PLUGIN_ROOT = Path.home() / '.workbuddy' / 'plugins' / 'cache' / 'workbuddy-builtin'
SOURCE_INFO = {
    'workbench': {'label': '工作台导入', 'priority': 0, 'default_enabled': True},
    'custom': {'label': '自定义目录', 'priority': 1, 'default_enabled': True},
    'codex': {'label': 'Codex 下载', 'priority': 2, 'default_enabled': True},
    'workbuddy': {'label': 'WorkBuddy 下载', 'priority': 3, 'default_enabled': True},
    'agents': {'label': '通用 Agent 目录', 'priority': 4, 'default_enabled': True},
    'codebuddy': {'label': 'CodeBuddy 插件', 'priority': 5, 'default_enabled': False},
    'workbuddy_builtin': {'label': 'WorkBuddy 内置缓存', 'priority': 6, 'default_enabled': False},
}
MANAGED_DIR = 'skills'
CATEGORIES = [
    '研究与学术写作', '文档与办公', '设计视觉与多媒体', '开发与应用构建',
    '营销与商业增长', '规划协作与沟通', 'Skill 与 Agent 管理', '待归类',
]
TAGS = ['论文', 'PPT', '本地文件', '需联网', '需 API Key', '只读', '生成文件', '合规约束', '教学']
CATEGORY_RULES = [
    ('Skill 与 Agent 管理', ['find-skills', 'skill-creator', 'template-skill', 'expert-manager',
                             'marketplace-skill-installer', 'recommend-connectors', 'recommend-experts',
                             'design-router', 'compliance', 'skill 管理', 'agent 管理']),
    ('开发与应用构建', ['frontend', 'webapp', 'web-artifact', 'design-to-code', 'mcp-builder',
                       'cloud-service', 'mini-program', '发布为应用', 'agent-browser',
                       'weixin-minigame', 'codex-with-chatgpt', 'changelog', 'developer',
                       'weixin-', '前端', '小程序']),
    ('营销与商业增长', ['marketing', 'lead-research', 'competitive-ads', 'domain-name', 'resume',
                       'growth', '营销', '增长', '线索', '简历', '招聘', '域名']),
    ('研究与学术写作', ['health-economics', 'scientific-writing', 'scientific-slides', 'content-research',
                       'humanizer', 'manuscript', '论文', '研究', '学术', '写作', '稿件']),
    ('设计视觉与多媒体', ['ardot', 'miora', 'image', 'video', 'poster', 'brand', 'theme', 'lucide',
                        'gif', 'algorithmic-art', 'multimodal', '图片', '视频', '海报', '图标']),
    ('文档与办公', ['docx', 'xlsx', 'pptx', 'pdf', 'office', 'sheetagent', 'tencent-docs', 'invoice',
                   '表格', '幻灯片', '发票']),
    ('规划协作与沟通', ['brainstorm', 'grill', 'writing-plans', 'meeting', 'internal-comms', 'doc-coauthor',
                       'raffle', '规划', '会议', '协作', '沟通', '计划']),
]
TAG_RULES = [
    ('论文', ['论文', 'paper', 'scientific', '学术', 'manuscript']),
    ('PPT', ['pptx', 'slides', '幻灯片', '演示']),
    ('本地文件', ['本地', 'office', 'pdf', 'docx', 'xlsx', 'sheet', '文件', 'local']),
    ('需联网', ['联网', '网络', '搜索', 'download', 'http', 'web', 'browser']),
    ('需 API Key', ['api key', 'api_key', 'apikey', 'token']),
    ('只读', ['读取', '摘要', '审查', 'audit', 'summarize', 'summarise', 'read,', 'read ']),
    ('生成文件', ['生成', '创建', 'generate', 'create', 'write', '输出']),
    ('合规约束', ['合规', 'compliance', '地图', '地理']),
    ('教学', ['教学', 'homework', 'grading', '作业', '学习']),
]
MAX_SKILL_FILE = 512 * 1024
MAX_SKILL_FILES = 60
MAX_SKILL_TOTAL = 2 * 1024 * 1024
MAX_PACKAGE_TOTAL = 6 * 1024 * 1024
FRONTMATTER = re.compile(r'\A---\s*\n(.*?)\n---\s*(?:\n|\Z)', re.S)


def classify(name, description='', root_label=''):
    """Deterministic, rule-based primary category. No model call, reproducible.

    Name matches win over description matches, so a PDF skill whose description
    mentions an image is still a document skill.
    """
    title = (name or '').lower()
    for category, keywords in CATEGORY_RULES:
        if any(keyword in title for keyword in keywords):
            return category
    content = ' '.join([description or '', root_label or '']).lower()
    for category, keywords in CATEGORY_RULES:
        if any(keyword in content for keyword in keywords):
            return category
    return '待归类'


def suggest_tags(name, description='', root_label=''):
    content = ' '.join([name or '', description or '', root_label or '']).lower()
    found = []
    for tag, keywords in TAG_RULES:
        if any(keyword in content for keyword in keywords) and tag not in found:
            found.append(tag)
    return found[:6]


def categories():
    return {'categories': list(CATEGORIES), 'tags': list(TAGS)}


def _frontmatter(content):
    text = content.decode('utf-8', errors='replace')
    match = FRONTMATTER.match(text)
    name = description = ''
    if match:
        for line in match.group(1).splitlines():
            if ':' not in line:
                continue
            key, value = line.split(':', 1)
            key = key.strip().lower()
            value = value.strip().strip('"\'')
            if key == 'name':
                name = value[:200]
            elif key == 'description':
                description = value[:2000]
    body = text[match.end():] if match else text
    if not name:
        for line in body.splitlines():
            if line.startswith('# '):
                name = line[2:].strip()[:200]
                break
    return name, description


def _files(directory):
    """Regular, visible files only; no symlinks or nested links."""
    if not directory.is_dir() or directory.is_symlink():
        return []
    result = []
    for path in directory.rglob('*'):
        if any(part.startswith('.') for part in path.relative_to(directory).parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(directory).as_posix()
        try:
            safe_relative(relative)
        except Problem:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if 0 < size <= MAX_SKILL_FILE:
            result.append({'path': relative, 'size': size})
    result.sort(key=lambda item: (item['path'] != 'SKILL.md', item['path']))
    if len(result) > MAX_SKILL_FILES or sum(x['size'] for x in result) > MAX_SKILL_TOTAL:
        return []
    return result


def _identity(source, key):
    import hashlib
    return 'skill_' + hashlib.sha256((source + '|' + key).encode()).hexdigest()[:16]


def _candidate(source, directory, key=None, ident=None, root_label=None):
    directory = Path(directory)
    skill_file = directory / 'SKILL.md'
    if not skill_file.is_file() or skill_file.is_symlink():
        return None
    files = _files(directory)
    if not files or files[0]['path'] != 'SKILL.md':
        return None
    try:
        content = read_controlled(directory, 'SKILL.md', MAX_SKILL_FILE)
    except Problem:
        return None
    name, description = _frontmatter(content)
    info = SOURCE_INFO.get(source, SOURCE_INFO['custom'])
    label = name or directory.name[:200]
    label_source = root_label or info['label']
    return {
        'id': ident or _identity(source, key or str(directory)),
        'name': label,
        'description': description,
        'source': source,
        'root_label': label_source,
        'default_enabled': info['default_enabled'],
        'origin': str(skill_file),
        'files': files,
        'sha256': digest(content),
        'present': True,
        'also_in': [],
        'category': classify(label, description, label_source),
        'tags': suggest_tags(label, description, label_source),
        'category_manual': False,
        'tags_manual': False,
    }


def _visible_dirs(root):
    if not root.is_dir() or root.is_symlink():
        return []
    return sorted(child for child in root.iterdir()
                  if child.is_dir() and not child.is_symlink() and not child.name.startswith('.'))


def _scan_flat(root, source, root_label=None):
    found = []
    for child in _visible_dirs(Path(root)):
        candidate = _candidate(source, child, str(child), root_label=root_label)
        if candidate:
            found.append(candidate)
    return found


def _scan_marketplaces(root, source='codebuddy'):
    """Marketplace layout: <marketplace>/<plugins|external_plugins>/<skill>/SKILL.md."""
    found = []
    for marketplace in _visible_dirs(Path(root)):
        for group in _visible_dirs(marketplace):
            if group.name not in {'plugins', 'external_plugins', 'skills'}:
                continue
            found.extend(_scan_flat(group, source))
    return found


def _scan_versions(root, source='workbuddy_builtin'):
    """Keep only the newest cached version of each built-in skill."""
    found = []
    for skill_dir in _visible_dirs(Path(root)):
        versions = _visible_dirs(skill_dir)
        candidates = [_candidate(source, version, str(version)) for version in versions]
        candidates = [c for c in candidates if c]
        if candidates:
            found.append(candidates[-1])
    return found


def _scan_custom(root, label):
    found = _scan_flat(root, 'custom', root_label=label)
    if found:
        return found
    for child in _visible_dirs(Path(root)):
        found.extend(_scan_flat(child, 'custom', root_label=label))
    return found


def _dedupe(candidates):
    """One skill name, one package entry; remember other agent locations."""
    ordered = sorted(candidates, key=lambda c: (SOURCE_INFO.get(c['source'], SOURCE_INFO['custom'])['priority'], c['name']))
    kept = {}
    for candidate in ordered:
        key = (candidate['name'] or '').strip().lower()
        if key in kept:
            kept[key]['also_in'].append({'source': candidate['source'],
                                         'label': candidate['root_label'],
                                         'origin': candidate['origin']})
            continue
        kept[key] = candidate
    return list(kept.values())


def discover(store=None):
    found = []
    found.extend(_scan_flat(CODEX_ROOT, 'codex'))
    found.extend(_scan_flat(WORKBUDDY_ROOT, 'workbuddy'))
    found.extend(_scan_flat(AGENTS_ROOT, 'agents'))
    found.extend(_scan_marketplaces(CODEBUDDY_ROOT))
    found.extend(_scan_versions(WORKBUDDY_PLUGIN_ROOT))
    if store is not None:
        managed = store.root / MANAGED_DIR
        for child in _visible_dirs(managed):
            candidate = _candidate('workbench', child, ident=child.name)
            if candidate:
                found.append(candidate)
        for root in store.rows('skill_root'):
            if root.get('enabled', True):
                found.extend(_scan_custom(Path(root['path']), root.get('label') or SOURCE_INFO['custom']['label']))
    return _dedupe(found)


def sync(store):
    """Refresh discovery while preserving workbench-only notes and switches."""
    with store.lock, store.db:
        existing = {row['id']: row for row in store.rows('skill')}
        candidates = discover(store)
        seen = set()
        for candidate in candidates:
            old = existing.get(candidate['id'], {})
            category = old.get('category', candidate['category']) if old.get('category_manual') else candidate['category']
            tags = old.get('tags', candidate['tags']) if old.get('tags_manual') else candidate['tags']
            obj = {
                **candidate,
                'category': category,
                'tags': tags,
                'category_manual': bool(old.get('category_manual', False)),
                'tags_manual': bool(old.get('tags_manual', False)),
                'enabled': old.get('enabled', candidate['default_enabled']),
                'note': old.get('note', ''),
                'custom_description': old.get('custom_description', ''),
                'created_at': old.get('created_at', now()),
                'updated_at': now(),
            }
            store.put('skill', obj)
            seen.add(obj['id'])
        for ident, old in existing.items():
            if ident not in seen and old.get('present') is not False:
                old.update(present=False, updated_at=now())
                store.put('skill', old)
        return {'skills': len(seen), 'discovered': len(candidates)}


def roots(store):
    builtin = [
        {'id': 'builtin:codex', 'label': SOURCE_INFO['codex']['label'], 'path': str(CODEX_ROOT), 'builtin': True},
        {'id': 'builtin:workbuddy', 'label': SOURCE_INFO['workbuddy']['label'], 'path': str(WORKBUDDY_ROOT), 'builtin': True},
        {'id': 'builtin:agents', 'label': SOURCE_INFO['agents']['label'], 'path': str(AGENTS_ROOT), 'builtin': True},
        {'id': 'builtin:codebuddy', 'label': SOURCE_INFO['codebuddy']['label'], 'path': str(CODEBUDDY_ROOT), 'builtin': True},
        {'id': 'builtin:workbuddy_builtin', 'label': SOURCE_INFO['workbuddy_builtin']['label'], 'path': str(WORKBUDDY_PLUGIN_ROOT), 'builtin': True},
    ]
    custom = [{'id': row['id'], 'label': row.get('label') or SOURCE_INFO['custom']['label'],
               'path': row['path'], 'builtin': False} for row in store.rows('skill_root')]
    return {'roots': builtin + custom}


def add_root(store, path, label=None):
    from .protocol import text
    target = Path(str(path)).expanduser()
    require(target.is_dir() and not target.is_symlink(), '扫描目录必须是本机真实文件夹。')
    resolved = str(target.resolve())
    with store.lock, store.db:
        require(not any(r['path'] == resolved for r in store.rows('skill_root')), '该目录已在扫描列表中。', 'duplicate')
        root = {'id': uid('skillroot'), 'path': resolved,
                'label': text(label, '目录名称', 100) if label else target.name[:100],
                'enabled': True, 'created_at': now()}
        store.put('skill_root', root)
        store.event('', 'skill_root.added', {'path': resolved, 'label': root['label']})
    sync(store)
    return root


def remove_root(store, root_id):
    with store.lock, store.db:
        store.get(root_id, 'skill_root')
        store.db.execute('DELETE FROM objects WHERE id=?', (root_id,))
        store.event('', 'skill_root.removed', {'root_id': root_id})
    sync(store)
    return {'id': root_id}


def import_skill(store, path, name=None):
    """Copy a downloaded SKILL.md folder into the shared, workbench-managed pool."""
    from .protocol import text
    source = Path(str(path)).expanduser()
    require(source.exists(), '找不到所选 Skill 文件或文件夹。')
    directory = source.parent if source.is_file() else source
    if source.is_file():
        require(source.name == 'SKILL.md', '请选择 Skill 文件夹或其中的 SKILL.md。')
    require(directory.is_dir() and not directory.is_symlink(), 'Skill 目录不可用。')
    files = _files(directory)
    require(files and files[0]['path'] == 'SKILL.md', 'Skill 目录必须包含可读取的 SKILL.md；符号链接和超大目录不会被导入。')
    content = read_controlled(directory, 'SKILL.md', MAX_SKILL_FILE)
    parsed_name, description = _frontmatter(content)
    ident = uid('skill')
    target = store.root / MANAGED_DIR / ident
    target.mkdir(parents=True, mode=0o700)
    copied = []
    total = 0
    try:
        for item in files:
            relative = item['path']
            payload = read_controlled(directory, relative, MAX_SKILL_FILE)
            total += len(payload)
            require(total <= MAX_SKILL_TOTAL, 'Skill 总大小超过 2 MB，未导入。', 'size')
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination.write_bytes(payload)
            destination.chmod(0o400)
            copied.append({'path': relative, 'size': len(payload)})
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    label = text(name, 'Skill 名称', 200) if name else parsed_name or directory.name[:200]
    obj = {
        'id': ident, 'name': label[:200], 'description': description,
        'source': 'workbench', 'origin': str(target / 'SKILL.md'),
        'files': copied, 'sha256': digest(content), 'present': True,
        'enabled': True, 'note': '', 'custom_description': '',
        'category': classify(label, description), 'tags': suggest_tags(label, description),
        'category_manual': False, 'tags_manual': False,
        'created_at': now(), 'updated_at': now(),
    }
    with store.lock, store.db:
        store.put('skill', obj)
        store.event('', 'skill.imported', {'skill_id': ident, 'name': obj['name']})
    return obj


def update(store, skill_id, data):
    with store.lock, store.db:
        obj = store.get(skill_id, 'skill')
        changes = []
        if 'enabled' in data:
            require(isinstance(data['enabled'], bool), '启用状态必须为布尔值。')
            obj['enabled'] = data['enabled']
            changes.append('enabled')
        for key, label in [('note', '备注'), ('custom_description', '工作台说明')]:
            if key in data:
                value = data[key]
                require(isinstance(value, str) and len(value) <= 2000, label + '不能超过 2000 字。', 'size')
                obj[key] = value.strip()
                changes.append(key)
        if 'category' in data:
            from .protocol import text
            value = text(data['category'], '分类', 100)
            require(value in CATEGORIES, '分类不在可选范围内。', 'scope')
            obj['category'] = value
            obj['category_manual'] = True
            changes.append('category')
        if 'tags' in data:
            require(isinstance(data['tags'], list) and len(data['tags']) <= 12, '最多添加 12 个标签。', 'size')
            values = []
            for item in data['tags']:
                require(isinstance(item, str) and len(item.strip()) <= 40, '标签内容过长。', 'size')
                value = item.strip()
                if value and value not in values:
                    values.append(value)
            obj['tags'] = values
            obj['tags_manual'] = True
            changes.append('tags')
        if changes:
            obj['updated_at'] = now()
            store.put('skill', obj)
            store.event('', 'skill.updated', {'skill_id': skill_id, 'changes': changes})
        return obj


def remove(store, skill_id):
    with store.lock, store.db:
        obj = store.get(skill_id, 'skill')
        require(obj['source'] == 'workbench', '本机客户端的 Skill 只能停用，不能从这里删除；请到客户端目录管理。', 'scope')
        directory = Path(obj['origin']).parent
        managed = (store.root / MANAGED_DIR).resolve()
        require(directory.resolve().parent == managed and directory.name == skill_id, 'Skill 目录不在工作台管理范围内。', 'scope')
        shutil.rmtree(directory)
        store.db.execute('DELETE FROM objects WHERE id=?', (skill_id,))
        store.event('', 'skill.removed', {'skill_id': skill_id, 'name': obj['name']})
        return {'id': skill_id}


def active(store):
    return [row for row in store.rows('skill') if row.get('enabled') and row.get('present', True)]


def selected(store, identifiers):
    require(isinstance(identifiers, list) and all(isinstance(i, str) for i in identifiers)
            and len(set(identifiers)) == len(identifiers), '本轮 Skill 选择无效。')
    catalog = {s['id']: s for s in store.rows('skill') if s.get('present', True)}
    require(all(i in catalog for i in identifiers), '所选 Skill 已移除，请重新选择。', 'skill')
    return [catalog[i] for i in identifiers]


def package(store, attempt_root, selection=None):
    """Copy enabled skills into a task bundle; return entries and skipped reasons."""
    entries, skipped = [], []
    destination = attempt_root / 'inputs' / 'skills'
    total = 0
    for skill in active(store) if selection is None else selected(store, selection):
        directory = Path(skill['origin']).parent
        files = skill.get('files') or [{'path': 'SKILL.md'}]
        target = destination / skill['id']
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        copied, size = [], 0
        try:
            for item in files:
                relative = item['path']
                payload = read_controlled(directory, relative, MAX_SKILL_FILE)
                size += len(payload)
                require(size <= MAX_SKILL_TOTAL if selection is not None else total + size <= MAX_PACKAGE_TOTAL, '超出本次任务可携带的技能总量。', 'size')
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                path.write_bytes(payload)
                path.chmod(0o400)
                copied.append({'path': 'inputs/skills/' + skill['id'] + '/' + relative,
                               'sha256': digest(payload), 'size': len(payload)})
        except (Problem, OSError) as e:
            shutil.rmtree(target, ignore_errors=True)
            if selection is not None:
                raise Problem('无法打包所选 Skill「' + skill['name'] + '」：' + str(e), 'skill') from e
            skipped.append({'id': skill['id'], 'name': skill['name'], 'reason': str(e)[:200]})
            continue
        total += size
        entries.append({
            'id': skill['id'], 'name': skill['name'],
            'description': skill.get('custom_description') or skill.get('description') or '',
            'source': skill['source'], 'path': 'inputs/skills/' + skill['id'] + '/SKILL.md',
            'files': copied,
        })
    return entries, skipped


def task_instructions(entries, skipped):
    if not entries and not skipped:
        return ''
    lines = ['', '## 可用技能（所有 Agent 共享）',
             '工作台已随本任务包提供以下技能。若与任务相关，先读取对应目录的 SKILL.md 并严格按其中步骤执行；'
             '技能只是可用能力，不替代本任务目标与验收条件。不得借技能发起购买、充值、外部发送或系统权限改动。']
    for item in entries:
        lines.append('- ' + item['name'] + '：' + (item['description'] or '未提供说明') + ' → ' + item['path'])
    for item in skipped:
        lines.append('- 未能随包提供：' + item['name'] + '（' + item['reason'] + '）；本次不要假定可用。')
    return '\n'.join(lines) + '\n'


def context_section(entries):
    return '# 可用技能\n\n' + json.dumps(entries, ensure_ascii=False, indent=2) + '\n'
