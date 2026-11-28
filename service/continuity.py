"""Durable transitions shared by foreground actions and the background scheduler."""
import json
from pathlib import Path

from .native_desktop import delta, hash_rows
from .protocol import require
from .store import atomic


@atomic
def wait_quota(store, task_id, attempt_id, observation, *, terminal=False):
    task=store.get(task_id,'task')
    require(task['status']=='running' and task['attempt_id']==attempt_id,'执行代次已变化。')
    attempt=store.get(attempt_id,'attempt')
    evidence='官方回合因额度限制结束，无工具执行或部分产出。' if terminal else '官方额度检查在发送前终止本轮。'
    attempt.update(execution_stopped=True,stop_evidence=evidence)
    store.put('attempt',attempt)
    task.update(wait_kind='quota', quota_owner=observation['owner'], quota_reset=observation['reset'])
    store.transition(task,'waiting',evidence+' 后台将复查原账号。')


@atomic
def resume_quota(store, task_id, observation):
    task=store.get(task_id,'task')
    require(task['status']=='waiting' and task.get('wait_kind')=='quota' and task.get('auto_resume_quota')
            and store.get(task['attempt_id'],'attempt')['execution_stopped']
            and observation and observation['exhausted'] is False and observation['owner']==task['quota_owner'],
            '额度或账号尚未确认恢复。')
    require(not store.get(task['project_id'],'project')['archived'],'项目已归档。')
    # Leave the new attempt and dispatch intent in a single SQLite transaction.
    store.transition(task,'cancelled','旧执行已结束，官方已确认同账号额度恢复。')
    task=store.retry(task_id,quota_resume=True)
    task.pop('wait_kind',None)
    store.put('task',task)
    return store.dispatch(task_id)


@atomic
def finish(store, attempt, result, receipt):
    store.submit(attempt['id'],result)
    if receipt:
        link=store.get(receipt['link'],'native_link')
        require(link['anchor']==receipt['before'] and link['identity']==receipt['identity'],
                '会话关联在执行期间发生变化。')
        link.update(count=receipt['count'],anchor=receipt['anchor'])
        store.put('native_link',link)


@atomic
def failure(store, attempt_id, reason, cancelled, uncertain):
    attempt=store.get(attempt_id,'attempt')
    task=store.get(attempt['task_id'],'task')
    if uncertain:
        marker=Path(attempt['directory'])/'native-submit-intent.json'
        if marker.is_file():
            attempt['native_prompt_hash']=json.loads(marker.read_text(encoding='utf-8'))['prompt_hash']
        reason+=' 请在原生客户端核对；工作台不会自动重发。'
    attempt.update(execution_stopped=not uncertain,stop_evidence=reason)
    store.put('attempt',attempt)
    store.transition(task,'reconciling' if uncertain else ('cancelled' if cancelled else 'failed'),reason)

