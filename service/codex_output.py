"""Interpret terminal Codex exec JSONL events, never model prose, as provider signals."""
import json
import re
from .protocol import Problem, require, redact


class QuotaRejected(Problem):
    pass


def final_message(raw, status):
    body=None
    failure=None
    completed=False
    tool_seen=False
    for line in raw.splitlines():
        event=json.loads(line)
        kind=event.get('type')
        item=event.get('item',{})
        if kind in ('item.started','item.updated','item.completed'):
            if item.get('type')=='agent_message' and kind=='item.completed':
                body=item.get('text')
            elif item.get('type') not in ('agent_message','reasoning','todo_list'):
                tool_seen=True
        elif kind=='turn.failed':
            failure=event.get('error')
        elif kind=='turn.completed':
            completed=True
    if status and failure and not completed:
        error=failure.get('message','') if isinstance(failure,dict) else ''
        details=json.dumps(failure)
        code=re.search(r'\b(?:usage_limit_reached|usage_limit_exceeded|UsageLimitExceeded)\b',details,re.I)
        known=re.search(r"(?:you(?:'ve| have) hit your usage limit|usage limit (?:has been reached|exceeded))",error,re.I)
        if (code or known) and not tool_seen and not body:
            raise QuotaRejected('Codex 官方回合已因额度限制结束。','quota')
        raise Problem(redact(error)[:1200] or 'Codex 未完成此回合。')
    require(not status and completed and not failure and isinstance(body,str) and body.strip(),'Codex 未返回完整的终止回执。')
    return body.encode()

