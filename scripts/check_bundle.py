"""Start the real packaged GUI and worker using disposable, synthetic input."""
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(os.environ['WORKBENCH_DATA_ROOT'])
assert (root / '.workbench-test-session').exists()
exe = Path('dist/ResearchWorkbench/ResearchWorkbench.exe').resolve()
subprocess.run([exe, '--root', root, '--smoke-test'], check=True, timeout=60)
assert (root / 'window-opened').read_text() == 'ok'
assert (root / '中文.pdf').read_bytes().startswith(b'%PDF-')
from docx import Document
assert Document(root / '中文.docx').paragraphs[0].text == '中文验收'
packet = dict(agent=dict(kind='stdio', executable=sys.executable,
                         arguments=['-c', "import sys;print(sys.stdin.buffer.read().decode('utf-8'))"]),
              directory=str(root), prompt='bundle smoke')
result = subprocess.run([exe, '--agent-worker'], input=json.dumps(packet).encode(),
                        capture_output=True, check=True, timeout=30)
assert result.stdout.strip() == b'bundle smoke', (result.stdout, result.stderr)
print('Packaged GUI and executable worker passed')

