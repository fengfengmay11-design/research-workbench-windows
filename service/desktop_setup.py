"""Configure a native client from the accessibility controls it actually exposes."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import desktop_config
from .native_desktop import FIELDS, VENDORS, selector_map
from .protocol import require

LABELS = dict(account='账号标识',thread='会话标识或唯一标题',history='消息列表',
              user='用户消息行',assistant='助手消息行',body='行内正文',complete='助手行内完成标记',
              editor='输入框',send='发送按钮')


def inspect_tree(executable):
    import psutil
    from pywinauto import Desktop
    path=Path(executable).resolve()
    ids={p.pid for p in psutil.process_iter(['exe'],ad_value=None) if p.info['exe'] and Path(p.info['exe'])==path}
    choices=[]
    for win in Desktop(backend='uia').windows(visible_only=True):
        if win.process_id() not in ids:
            continue
        for node in win.descendants():
            info=node.element_info
            choices.append({k:v for k,v in dict(id=info.automation_id,name=info.name[:100],
                            type=info.control_type,**{'class':info.class_name}).items() if v})
    require(choices,'没有找到该程序的可访问窗口。请先打开并登录客户端。')
    return choices


def configure(window,vendor):
    require(vendor in VENDORS,'未知客户端。')
    filename=filedialog.askopenfilename(title='选择已打开的'+VENDORS[vendor]+'客户端程序',filetypes=[('Windows 程序','*.exe')])
    if not filename:
        return
    controls=inspect_tree(filename)
    dialog=tk.Toplevel(window.root)
    dialog.title(VENDORS[vendor]+' · 原生控件映射')
    frame=ttk.Frame(dialog,padding=12)
    frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='在客户端显示一段已完成的对话。按用途选择控件；账号、会话和正文需要可读的值。').pack(anchor='w')
    field=ttk.Combobox(frame,state='readonly',values=[LABELS[k] for k in FIELDS])
    field.pack(fill='x'); field.current(0)
    box=tk.Listbox(frame,width=92,height=16,exportselection=False)
    box.pack(fill='both',expand=True)
    for c in controls:
        box.insert('end', '   '.join(c.get(k,'') for k in ('type','id','class','name')))
    selected={}
    value=tk.StringVar()
    ttk.Entry(frame,textvariable=value).pack(fill='x')
    def choose(_):
        if box.curselection():
            c=controls[box.curselection()[0]]
            # Values containing messages, account names and thread titles are volatile.
            sel=({'id':c['id']} if c.get('id') else {k:c[k] for k in ('type','class') if c.get(k)})
            value.set(json.dumps(sel,ensure_ascii=False))
    box.bind('<<ListboxSelect>>',choose)
    status=tk.StringVar(value='可调整 JSON 条件，或导入已有的本机控件映射。')
    ttk.Label(frame,textvariable=status).pack(anchor='w')
    def assign():
        i=field.current()
        selected[FIELDS[i]]=json.loads(value.get())
        status.set('已选择：'+'、'.join(LABELS[k] for k in selected))
        field.current(min(i+1,len(FIELDS)-1))
    def load():
        f=filedialog.askopenfilename(parent=dialog,filetypes=[('控件映射','*.json')])
        if f:
            selected.update(selector_map(json.loads(Path(f).read_text(encoding='utf-8-sig'))))
            status.set('已载入全部控件映射。')
    def save():
        desktop_config.native_register(window.s,vendor,filename,selected)
        window.reload_agents()
        dialog.destroy()
    bar=ttk.Frame(frame);bar.pack(fill='x')
    for title,fn in [('使用当前条件',assign),('导入映射',load),('保存接入',save)]:
        ttk.Button(bar,text=title,command=fn).pack(side='left')

