"""Local adapter discovery and the isolated worker entry point."""
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .protocol import Problem, digest, require

MAX_REPLY = 256 * 1024


def native_codex():
    if os.name != 'nt':
        return shutil.which('codex')
    direct = shutil.which('codex.exe')
    if direct:
        return direct
    roots = [Path(os.environ.get('APPDATA', Path.home())) / 'npm']
    shim = shutil.which('codex.cmd')
    if shim:
        roots.insert(0, Path(shim).parent)
    for root in roots:
        package = root / 'node_modules/@openai/codex'
        for pattern in ('node_modules/@openai/codex-win32-*/vendor/*/codex/codex.exe',
                        'node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe',
                        'vendor/*/codex/codex.exe', 'vendor/*/bin/codex.exe'):
            for binary in package.glob(pattern):
                if binary.is_file():
                    return str(binary)
    return None


def codebuddy_command():
    if os.name != 'nt':
        native = shutil.which('codebuddy')
        return [native] if native else []
    native = shutil.which('codebuddy.exe')
    standard = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'codebuddy/bin/codebuddy.exe'
    if native or standard.is_file():
        return [native or str(standard)]
    shim = shutil.which('codebuddy.cmd')
    node = shutil.which('node.exe')
    root = Path(shim).parent if shim else Path(os.environ.get('APPDATA', Path.home())) / 'npm'
    script = root / 'node_modules/@tencent-ai/codebuddy-code/bin/codebuddy'
    return [node, str(script)] if node and script.is_file() else []


def local_ollama(route, payload=None, timeout=2):
    conn = http.client.HTTPConnection('127.0.0.1', 11434, timeout=timeout)
    try:
        conn.request('POST' if payload else 'GET', route,
                     json.dumps(payload).encode() if payload else None,
                     {'Content-Type': 'application/json'})
        resp = conn.getresponse()
        data = resp.read(MAX_REPLY * 6 + 4096)
        require(resp.status == 200, f'Ollama 返回 HTTP {resp.status}，请检查本机服务和模型。')
        result = json.loads(data)
        require(isinstance(result, dict) and not result.get('error'), 'Ollama 未完成请求。')
        return result
    finally:
        conn.close()


def ollama_models():
    rows = local_ollama('/api/tags')['models']
    return [row['name'] for row in rows if row.get('name') and not row['name'].endswith('-cloud') and ':cloud' not in row['name']]


def register(store, kind, name, **details):
    require(kind in ('codex', 'codebuddy', 'ollama', 'stdio', 'desktop'), '未知接入方式。')
    if kind in ('codex', 'codebuddy', 'stdio', 'desktop'):
        path = Path(details['executable'])
        require(path.is_absolute() and path.is_file() and os.access(path, os.X_OK)
                and (os.name != 'nt' or path.suffix.lower() == '.exe'), '请选择本机可执行程序（Windows .exe）。')
        args = details.get('arguments', [])
        require(isinstance(args, list) and all(isinstance(a, str) and '\0' not in a for a in args), '参数应为 JSON 字符串数组。')
    require(isinstance(name, str) and 0 < len(name.strip()) <= 100, '名称须为 1 至 100 字。')
    key = kind + '\n' + name.strip()
    ident = 'external_' + digest(key.encode())[:20]
    record = dict(id=ident, name=name.strip(), kind=kind, **details)
    with store.lock:
        old = next((r for r in store.rows('external_agent') if r['id'] == ident), None)
        if old and old!=record and kind=='desktop':
            require(not any(t['adapter_id']==ident and t['status'] not in ('succeeded','failed','cancelled')
                            for t in store.rows('task')),'请先核对或结束当前客户端的执行。')
        else:
            require(old is None or old == record, '同名接入配置已存在，请使用新名称。')
        return store.put('external_agent', record)


def worker():
    if os.name == 'nt':
        from .job import contain_worker
        contain_worker()
    packet = json.loads(sys.stdin.buffer.read())
    profile, prompt = packet['agent'], packet['prompt']
    if profile['kind'] == 'desktop':
        import threading
        from .native_desktop import Desktop, hash_rows
        from .protocol import write_json, encoded, digest
        link=packet['link']
        def intent():
            write_json(Path(packet['directory'])/'native-submit-intent.json', {'link':link['id'],'prompt_hash':digest(prompt.encode())})
        body,snapshot=Desktop(profile).turn(link,prompt,intent,threading.Event())
        receipt=dict(link=link['id'],before=link['anchor'],identity=link['identity'],
                     count=len(snapshot['rows']),anchor=hash_rows(snapshot['rows']))
        require(len(body.encode())<=MAX_REPLY,'原生回复过长。')
        sys.stdout.buffer.write(encoded(dict(body=body,receipt=receipt)).encode())
        return
    if profile['kind'] == 'ollama':
        model = profile['model']
        info = local_ollama('/api/show', {'model': model})
        require(not any(info.get(k) for k in ('remote_model', 'remote_host'))
                and model in ollama_models(), '请选择已安装在本机的 Ollama 模型。')
        reply = local_ollama('/api/chat', {'model': model, 'stream': False,
                             'messages': [{'role': 'user', 'content': prompt}]}, timeout=1800)
        require(reply.get('done') is True, '模型未返回完成标记。')
        body = reply['message']['content'].encode()
    else:
        argv = [profile['executable'], *profile.get('arguments', [])]
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        if profile['kind'] == 'codex':
            for key in ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'CODEX_ACCESS_TOKEN'):
                env.pop(key, None)
            argv += ['exec', '--ignore-user-config', '-c', 'model_provider="openai"',
                     '-c', 'forced_login_method="chatgpt"', '--sandbox', 'read-only',
                     '--skip-git-repo-check', '--ephemeral', '--json', '--color', 'never', '-']
        elif profile['kind'] == 'codebuddy':
            allowed = {'HOME', 'USER', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'LOCALAPPDATA',
                       'APPDATA', 'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP',
                       'TMP', 'TMPDIR', 'LANG', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY'}
            env = {k: v for k,v in os.environ.items() if k.upper() in allowed}
            env.update(DISABLE_AUTOUPDATER='1', DISABLE_TELEMETRY='1')
            argv += ['--print', '--output-format', 'text', '--no-session-persistence',
                     '--tools', '', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
                     '--setting-sources', '']
        # Payload travels only on stdin; a shell never interprets user text.
        import tempfile
        with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as errors:
            source.write(prompt.encode())
            source.seek(0)
            with subprocess.Popen(argv, stdin=source, stdout=subprocess.PIPE, stderr=errors,
                                  cwd=packet['directory'], env=env) as child:
                output_limit=4*1024*1024 if profile['kind']=='codex' else MAX_REPLY
                body = child.stdout.read(output_limit + 1)
                if len(body) > output_limit:
                    child.kill()
                status = child.wait()
                require(len(body) <= output_limit, '命令行输出超过接收上限。')
                if profile['kind']=='codex' and body:
                    from .codex_output import final_message
                    body=final_message(body,status)
                if status:
                    errors.seek(0, 2)
                    errors.seek(max(0, errors.tell() - 2048))
                    from .protocol import redact
                    raise Problem(f'Agent 退出码 {status}。' + redact(errors.read().decode('utf-8', 'replace')))
    require(body.strip() and len(body) <= MAX_REPLY, 'Agent 返回空回复或回复超过 256 KiB。')
    body.decode('utf-8')
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()

