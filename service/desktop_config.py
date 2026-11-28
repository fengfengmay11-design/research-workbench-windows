"""Desktop account and conversation inspection in a bounded UIA helper process."""
import json
import os
from pathlib import Path
import subprocess
import sys
from .protocol import Problem, encoded, require
from .native_desktop import VENDORS, selector_map


def worker_command(flag):
    return ([sys.executable] if getattr(sys,'frozen',False) else
            [sys.executable,str(Path(__file__).resolve().parents[1]/'workbench.py')])+[flag]


def inspect_native(profile, expected=None):
    command=worker_command('--desktop-snapshot')
    result=subprocess.run(command,input=encoded(dict(profile=profile,expected=expected)).encode(),
                          capture_output=True,timeout=18,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    require(result.returncode==0,result.stderr.decode('utf-8','replace')[-1200:] or '无法读取原生窗口。')
    return json.loads(result.stdout)


def native_register(store,vendor,executable,selectors):
    from .agents import register
    require(vendor in VENDORS and os.name=='nt','桌面通道需要 Windows。')
    return register(store,'desktop',VENDORS[vendor]+'桌面', vendor=vendor, executable=str(executable),
                    selectors=selector_map(selectors))


def snapshot_worker():
    from .native_desktop import Desktop
    request=json.loads(sys.stdin.buffer.read())
    snapshot=Desktop(request['profile']).snapshot(request.get('expected'))
    sys.stdout.buffer.write(encoded(snapshot).encode())

