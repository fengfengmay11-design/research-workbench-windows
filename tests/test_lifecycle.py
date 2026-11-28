import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from service import agents, quota
from service.desktop_run import Workbench
from service.instance import single_instance


class Lifecycle(unittest.TestCase):
    def setUp(self):
        base=Path(os.environ['WORKBENCH_DATA_ROOT'])
        assert (base/'.workbench-test-session').exists()
        self.root=base/self._testMethodName
        self.root.mkdir()
        self.app=Workbench(self.root)
        self.addCleanup(lambda:self.app.close())
        s=self.app.store
        self.pid=s.create_project(dict(name='CI',objective='test'))['id']
        self.chat=self.app.chats.create(self.pid)['id']

    def test_official_quota_wait_restart_resume_once(self):
        profile=agents.register(self.app.store,'codex','official',executable=sys.executable)
        # Only the official provider and the model executable are replaced in this test.
        def official(exhausted,owner='synthetic'):
            return quota.summarize(dict(type='chatgpt',id=owner),{'rateLimits':{
                'limitId':'codex','primary':{'usedPercent':100 if exhausted else 10,'resetsAt':1}}})
        with patch('service.quota.probe',return_value=official(True)):
            r=self.app.send(self.chat,profile['id'],'hello')
            self.app.thread.join(5)
        tid=r['task_id']
        self.assertEqual(self.app.store.get(tid)['status'],'waiting')
        self.app.close()
        self.app=Workbench(self.root)
        for obs in (None,official(False,'other-account'),official(True)):
            with patch('service.quota.probe',return_value=obs):
                self.app.next_probe.clear(); self.app.tick(); self.app.monitor.join(5)
                self.assertEqual(self.app.store.get(tid)['status'],'waiting')
        with patch('service.quota.probe',return_value=official(False)):
            self.app.next_probe.clear()
            self.app.tick(); self.app.monitor.join(5); self.app.thread.join(15)
            # The dummy CLI fails exec and cannot be retried as quota a second time.
            self.assertEqual(self.app.store.get(tid)['lease_epoch'],2)
            self.assertEqual(self.app.store.get(tid)['status'],'failed')
            self.app.tick()
            self.assertEqual(len(self.app.store.rows('attempt')),2)

    @unittest.skipUnless(os.name=='nt','compiled Windows RPC fixture')
    def test_real_process_recovers_and_delivers_once(self):
        exe=self.root/'QuotaFixture.exe'
        compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        subprocess.run([compiler,'/nologo','/r:System.Web.Extensions.dll','/out:'+str(exe),
                        Path(__file__).with_name('QuotaFixture.cs')],check=True)
        p=agents.register(self.app.store,'codex','RPC',executable=str(exe))
        r=self.app.send(self.chat,p['id'],'hello');self.app.thread.join(30)
        tid=r['task_id']
        self.assertEqual(self.app.store.get(tid)['status'],'waiting')
        self.assertFalse((self.root/'exec-count').exists())
        self.app.close(); self.app=Workbench(self.root)
        (self.root/'available').touch()
        self.app.tick();self.app.monitor.join(30);self.app.thread.join(30)
        self.assertEqual(self.app.store.get(r['id'])['content'].strip(),'resumed-reply')
        self.assertEqual(self.app.store.get(tid)['lease_epoch'],2)
        self.app.close();self.app=Workbench(self.root);self.app.tick()
        self.assertEqual((self.root/'exec-count').read_text().splitlines(),['1'])
        (self.root/'reject-once').touch()
        reply=self.app.send(self.chat,p['id'],'second official turn')
        self.app.thread.join(30)
        task=self.app.store.get(reply['task_id'])
        self.assertEqual(task['status'],'waiting',task['reason'])
        (self.root/'available').touch()
        self.app.tick();self.app.monitor.join(30);self.app.thread.join(30)
        self.assertEqual(self.app.store.get(reply['id'])['content'].strip(),'resumed-reply')
        self.assertEqual((self.root/'exec-count').read_text().splitlines(),['1','1','1'])

    def test_cancel_quota_wait_survives_restart(self):
        profile=agents.register(self.app.store,'codex','cancel',executable=sys.executable)
        with patch('service.quota.probe',return_value={'owner':'one','exhausted':True,'reset':time.time()+3600}):
            reply=self.app.send(self.chat,profile['id'],'hello')
            self.app.thread.join(10)
        self.app.tick()
        self.assertIsNone(self.app.monitor)
        self.app.cancel_wait(reply['task_id'])
        self.app.close(); self.app=Workbench(self.root); self.app.tick()
        self.assertEqual(self.app.store.get(reply['task_id'])['status'],'cancelled')
        self.assertEqual(len(self.app.store.rows('attempt')),1)

    def test_hidden_window_relaunch_continues(self):
        import tkinter as tk
        from service.ui import Window
        agent=agents.register(self.app.store,'stdio','delayed',executable=sys.executable,
                              arguments=['-c',"import time;time.sleep(1.4);print('complete-after-close')"])
        with single_instance(self.root):
            gui=tk.Tk()
            self.addCleanup(gui.destroy)
            window=Window(gui,self.app)
            self.addCleanup(lambda:gui.after_cancel(window.timer))
            gui.update()
            window.agent.set(agent['name'])
            window.editor.insert('1.0','hello')
            window.send()
            gui.tk.call(gui.protocol('WM_DELETE_WINDOW'))
            self.assertEqual(gui.state(),'withdrawn')
            self.app.thread.join(15)
            self.assertIn('complete-after-close',self.app.store.conversation_messages(self.pid,self.chat)[-1]['content'])
            command=[sys.executable,str(Path(__file__).resolve().parents[1]/'workbench.py'),'--root',str(self.root)]
            subprocess.run(command,check=True,timeout=15)
            deadline=time.monotonic()+5
            while gui.state()=='withdrawn' and time.monotonic()<deadline:
                gui.update(); time.sleep(.04)
            self.assertEqual(gui.state(),'normal')
            self.assertEqual(len(self.app.store.rows('attempt')),1)

