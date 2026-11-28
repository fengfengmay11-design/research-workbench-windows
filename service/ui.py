"""Native project, conversation, materials and review windows."""
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import agents, skills
from .protocol import Problem, digest, read_controlled, require

STATES = dict(queued='待派发', running='执行中', verifying='待验收', succeeded='完成',
              failed='失败', cancelled='已停止', waiting='等待额度', reconciling='待核对', awaiting_start='准备中')


class Window:
    def __init__(self, root, app):
        self.root, self.app, self.s = root, app, app.store
        self.project = self.chat = None
        self.last_changes = -1
        self.signature = None
        self.root.title('多 Agent 研究工作台')
        self.root.geometry('1080x720')
        self.root.minsize(820, 540)
        self.root.option_add('*Font', '{Microsoft YaHei UI} 10' if os.name == 'nt' else 'TkDefaultFont')
        root.report_callback_exception = lambda cls, exc, tb: messagebox.showerror('研究工作台', str(exc), parent=root)
        root.protocol('WM_DELETE_WINDOW', self.close)
        bar = ttk.Frame(root, padding=(14, 10))
        bar.pack(fill='x')
        ttk.Label(bar, text='项目').pack(side='left', padx=(0, 8))
        self.projects = ttk.Combobox(bar, state='readonly', width=32)
        self.projects.pack(side='left')
        self.projects.bind('<<ComboboxSelected>>', lambda _: self.open_project())
        self.button(bar, '新建项目', self.new_project)
        self.title = tk.StringVar()
        ttk.Label(bar, textvariable=self.title).pack(side='left', padx=12)
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill='both', expand=True, padx=12, pady=(0, 12))
        chat, task, library, setup = [self.page(t) for t in ('项目对话', '研究任务', '项目资料', 'Agent 与技能')]
        bar = self.bar(chat)
        self.chats = ttk.Combobox(bar, state='readonly', width=23)
        self.chats.pack(side='left')
        self.chats.bind('<<ComboboxSelected>>', lambda _: self.open_chat())
        self.button(bar, '新对话', self.new_chat)
        self.agent = ttk.Combobox(bar, state='readonly', width=23)
        self.agent.pack(side='left', padx=8)
        self.button(bar, '导出回复', self.export)
        self.button(bar, '另存附件', self.save_attachment)
        self.history = self.viewer(chat)
        self.editor = tk.Text(chat, height=4, wrap='word', undo=True)
        self.editor.pack(fill='x', pady=(8, 0))
        self.editor.bind('<Control-Return>', self.key_send)
        bar = self.bar(chat)
        self.button(bar, '发送  Ctrl+Enter', self.send)
        self.button(bar, '停止当前执行', self.app.cancel)
        self.chat_state = tk.StringVar()
        ttk.Label(bar, textvariable=self.chat_state).pack(side='left', padx=8)

        bar = self.bar(task)
        for name, cb in [('新建报告任务', self.new_task), ('派发', self.dispatch),
                         ('通过验收', self.approve), ('退回', self.reject), ('核对停止', self.reconcile), ('取消等待', self.cancel_wait),
                         ('停止当前执行', self.app.cancel)]:
            self.button(bar, name, cb)
        self.tasks = ttk.Treeview(task, columns=('state', 'agent'), show='tree headings', height=7)
        self.tasks.heading('#0', text='任务')
        self.tasks.heading('state', text='状态')
        self.tasks.heading('agent', text='执行者')
        self.tasks.pack(fill='x')
        self.tasks.bind('<<TreeviewSelect>>', lambda _: self.task_detail())
        self.details = self.viewer(task)
        bar = self.bar(library)
        self.button(bar, '导入文件', self.import_file)
        self.button(bar, '添加网址摘录', self.add_url)
        self.button(bar, '编辑项目要求', self.edit_memory)
        self.button(bar, '打开项目目录', self.open_directory)
        self.materials = self.viewer(library)
        bar = self.bar(setup)
        self.button(bar, '检测本机 Agent', self.detect)
        self.button(bar, '添加本机 Agent', self.add_agent)
        self.button(bar, '导入共享 Skill', self.add_skill)
        self.setup = self.viewer(setup)
        menu=tk.Menu(root)
        desktop=tk.Menu(menu,tearoff=False)
        for vendor,label in [('doubao','配置豆包桌面端'),('qianwen','配置千问桌面端')]:
            desktop.add_command(label=label,command=lambda v=vendor:self.setup_desktop(v))
        desktop.add_separator()
        desktop.add_command(label='显示唯一会话标题',command=self.show_native_title)
        desktop.add_command(label='关联当前原生会话',command=self.bind_native)
        desktop.add_command(label='同步原生会话',command=self.sync_native)
        menu.add_cascade(label='桌面接入',menu=desktop)
        service=tk.Menu(menu,tearoff=False)
        service.add_command(label='隐藏窗口并继续运行',command=self.close)
        service.add_command(label='停止后台并退出',command=self.quit_app)
        menu.add_cascade(label='工作台',menu=service)
        root.config(menu=menu)
        self.reload_projects()
        self.reload_agents()
        self.refresh()
        self.timer = self.root.after(450, self.poll)

    def page(self, name):
        frame = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(frame, text=name)
        return frame

    def bar(self, parent):
        frame = ttk.Frame(parent)
        frame.pack(fill='x', pady=5)
        return frame

    def button(self, parent, label, cmd):
        ttk.Button(parent, text=label, command=cmd).pack(side='left', padx=3)

    def viewer(self, parent):
        frame = ttk.Frame(parent)
        frame.pack(fill='both', expand=True)
        box = tk.Text(frame, wrap='word', state='disabled', padx=12, pady=10)
        scroll = ttk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        box.pack(fill='both', expand=True)
        return box

    def display(self, box, text, end=False):
        box.config(state='normal')
        box.delete('1.0', 'end')
        box.insert('1.0', text)
        if end:
            box.see('end')
        box.config(state='disabled')

    def ask(self, title, prompt, initial=''):
        return simpledialog.askstring(title, prompt, initialvalue=initial, parent=self.root)

    def need_project(self):
        require(self.project, '请先创建或打开项目。')
        return self.project

    def selected_agent(self):
        i = self.agent.current()
        require(i >= 0, '请在「Agent 与技能」检测或添加一个本机 Agent，再在对话页选择。')
        return self.profiles[i]['id']

    def reload_projects(self, select=None):
        self.project_rows = [p for p in self.s.rows('project') if not p['archived']]
        self.projects['values'] = [p['name'] for p in self.project_rows]
        if self.project_rows:
            self.projects.current(next((i for i,p in enumerate(self.project_rows) if p['id']==select), 0))
            self.open_project()

    def reload_agents(self):
        selected = self.agent.get()
        self.profiles = self.s.rows('external_agent')
        self.names = {a['id']: a['name'] for a in self.profiles}
        vals = list(self.names.values())
        self.agent['values'] = vals
        if vals:
            self.agent.current(vals.index(selected) if selected in vals else 0)
        info = '\n'.join(f"• {a['name']}    {a.get('executable') or a.get('model')}" for a in self.profiles)
        installed = '\n'.join('• ' + s['name'] for s in skills.active(self.s))
        self.display(self.setup, '已接入 Agent\n\n' + (info or '安装并登录 Codex CLI，或启动已有本地模型的 Ollama，然后点击检测。')
                     + '\n\n启用的共享技能\n\n' + (installed or '可选取含 SKILL.md 的目录。导入后，后续执行会携带其副本。'))

    def open_project(self):
        self.save_draft()
        self.project = self.project_rows[self.projects.current()]['id']
        self.chat = None
        self.title.set(self.s.get(self.project)['objective'][:45])
        self.reload_chats()
        self.signature = None
        self.refresh()

    def reload_chats(self, select=None):
        self.chat_rows = [c for c in self.s.rows('conversation', self.project) if not c.get('deleted_at')]
        self.chats.set('')
        self.chats['values'] = [c['title'] for c in self.chat_rows]
        if self.chat_rows:
            self.chats.current(next((i for i,c in enumerate(self.chat_rows) if c['id']==select), len(self.chat_rows)-1))
        self.open_chat()

    def save_draft(self):
        if self.chat:
            chat = self.s.get(self.chat, 'conversation')
            draft = self.editor.get('1.0', 'end-1c')
            if draft != chat['draft']:
                chat['draft'] = draft
                self.s.put('conversation', chat)

    def open_chat(self):
        self.save_draft()
        i = self.chats.current()
        self.chat = self.chat_rows[i]['id'] if i >= 0 else None
        self.editor.delete('1.0', 'end')
        if self.chat:
            c = self.s.get(self.chat)
            self.editor.insert('1.0', c['draft'])
            name = getattr(self, 'names', {}).get(c['adapter_id'])
            if name:
                self.agent.set(name)
        self.signature = None

    def new_project(self):
        name = self.ask('新建项目', '项目名称')
        if name:
            goal = self.ask('新建项目', '这个项目希望解决什么问题？')
            if goal:
                p = self.s.create_project(dict(name=name, objective=goal, delivery='Markdown 报告'))
                self.app.chats.create(p['id'])
                self.reload_projects(p['id'])

    def new_chat(self):
        pid = self.need_project()
        name = self.ask('新对话', '对话名称', '新对话')
        if name:
            self.reload_chats(self.app.chats.create(pid, name)['id'])

    def key_send(self, event):
        self.send()
        return 'break'

    def send(self):
        self.need_project()
        require(self.chat, '请先新建对话。')
        text = self.editor.get('1.0', 'end-1c')
        self.app.send(self.chat, self.selected_agent(), text)
        self.editor.delete('1.0', 'end')
        self.reload_chats(self.chat)
        self.refresh()

    def new_task(self):
        pid, agent = self.need_project(), self.selected_agent()
        goal = self.ask('新建报告任务', '填写目标，执行者为 ' + self.names[agent])
        if goal:
            t = self.s.create_task(pid, dict(title=goal[:100], objective=goal, adapter_id=agent, task_type='report'))
            self.refresh()
            self.tasks.selection_set(t['id'])

    def selected_task(self):
        choice = self.tasks.selection()
        require(choice, '请先选择任务。')
        return self.s.get(choice[0], 'task')

    def dispatch(self):
        task = self.selected_task()
        require(not self.app.busy, '另一个执行仍在进行中。')
        if task['status'] in ('cancelled', 'failed'):
            self.s.retry(task['id'])
        self.app.start(task['id'])

    def task_detail(self):
        if not self.tasks.selection():
            self.display(self.details, '')
            return
        t = self.selected_task()
        lines = [t['objective'], t['reason']]
        if t.get('pending_result_id'):
            result = self.s.get(t['pending_result_id'])
            artifact = result['artifacts'][0]
            body = read_controlled(self.s.project_dir(t['project_id']), artifact['managed_path'])
            require(digest(body) == artifact['sha256'], '暂存成果摘要变化。')
            lines += [body.decode('utf-8')]
        self.display(self.details, '\n\n'.join(lines))

    def approve(self):
        task = self.selected_task()
        require(task['status'] == 'verifying', '请选择待验收任务。')
        note = self.ask('验收报告', '记录您核对内容与来源的依据')
        if note:
            self.s.approve_result(task['pending_result_id'], note, self.s.get(task['project_id'])['revision'])
            self.refresh()

    def reject(self):
        task = self.selected_task()
        require(task['status'] == 'verifying', '请选择待验收任务。')
        note = self.ask('退回报告', '退回原因')
        if note:
            self.s.reject_result(task['pending_result_id'], note)
            self.refresh()

    def reconcile(self):
        task = self.selected_task()
        require(task['status'] == 'reconciling', '此执行无需核对。')
        note = self.ask('核对停止', '确认原客户端执行已结束后，请输入核对依据')
        if note:
            self.s.confirm_stopped(task['id'], note)
            self.app.chats.sync(active_only=True)
            self.refresh()

    def cancel_wait(self):
        self.app.cancel_wait(self.selected_task()['id'])
        self.refresh()

    def setup_desktop(self,vendor):
        require(os.name=='nt','请在 Windows 上打开桌面接入。')
        from .desktop_setup import configure
        configure(self,vendor)

    def show_native_title(self):
        import uuid
        self.ask('原生会话唯一标题','如果客户端没有显示会话 ID，请复制此标题，在客户端重命名目标对话。',
                 '工作台-'+str(uuid.uuid4()))

    def bind_native(self):
        require(self.chat,'请先打开一段项目对话。')
        if messagebox.askokcancel('关联当前原生会话','请确认客户端当前账号与会话。关联后会同步此会话后续新增的消息。'):
            self.app.bind_native(self.chat,self.selected_agent())
            messagebox.showinfo('原生会话','已关联当前会话，从此位置开始同步。')

    def sync_native(self):
        from .native_desktop import link_id
        n=self.app.sync_native(link_id(self.chat,self.selected_agent()))
        self.refresh()
        messagebox.showinfo('原生会话',f'已同步 {n} 条新增消息。')

    def import_file(self):
        pid = self.need_project()
        for path in filedialog.askopenfilenames(parent=self.root):
            self.s.add_source(pid, dict(path=path))
        self.refresh()

    def add_url(self):
        pid = self.need_project()
        url = self.ask('网址摘录', '来源网址')
        if url:
            excerpt = self.ask('网址摘录', '保存的摘录')
            if excerpt is not None:
                self.s.add_source(pid, dict(url=url, excerpt=excerpt))
                self.refresh()

    def edit_memory(self):
        pid = self.need_project()
        note = self.ask('项目要求', '新增一条经你确认的项目要求')
        if note:
            self.s.update_memory(pid, note, self.s.get(pid)['revision'])
            self.refresh()

    def open_directory(self):
        path = self.s.project_dir(self.need_project())
        if os.name == 'nt':
            os.startfile(path)
        else:
            messagebox.showinfo('项目目录', str(path))

    def detect(self):
        notes = []
        binary = agents.native_codex()
        if binary:
            agents.register(self.s, 'codex', 'Codex CLI', executable=binary)
            notes.append('已找到 Codex CLI。发送时使用本机 ChatGPT 登录。')
        else:
            notes.append('未找到 Codex 原生程序。可将 codex.exe 加入 PATH 后重新打开工作台。')
        buddy = agents.codebuddy_command()
        if buddy:
            agents.register(self.s, 'codebuddy', 'CodeBuddy CLI', executable=buddy[0], arguments=buddy[1:])
            notes.append('已找到 CodeBuddy CLI，使用其本机登录。')
        else:
            notes.append('未找到 CodeBuddy CLI。')
        try:
            models = agents.ollama_models()
            for model in models:
                agents.register(self.s, 'ollama', 'Ollama · ' + model, model=model)
            notes.append(f'找到 {len(models)} 个本机 Ollama 模型。')
        except (OSError, ValueError, Problem) as exc:
            notes.append('未连接到本机 Ollama。')
        self.reload_agents()
        messagebox.showinfo('检测结果', '\n'.join(notes), parent=self.root)

    def add_agent(self):
        binary = filedialog.askopenfilename(title='选择接收 UTF-8 标准输入的可信程序', parent=self.root)
        if binary:
            name = self.ask('添加 Agent', '显示名称', Path(binary).stem)
            if name:
                args = self.ask('启动参数', '参数数组，每项作为一个独立参数传入', '[]')
                if args is not None:
                    agents.register(self.s, 'stdio', name, executable=binary, arguments=json.loads(args))
                    self.reload_agents()

    def add_skill(self):
        path = filedialog.askdirectory(title='选择含 SKILL.md 的文件夹', parent=self.root)
        if path:
            skills.import_skill(self.s, path)
            self.reload_agents()

    def save_attachment(self):
        require(self.chat, '请先选择对话。')
        files = []
        for msg in reversed(self.s.conversation_messages(self.project, self.chat)):
            if msg.get('result_id') and msg['status'] == 'complete':
                result = self.s.get(msg['result_id'], 'result')
                files.extend(a for a in result['artifacts'] if a['path'] != 'report.md')
        require(files, '这段对话暂无文件附件。')
        index = 1
        if len(files) > 1:
            choices = '\n'.join(f"{i}. {a['path']}" for i,a in enumerate(files, 1))
            index = simpledialog.askinteger('另存附件', choices, minvalue=1, maxvalue=len(files), parent=self.root)
            if index is None:
                return
        artifact = files[index - 1]
        path = filedialog.asksaveasfilename(initialfile=artifact['path'], defaultextension='.' + artifact['format'])
        if path:
            raw = read_controlled(self.s.project_dir(self.project), artifact['managed_path'])
            require(digest(raw) == artifact['sha256'], '附件摘要变化，已停止另存。')
            Path(path).write_bytes(raw)

    def export(self):
        require(self.chat, '请先选择对话。')
        replies = [m for m in self.s.conversation_messages(self.project, self.chat)
                   if m['role'] == 'assistant' and m['status'] == 'complete']
        require(replies, '还没有可导出的完整回复。')
        path = filedialog.asksaveasfilename(defaultextension='.md', filetypes=[('Markdown', '*.md'), ('文本', '*.txt')])
        if path:
            Path(path).write_text(replies[-1]['content'], encoding='utf-8')

    def refresh(self):
        if not self.project:
            self.display(self.history, '创建项目后，可在同一段对话中切换 Agent。')
            return
        rows = self.s.conversation_messages(self.project, self.chat) if self.chat else []
        lines = []
        for row in rows:
            who = '你' if row['role'] == 'user' else getattr(self, 'names', {}).get(row.get('adapter_id'), 'Agent')
            lines.append(who + '\n' + (row['content'] or row.get('reason', '准备中')))
            if row.get('result_id'):
                files = [a['path'] for a in self.s.get(row['result_id'])['artifacts'] if a['path'] != 'report.md']
                if files:
                    lines.append('附件  ' + '、'.join(files))
        sig = (self.chat, lines)
        if self.signature != sig:
            self.display(self.history, '\n\n'.join(lines), end=True)
            self.signature = sig
        self.chat_state.set('执行中' if self.app.busy else '')
        tasks = [t for t in self.s.rows('task', self.project) if not t.get('conversation_id') or t['status'] in ('reconciling','waiting')]
        ids = {t['id'] for t in tasks}
        for old in self.tasks.get_children():
            if old not in ids:
                self.tasks.delete(old)
        for t in tasks:
            item = dict(text=t['title'], values=(STATES.get(t['status'], t['status']), getattr(self, 'names', {}).get(t['adapter_id'], 'Agent')))
            if self.tasks.exists(t['id']):
                self.tasks.item(t['id'], **item)
            else:
                self.tasks.insert('', 'end', iid=t['id'], **item)
        self.task_detail()
        snap = self.s.snapshot(self.project)
        materials = [f"• {s['name']}   ({s['bytes']} B)" for s in snap['sources']]
        decisions = [m['content'] for m in snap['decisions']]
        self.display(self.materials, '本项目共享的资料\n\n' + '\n'.join(materials) + '\n\n已确认要求\n\n' + '\n'.join(decisions))

    def poll(self):
        try:
            wake=self.s.root/'show-window.request'
            if wake.exists():
                wake.unlink(missing_ok=True)
                self.root.deiconify()
                self.root.lift()
            self.app.tick()
            with self.s.lock:
                if self.signature is None or self.s.db.total_changes != self.last_changes or self.app.busy or getattr(self, 'was_busy', True):
                    self.refresh()
                self.last_changes = self.s.db.total_changes
                self.was_busy = self.app.busy
        finally:
            self.timer = self.root.after(450, self.poll)

    def close(self):
        self.save_draft()
        self.root.withdraw()

    def quit_app(self):
        if self.app.busy and not messagebox.askokcancel('退出工作台', '停止当前执行并关闭窗口？'):
            return
        self.save_draft()
        self.root.after_cancel(self.timer)
        self.app.cancel()
        self.root.destroy()

