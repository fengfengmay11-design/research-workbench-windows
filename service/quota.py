"""Read official Codex account limits without creating a thread or sending a turn."""
import hashlib
import json
import math
import os
import queue
import subprocess
import threading
import signal


def summarize(account, result):
    if not isinstance(account, dict) or account.get('type') != 'chatgpt':
        return None
    identity = account.get('accountId') or account.get('id') or account.get('email')
    if not isinstance(identity, str) or not identity.strip():
        return None
    owner = hashlib.sha256(identity.strip().casefold().encode()).hexdigest()
    flat = result.get('rateLimits')
    by_id = result.get('rateLimitsByLimitId') or {}
    bucket = by_id.get('codex') or flat
    if not isinstance(bucket, dict) or bucket.get('limitId') not in (None, 'codex'):
        return None
    windows = [bucket.get(k) for k in ('primary', 'secondary') if bucket.get(k) is not None]
    valid = all(isinstance(w, dict) and type(w.get('usedPercent')) in (float, int)
                and math.isfinite(w['usedPercent']) and 0 <= w['usedPercent'] <= 100 for w in windows)
    if not valid:
        return None
    blocked = [w for w in windows if w['usedPercent'] >= 100]
    flag = bucket.get('rateLimitReachedType') or bucket.get('spendControlReached')
    if not windows and not flag:
        return None
    reset = max((w['resetsAt'] for w in blocked if type(w.get('resetsAt')) is int), default=0)
    return dict(owner=owner, exhausted=bool(flag or blocked), reset=reset)


def probe(profile):
    env = {k: v for k,v in os.environ.items() if k not in (
        'OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'CODEX_ACCESS_TOKEN')}
    args = [profile['executable'], '-c', 'forced_login_method="chatgpt"', 'app-server', '--listen', 'stdio://']
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, start_new_session=os.name!='nt', creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0) as proc:
        replies = queue.Queue()
        def receive():
            try:
                for line in proc.stdout:
                    value = json.loads(line)
                    if 'id' in value:
                        replies.put(value)
            except (ValueError, OSError):
                pass
            finally:
                replies.put(None)
        reader = threading.Thread(target=receive, daemon=True)
        reader.start()
        def send(data):
            proc.stdin.write(json.dumps(data).encode()+b'\n')
            proc.stdin.flush()
        def call(i, method, params):
            send(dict(id=i, method=method, params=params))
            value = replies.get(timeout=12)
            if not value or value.get('id') != i or 'result' not in value:
                raise ValueError('官方额度接口未返回有效数据。')
            return value['result']
        try:
            call(1, 'initialize', {'clientInfo': {'name':'research_workbench','version':'1.0'},'capabilities':{}})
            send({'method':'initialized'})
            account = call(2, 'account/read', {'refreshToken':False}).get('account')
            return summarize(account, call(3, 'account/rateLimits/read', {}))
        except (OSError, ValueError, queue.Empty):
            return None
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if os.name=='nt':
                    proc.kill()
                else:
                    os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
            reader.join(timeout=2)

