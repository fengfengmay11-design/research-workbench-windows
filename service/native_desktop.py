"""Bound Windows UI Automation conversations. Only user-selected processes and threads."""
from pathlib import Path
import json
import re
import time

from .protocol import Problem, digest, encoded, now, require
from .store import atomic

VENDORS = {'doubao':'豆包', 'qianwen':'千问'}
FIELDS = ('account', 'thread', 'history', 'user', 'assistant', 'body', 'complete', 'editor', 'send')


def selector_map(config):
    require(isinstance(config, dict), '请选择 UI Automation 控件映射 JSON。')
    for field in FIELDS:
        sel = config.get(field)
        require(isinstance(sel, dict) and sel and set(sel) <= {'id','name','type','class'}
                and all(isinstance(v,str) and v.strip() for v in sel.values()),
                '缺少或不支持的控件选择条件：' + field)
    require(config['assistant'] != config['user'], '用户与助手的消息控件必须可区分。')
    return {k: config[k] for k in FIELDS}


def hash_rows(rows):
    return digest(encoded(rows).encode())


def identity(account, thread):
    # Require an ID exposed by the client, or a unique UUID title explicitly set by the user.
    require(account.strip() and re.search(r'(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[a-fA-F0-9]{24,}|\d{12,})', thread),
            '请显示稳定的账号标识与会话 ID，或把原生会话命名为工作台提供的唯一标题。')
    return digest(encoded([account,thread]).encode())


def link_id(chat, agent):
    return 'desktop_' + digest(encoded([chat,agent]).encode())


@atomic
def bind(store, chat_id, agent, snapshot):
    chat = store.visible_conversation(chat_id)
    key = link_id(chat_id,agent)
    rows = snapshot['rows']
    require(not any(link['id']==key or (link['agent']==agent and link['identity']==snapshot['identity'])
                    for link in store.rows('native_link')), '该对话或原生会话已经关联。')
    return store.put('native_link', dict(id=key, project_id=chat['project_id'], chat=chat_id, agent=agent,
                     identity=snapshot['identity'], count=len(rows), anchor=hash_rows(rows), linked_at=now()))


def delta(link, snapshot):
    require(snapshot['identity']==link['identity'], '当前客户端账号或会话与关联记录不一致。')
    rows, count = snapshot['rows'], link['count']
    require(len(rows)>=count and hash_rows(rows[:count])==link['anchor'], '历史位置已变化，请在原客户端显示完整的关联会话。')
    return rows[count:]


@atomic
def sync(store, key, snapshot):
    link = store.get(key,'native_link')
    sent_hashes=set()
    for task in store.rows('task',link['project_id']):
        if task.get('conversation_id') == link['chat'] and task['adapter_id']==link['agent']:
            require(task['status'] in ('succeeded','failed','cancelled'), '此对话还有执行待完成或核对。')
            if task['status']=='cancelled' and task.get('attempt_id'):
                attempt=store.get(task['attempt_id'],'attempt')
                if attempt.get('native_prompt_hash'):
                    sent_hashes.add(attempt['native_prompt_hash'])
    extra = delta(link, snapshot)
    for i, row in enumerate(extra,link['count']):
        role, body = row
        if role=='user' and digest(body.encode()) in sent_hashes:
            continue  # The workbench already saved this outbound user turn.
        store.put('message', dict(id=key+'_'+str(i), project_id=link['project_id'], conversation_id=link['chat'],
                  role=role, content=body, adapter_id=link['agent'], native_session=link['identity'],
                  status='complete', created_at=now()))
    if extra:
        link.update(count=len(snapshot['rows']),anchor=hash_rows(snapshot['rows']))
        store.put('native_link',link)
    return len(extra)


def matches(control, selector):
    info=control.element_info
    fields=dict(id=info.automation_id, name=info.name, type=info.control_type, **{'class':info.class_name})
    return all(fields[k]==v for k,v in selector.items())


def one(controls, sel):
    found=[c for c in controls if matches(c,sel)]
    require(len(found)==1,'原生控件不存在或不唯一，请核对窗口、登录状态和控件映射。')
    return found[0]


def content(control):
    try:
        return control.iface_value.CurrentValue
    except Exception:
        try:
            return control.iface_text.DocumentRange.GetText(-1).rstrip('\r')
        except Exception:
            return control.element_info.name or ''


class Desktop:
    def __init__(self,profile):
        import psutil
        from pywinauto import Desktop as WindowsDesktop
        path=Path(profile['executable']).resolve()
        ids=set()
        for proc in psutil.process_iter(['pid','exe'], ad_value=None):
            if proc.info['exe'] and Path(proc.info['exe'])==path:
                ids.add(proc.pid)
        windows=[w for w in WindowsDesktop(backend='uia').windows(visible_only=True) if w.process_id() in ids]
        self.map=selector_map(profile['selectors'])
        candidates=[w for w in windows if any(matches(c,self.map['history']) for c in w.descendants())]
        require(len(candidates)==1,'请打开客户端并显示一个已关联的聊天窗口。')
        self.window=candidates[0]

    def snapshot(self, expected=None):
        controls=self.window.descendants()
        account=content(one(controls,self.map['account']))
        thread=content(one(controls,self.map['thread']))
        current=identity(account,thread)
        require(not expected or current==expected,'客户端账号或原生会话已切换。')
        history=one(controls,self.map['history'])
        rows=[]
        for row in history.descendants():
            if matches(row,self.map['user']):
                role='user'
            elif matches(row,self.map['assistant']):
                role='assistant'
            else:
                continue
            children=row.descendants()
            if role=='assistant':
                require(any(matches(c,self.map['complete']) for c in children),'原生回复还没有完成标记。','generating')
            body=content(one([row,*children],self.map['body']))
            require(body.strip(),'原生消息内容暂不可读。')
            rows.append([role,body.replace('\r\n','\n')])
        require(identity(content(one(controls,self.map['account'])),content(one(controls,self.map['thread'])))==current,
                '读取时原生会话已切换。')
        return dict(identity=current,rows=rows)

    def turn(self,link,prompt,intent,stopped):
        before=self.snapshot(link['identity'])
        require(not delta(link,before),'原生会话有新消息，请先同步。')
        controls=self.window.descendants()
        editor=one(controls,self.map['editor'])
        require(not content(editor).strip(),'原生输入框已有草稿。')
        require(not stopped.is_set(),'执行已取消。')
        editor.iface_value.SetValue(prompt)
        require(content(editor).replace('\r\n','\n')==prompt,'原生输入框读回不一致。')
        require(self.snapshot(link['identity'])==before,'发送前原生历史已变化。')
        require(not stopped.is_set(),'执行已取消，草稿保留在原生输入框。')
        button=one(self.window.descendants(),self.map['send'])
        require(button.is_enabled(),'发送按钮不可用。')
        intent()
        button.iface_invoke.Invoke()
        deadline=time.monotonic()+600
        while not stopped.wait(.4):
            require(time.monotonic()<deadline,'等待原生回复超时。')
            try:
                after=self.snapshot(link['identity'])
            except Problem as exc:
                if exc.code=='generating':
                    continue
                raise
            extra=delta(link,after)
            if not extra:
                continue
            require(extra[0]==['user',prompt] and len(extra)<=2,'原生回执与发送的本轮不一致。')
            if len(extra)==2:
                require(extra[1][0]=='assistant','原生会话发生其他输入。')
                return extra[1][1],after
        raise Problem('等待原生回复已取消，请核对客户端是否已停止。')

