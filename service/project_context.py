"""Durable project membership and explicitly scoped, versioned handoffs."""
from . import accounts
from .store import atomic
from .protocol import require, now, encoded, TERMINAL, digest


def config(project):
    return project.get('continuity', {'revision': 0, 'agents': [], 'shared_source_ids': None,
                                      'progress': {'done': '', 'current': '', 'next': ''}})


def opened(store, project_id):
    project = store.get(project_id, 'project')
    require(not project.get('archived') and not project.get('deleted_at'), '项目已归档或删除，请先恢复。')
    return project


def account_ref(store, adapter):
    cfg = accounts.settings(store, adapter + '_account')
    if adapter == 'doubao' and cfg.get('pinned'):
        return 'doubao:desktop:' + cfg['pinned']
    if adapter == 'workbuddy':
        # Prefer the verified identity hash. Never store credentials in a project.
        return 'workbuddy:' + (cfg.get('identity') or 'client-current')
    return adapter + ':' + (cfg.get('manual') or 'client-current')


def codex_identity(account):
    ident = account.get('email') or account.get('id') or account.get('accountId')
    return digest(str(ident).strip().casefold().encode()) if ident else None


def cached_identity(store, adapter):
    if adapter == 'codex':
        return accounts.settings(store, 'codex_accounts').get('identities', {}).get(accounts.current(store))
    if adapter == 'workbuddy':
        return accounts.settings(store, 'workbuddy_account').get('identity')
    return None


def validate_live_account(store, task, actual_identity):
    if 'continuity' not in store.get(task['project_id'], 'project'):
        return
    link = task.get('project_agent_link', {})
    expected = link.get('account_identity')
    require(expected and actual_identity and expected == actual_identity,
            '当前实际登录账号与项目关联不符或尚未核验，请重新关联 Agent；尚未发送项目资料。', 'account_mismatch')


def links(store, project):
    if 'continuity' in project:
        return config(project).get('agents', [])
    # Existing projects keep the Agents already used in their conversations.
    used = {c['adapter_id'] for c in store.rows('conversation', project['id']) if not c.get('deleted_at')}
    return [{'adapter_id': a, 'account_ref': account_ref(store, a)} for a in store.supported_agents() if a in used]


def blocks_project(task, attempt, allow_pending_review=False):
    if (allow_pending_review and task.get('conversation_id') and task['status'] == 'waiting'
            and task.get('wait_kind') == 'configuration' and attempt and attempt.get('execution_stopped') is True):
        return False
    if (allow_pending_review and task['status'] == 'verifying' and not task.get('conversation_id')
            and task.get('pending_result_id') and attempt and attempt.get('execution_stopped') is True):
        return False
    return (task['status'] not in TERMINAL and task['status'] != 'queued'
            or bool(task.get('conversation_id') and task['status'] == 'queued')
            or bool(attempt and not attempt.get('execution_stopped')))


def assert_idle(store, project_id, ignore_task_id=None, *, allow_pending_review=False, headers=None):
    for task in headers if headers is not None else store.task_headers(project_id):
        if task['id'] != ignore_task_id:
            attempt = task if task.get('attempt_id') else None
            require(not blocks_project(task, attempt, allow_pending_review),
                    '本项目还有执行中、等待或待核对的工作，请先完成或停止后继续。', 'project_busy', 409)


def require_agent(store, project, adapter):
    if 'continuity' not in project:
        return  # Old API-created projects remain readable and usable.
    link = next((a for a in links(store, project) if a['adapter_id'] == adapter), None)
    require(link is not None, '请先在“Agent 与交接”中为本项目添加此 Agent。', 'project_agent')
    require(not link.get('needs_reconnect') and link['account_ref'] == account_ref(store, adapter),
            '此 Agent 的账号已变化，请在“Agent 与交接”重新关联当前账号。', 'account_mismatch')


@atomic
def connect_agent(store, project_id, adapter, connected=True):
    project = opened(store, project_id)
    require(adapter in store.supported_agents() and isinstance(connected, bool), 'Agent 设置无效。')
    assert_idle(store, project_id, allow_pending_review=connected)
    state = dict(config(project))
    entries = [a for a in links(store, project) if a['adapter_id'] != adapter]
    if connected:
        require(adapter in store.enabled_agents(), '请先在客户端管理添加此 Agent。')

        entries.append({'adapter_id': adapter, 'account_ref': account_ref(store, adapter),
                        'account_identity': cached_identity(store, adapter),
                        'identity_verification': 'official' if adapter in ('codex', 'workbuddy') else 'manual', 'connected_at': now()})
    state.update(agents=entries, revision=state['revision'] + 1, updated_at=now())
    project['continuity'] = state
    store.put('project', project)
    store.event(project_id, 'project.agent_connected' if connected else 'project.agent_removed', {'adapter_id': adapter})
    return project


