"""Foreground tests. The launcher owns and removes all synthetic conversations."""
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from service import agents, skills
from service.desktop_run import Workbench
from service.instance import single_instance
from service.protocol import Problem, read_controlled


class TestDesktop(unittest.TestCase):
    def setUp(self):
        self.base = Path(os.environ['WORKBENCH_DATA_ROOT'])
        self.assertTrue((self.base / '.workbench-test-session').exists())
        self.root = self.base / ('中文 space ' + self._testMethodName)
        self.app = Workbench(self.root)
        self.addCleanup(lambda: self.app.close())
        self.store = self.app.store
        self.project = self.store.create_project({'name':'验收', 'objective':'test'})['id']
        self.chat = self.app.chats.create(self.project)['id']

    def register(self, name, program):
        return agents.register(self.store, 'stdio', name, executable=sys.executable, arguments=['-c', program])['id']

    def wait(self):
        self.app.thread.join(30)
        self.assertFalse(self.app.busy)

    def send(self, agent, message):
        reply = self.app.send(self.chat, agent, message)
        self.wait()
        return self.store.get(reply['id'])

    def test_relay_reports_reopen(self):
        a = self.register('A', "import sys; data=sys.stdin.buffer.read(); assert b'source-314' in data and b'skill-xyz' in data; print('first-reply')")
        b = self.register('B', "import sys; assert b'first-reply' in sys.stdin.buffer.read(); print('second-reply')")
        source = self.root / '中文 资料.md'
        source.write_text('source-314', encoding='utf-8')
        self.store.add_source(self.project, {'path':str(source)})
        skill = self.root / 'skill'
        skill.mkdir()
        (skill/'SKILL.md').write_text('# skill-xyz', encoding='utf-8')
        skills.import_skill(self.store, skill)
        reply = self.send(a, '问题一')
        self.assertEqual(reply['status'], 'complete', reply.get('reason'))
        self.assertEqual(self.send(b, '继续')['content'].strip(), 'second-reply')
        t = self.store.create_task(self.project, dict(title='报告', task_type='report', adapter_id=a))
        self.app.start(t['id'])
        self.wait()
        task = self.store.get(t['id'])
        self.assertEqual(task['status'], 'verifying', task['reason'])
        self.store.approve_result(task['pending_result_id'], 'checked', self.store.get(self.project)['revision'])
        self.app.close()
        self.app = Workbench(self.root)
        self.store = self.app.store
        self.assertTrue(self.store.get(self.project)['current_report_id'])
        self.assertEqual(len(self.store.conversation_messages(self.project, self.chat)), 4)

    def test_document_attachments(self):
        import io
        from docx import Document
        agent = self.register('writer', "import sys;sys.stdout.buffer.write('研究报告'.encode('utf-8'))")
        reply = self.send(agent, '请生成 Word 和 PDF 文件')
        self.assertEqual(reply['status'], 'complete', reply.get('reason'))
        files = self.store.get(reply['result_id'])['artifacts']
        docs = {a['format']: read_controlled(self.store.project_dir(self.project), a['managed_path']) for a in files}
        self.assertEqual(Document(io.BytesIO(docs['docx'])).paragraphs[0].text, '研究报告')
        self.assertTrue(docs['pdf'].startswith(b'%PDF-') and docs['pdf'].rstrip().endswith(b'%%EOF'))

    def test_failure_and_cancel(self):
        bad = self.register('bad', "raise SystemExit(13)")
        failed = self.send(bad, 'fail')
        self.assertEqual(failed['status'], 'failed', failed)
        delay = self.register('delay', "import time;time.sleep(120)")
        reply = self.app.send(self.chat, delay, 'cancel')
        time.sleep(.5)
        self.app.cancel()
        self.wait()
        self.assertEqual(self.store.get(reply['id'])['status'], 'cancelled')

    def test_single_instance(self):
        with single_instance(self.root):
            with self.assertRaises(Problem):
                with single_instance(self.root):
                    pass

    def test_link_and_relative_path(self):
        file = self.root / 'data.txt'
        file.write_bytes(b'abc')
        self.assertEqual(read_controlled(self.root, 'data.txt'), b'abc')
        os.link(file, self.root/'hardlink.txt')
        for name in ('data.txt', '../data.txt'):
            with self.assertRaises((OSError, Problem)):
                read_controlled(self.root, name)
        if os.name == 'nt':
            for name in ('NUL', 'data.txt:alt', 'C:foo'):
                with self.assertRaises(Problem):
                    read_controlled(self.root, name)

    def test_window_and_chat_controls(self):
        import tkinter as tk
        from service.ui import Window
        agent = self.register('Window Agent', "print('GUI-OK')")
        root = tk.Tk()
        self.addCleanup(root.destroy)
        window = Window(root, self.app)
        self.addCleanup(lambda: root.after_cancel(window.timer))
        root.update()
        self.assertTrue(window.tabs.winfo_ismapped())
        self.assertEqual(window.selected_agent(), agent)
        window.editor.insert('1.0', '窗口发送')
        window.send()
        self.wait()
        window.refresh()
        self.assertIn('GUI-OK', window.history.get('1.0', 'end'))
        self.assertEqual(window.editor.get('1.0', 'end-1c'), '')


if __name__ == '__main__':
    unittest.main()

