import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from service import native_desktop,desktop_config
from service.desktop_run import Workbench


@unittest.skipUnless(os.name=='nt','Windows UI Automation')
class NativeDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=Path(os.environ['WORKBENCH_DATA_ROOT'])
        assert (cls.base/'.workbench-test-session').exists()
        cls.exe=cls.base/'WpfChatFixture.exe'
        framework=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319'
        refs=[framework/'WPF'/(n+'.dll') for n in ('PresentationCore','PresentationFramework','WindowsBase')]
        refs.append(framework/'System.Xaml.dll')
        subprocess.run([framework/'csc.exe','/nologo','/target:winexe','/out:'+str(cls.exe),
                        *['/r:'+str(r) for r in refs],Path(__file__).with_name('NativeWindow.cs')],check=True)

    def test_native_windows(self):
        for vendor in native_desktop.VENDORS:
            with self.subTest(vendor=vendor):
                self.exercise(vendor)

    def exercise(self,vendor):
        import tkinter as tk
        from service.ui import Window
        from pywinauto import Application
        count=self.base/(vendor+'.count')
        client=subprocess.Popen([self.exe,vendor,count])
        app=Workbench(self.base/vendor)
        gui=None
        try:
            w=Application(backend='uia').connect(process=client.pid,timeout=15).window(title=vendor)
            w.wait('visible',timeout=15)
            project=app.store.create_project(dict(name='CI',objective='Synthetic'))['id']
            chat=app.chats.create(project)['id']
            selectors={k:{'id':k} for k in native_desktop.FIELDS}
            profile=desktop_config.native_register(app.store,vendor,self.exe,selectors)
            gui=tk.Tk()
            window=Window(gui,app)
            gui.update()
            window.agent.set(profile['name'])
            with patch('tkinter.messagebox.askokcancel',return_value=True),patch('tkinter.messagebox.showinfo'):
                window.bind_native()
                for index in (1,2):
                    window.editor.insert('1.0','hello '+str(index))
                    window.send(); app.thread.join(45)
                    reply=app.store.conversation_messages(project,chat)[-1]
                    self.assertEqual(reply['status'],'complete',reply.get('reason'))
                    self.assertEqual(reply['content'],'fixture reply '+str(index))
                w.child_window(auto_id='external').wrapper_object().invoke()
                window.sync_native(); window.sync_native()
                messages=app.store.conversation_messages(project,chat)
                self.assertEqual([m['content'] for m in messages[-2:]],['external question','external answer'])
                self.assertEqual(len(messages),6)
                window.editor.insert('1.0','slow-for-cancel')
                window.send()
                deadline=time.monotonic()+20
                while len(count.read_text().splitlines())<3 and time.monotonic()<deadline:
                    time.sleep(.1)
                app.cancel();app.thread.join(20)
                pending=app.store.conversation_messages(project,chat)[-1]
                self.assertEqual(pending['status'],'reconciling',pending.get('reason'))
                # Independent client may have received the click. Never replay it after restart.
                app.close()
                app=Workbench(self.base/vendor)
                window.app,window.s=app,app.store
                self.assertEqual(app.store.get(pending['task_id'])['status'],'reconciling')
                app.store.confirm_stopped(pending['task_id'],'CI checked the fixture')
                app.chats.sync(active_only=True)
                self.assertEqual(len(count.read_text().splitlines()),3)
                w.child_window(auto_id='switch').wrapper_object().invoke()
                window.editor.insert('1.0','wrong session');window.send();app.thread.join(30)
                self.assertEqual(app.store.conversation_messages(project,chat)[-1]['status'],'failed')
                self.assertEqual(len(count.read_text().splitlines()),3)
        finally:
            if gui:
                gui.after_cancel(window.timer);gui.destroy()
            app.close()
            client.terminate();client.wait(timeout=10)

