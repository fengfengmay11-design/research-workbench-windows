"""Windows desktop entry point, also used by the packaged executable."""
import argparse
import os
from pathlib import Path
import sys


def main():
    if sys.argv[1:] == ['--desktop-snapshot']:
        from service.desktop_config import snapshot_worker
        try:
            snapshot_worker()
        except Exception as exc:
            sys.stderr.buffer.write(str(exc).encode('utf-8','replace'))
            return 1
        return 0
    if sys.argv[1:] == ['--agent-worker']:
        from service.agents import worker
        from service.codex_output import QuotaRejected
        try:
            worker()
        except QuotaRejected:
            return 73
        except Exception as exc:
            sys.stderr.buffer.write(str(exc).encode('utf-8', 'replace'))
            return 1
        return 0
    import tkinter as tk
    from tkinter import messagebox
    from service.instance import single_instance
    from service.desktop_run import Workbench
    from service.ui import Window
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=os.environ.get('WORKBENCH_DATA_ROOT')
                        or Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'ResearchWorkbench')
    parser.add_argument('--smoke-test', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = tk.Tk()
    root.withdraw()
    try:
        if os.name == 'nt':
            from service.job import contain_worker
            contain_worker()
        with single_instance(args.root) as directory:
            app = Workbench(directory)
            try:
                window = Window(root, app)
                root.deiconify()
                if args.smoke_test:
                    if not (directory / '.workbench-test-session').is_file():
                        raise ValueError('窗口验收需要临时数据根。')
                    root.update()
                    assert window.tabs.winfo_ismapped() and root.winfo_width() > 700
                    from service.rendering import render
                    for fmt in ('docx', 'pdf'):
                        (directory / ('中文.' + fmt)).write_bytes(render('中文验收', fmt))
                    (directory / 'window-opened').write_text('ok', encoding='utf-8')
                    root.after(50, root.destroy)
                root.mainloop()
            finally:
                app.close()
    except Exception as exc:
        if getattr(exc,'code',None)=='already_open' and not args.smoke_test:
            (args.root/'show-window.request').touch()
            root.destroy()
            return 0
        if args.smoke_test:
            raise
        messagebox.showerror('研究工作台', str(exc), parent=root)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

