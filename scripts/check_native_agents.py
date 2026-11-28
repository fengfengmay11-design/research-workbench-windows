"""Windows release integration, using synthetic inputs and a real local model."""
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from service import agents
from service.desktop_run import Workbench

root = Path(os.environ['WORKBENCH_DATA_ROOT'])
assert (root / '.workbench-test-session').is_file()
binary = agents.native_codex()
assert binary and Path(binary).suffix.lower() == '.exe', 'Cannot locate native Codex after npm installation'
print(subprocess.check_output([binary, '--version'], text=True).strip())
help_text = subprocess.check_output([binary, 'exec', '--help'], text=True, encoding='utf-8')
assert all(flag in help_text for flag in ('--ephemeral', '--ignore-user-config', '--sandbox'))
print('Native Codex executable and required flags verified; no account used.')

buddy = agents.codebuddy_command()
assert buddy, 'Cannot locate Windows CodeBuddy CLI'
help_text = subprocess.check_output([*buddy, '--help'], text=True, encoding='utf-8')
assert all(flag in help_text for flag in ('--no-session-persistence', '--tools', '--strict-mcp-config'))
print('Native CodeBuddy launch and headless flags verified; no account used.')

app = Workbench(root)
try:
    model = 'smollm2:135m'
    assert model in agents.ollama_models(), 'Local model unavailable'
    selected = agents.register(app.store, 'ollama', 'Local test model', model=model)
    project = app.store.create_project(dict(name='Model check', objective='Answer a short question in English'))
    chat = app.chats.create(project['id'])
    reply = app.send(chat['id'], selected['id'], 'Answer in English: What is the capital of France?')
    app.thread.join(180)
    assert not app.busy, 'Local inference timed out'
    result = app.store.get(reply['id'])
    assert result['status'] == 'complete' and result['content'].strip(), result.get('reason')
    print('Ollama local inference completed:', result['content'][:200].encode('ascii', 'backslashreplace').decode())
finally:
    app.close()
