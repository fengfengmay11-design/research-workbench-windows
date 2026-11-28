"""Verify the shipped GUI and UIA worker processes in a temporary interactive Windows session."""
import json
import os
from pathlib import Path
import subprocess
import time
import win32con
import win32gui
import win32process

root=Path(os.environ['WORKBENCH_DATA_ROOT'])
assert (root/'.workbench-test-session').is_file()
exe=Path('dist/ResearchWorkbench/ResearchWorkbench.exe').resolve()


def window_of(pid):
    found=[]
    def collect(handle,_):
        if win32process.GetWindowThreadProcessId(handle)[1]==pid and win32gui.GetWindowText(handle)=='多 Agent 研究工作台':
            found.append(handle)
    win32gui.EnumWindows(collect,None)
    return next(iter(found),None)


def wait_for(fn,seconds=30):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        result=fn()
        if result:
            return result
        time.sleep(.15)
    raise AssertionError('Timed out waiting for ' + str(fn))


owner=subprocess.Popen([exe,'--root',root])
try:
    handle=wait_for(lambda:window_of(owner.pid))
    wait_for(lambda:win32gui.IsWindowVisible(handle))
    win32gui.PostMessage(handle,win32con.WM_CLOSE,0,0)
    wait_for(lambda:not win32gui.IsWindowVisible(handle))
    assert owner.poll() is None
    subprocess.run([exe,'--root',root],timeout=30,check=True)
    wait_for(lambda:win32gui.IsWindowVisible(handle))
finally:
    owner.terminate();owner.wait(15)

framework=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319'
binary=root/'NativeChat.exe'
refs=[framework/'WPF'/(n+'.dll') for n in ('PresentationCore','PresentationFramework','WindowsBase')]
subprocess.run([framework/'csc.exe','/nologo','/target:winexe','/out:'+str(binary),'/r:'+str(framework/'System.Xaml.dll'),
                *['/r:'+str(p) for p in refs],Path('tests/NativeWindow.cs').resolve()],check=True)
client=subprocess.Popen([binary,'Packaged UIA fixture',root/'count'])
try:
    from pywinauto import Application
    import hashlib
    w=Application(backend='uia').connect(process=client.pid,timeout=15).window(title='Packaged UIA fixture')
    w.wait('visible',timeout=15)
    fields='account thread history user assistant body complete editor send'.split()
    profile=dict(kind='desktop',name='fixture',executable=str(binary),selectors={k:{'id':k} for k in fields})
    def request(flag,data):
        result=subprocess.run([exe,flag],input=json.dumps(data).encode(),capture_output=True,timeout=45)
        assert result.returncode==0,result.stderr.decode('utf-8',errors='replace')
        return json.loads(result.stdout)
    snapshot=request('--desktop-snapshot',dict(profile=profile))
    assert snapshot['rows']==[]
    anchor=hashlib.sha256(b'[]').hexdigest()
    link=dict(id='synthetic',identity=snapshot['identity'],count=0,anchor=anchor)
    result=request('--agent-worker',dict(agent=profile,directory=str(root),prompt='Packaged synthetic turn',link=link))
    assert result['body']=='fixture reply 1' and result['receipt']['count']==2
finally:
    client.terminate();client.wait(15)
print('Packaged window close/reopen and native UI Automation send/read passed.')