@atomic
def update_context(store, project_id, args):
    project = opened(store, project_id)
    state = dict(config(project))
    require(args.get('expected_revision') == state['revision'], '项目交接已更新，请刷新后重试；当前编辑仍保留。', 'revision_conflict', 409)
    progress = args.get('progress', state.get('progress', {}))
    require(isinstance(progress, dict) and all(isinstance(progress.get(k, ''), str) and len(progress.get(k, '')) <= 10000
                                             for k in ('done', 'current', 'next')), '每项项目进度最多 10000 字。')
    source_ids = args.get('shared_source_ids', state.get('shared_source_ids'))
    require(source_ids is None or isinstance(source_ids, list) and all(isinstance(s, str) for s in source_ids)
            and len(set(source_ids)) == len(source_ids), '共享资料列表无效。')
    for ident in source_ids or []:
        require(store.get(ident, 'source')['project_id'] == project_id, '共享资料必须属于本项目。', 'scope')
    state.update(agents=links(store, project), progress={k: progress.get(k, '') for k in ('done', 'current', 'next')},
                 shared_source_ids=source_ids, revision=state['revision'] + 1, updated_at=now())
    project['continuity'] = state
    store.put('project', project)
    store.event(project_id, 'project.context_updated', {'revision': state['revision']})
    return project


def shared_sources(store, project):
    selected = config(project).get('shared_source_ids')
    return [s for s in store.rows('source', project['id']) if not s.get('library_deleted_at') and (selected is None or s['id'] in selected)]


def handoff(store, project_id, adapter, conversation_id='', *, headers=None, messages=None):
    require(adapter in store.supported_agents(), '交接目标 Agent 无效。')
    project = opened(store, project_id)
    if conversation_id:
        require(store.visible_conversation(conversation_id)['project_id'] == project_id, '对话不属于本项目。', 'scope')
    state = config(project)
    recent = []
    for task in headers if headers is not None else store.task_headers(project_id):
        if task.get('conversation_id') and task['conversation_id'] != conversation_id:
            continue  # Other chats' text and topics are not silently shared.
        if task['status'] == 'succeeded':
            recent.append({'task_id': task['id'], 'title': task['title'], 'adapter_id': task['adapter_id'],
                           'updated_at': task['updated_at'], 'research_approved': not bool(task.get('conversation_id'))})
    sources = shared_sources(store, project)
    report = store.get(project['current_report_id'], 'report') if project.get('current_report_id') else None
    if messages is None:
        messages = store.conversation_messages(project_id, conversation_id) if conversation_id else []
    last_native = next((m for m in reversed(messages) if m.get('native_session') and m['role'] == 'assistant'), None)
    last_reply = next((m for m in reversed(messages) if m.get('role') == 'assistant' and m.get('status') == 'complete'), None)
    return {'revision': state['revision'], 'prepared_at': now(), 'project_id': project_id,
            'latest_desktop_progress': ({'adapter_id': last_native['adapter_id'], 'updated_at': last_native['created_at'],
                                         'reply': last_native['content']} if last_native else None),
            'previous_agent_plan': ({'adapter_id': last_reply['adapter_id'], 'message_id': last_reply['id'],
                                     'steps': last_reply['chat_plan'], 'confirmed_by_user': False} if last_reply and last_reply.get('chat_plan') else None),
            'progress': state.get('progress', {}), 'progress_author': 'user',
            'recent_completed': recent, 'latest_report': report,
            'sources': [{'id': s['id'], 'name': s['name'], 'sha256': s['sha256'], 'version': s['version']} for s in sources],
            'file_access': 'text_only' if adapter == 'doubao' else 'assigned_copies',
            'notice': '豆包仅收到文字进度和资料目录，未提供附件内容。' if adapter == 'doubao' else '已提供选中资料与项目共享资料的固定副本。',
            'note': '执行完成只表示已产出回复，不证明研究结论正确。其他对话正文不自动带入。'}
