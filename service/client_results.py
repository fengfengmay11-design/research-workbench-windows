"""Save final text from a confirmed native client turn in its own attempt directory."""
import os
import uuid
from pathlib import Path
from .protocol import encoded, now, require, result_template


def atomic_output(directory, name, data):
    """Symlink-safe atomic write: temp file inside the dir, fsync, then rename."""
    if os.name == 'nt':
        from .windows_io import regular_path
        folder = regular_path(directory)
        temp = folder / ('.' + uuid.uuid4().hex + '.tmp')
        try:
            with temp.open('xb') as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, folder / name)
        finally:
            temp.unlink(missing_ok=True)
        return
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temp = '.' + uuid.uuid4().hex + '.tmp'
    try:
        raw = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                      0o600, dir_fd=fd)
        with os.fdopen(raw, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass
        os.close(fd)


def write_text_result(attempt, body, client, *, partial=False, artifacts=(), errors=()):
    """Save a confirmed final text reply plus any files produced this turn."""
    require(isinstance(body, str) and body.strip() and len(body.encode()) <= 256 * 1024,
            f'{client} 没有返回可保存的完整文字回复。', 'reply')
    result = result_template(attempt['envelope'])
    extra = [dict(item) for item in artifacts]
    require(all(isinstance(item.get('path'), str) and item.get('path') != 'report.md' for item in extra),
            '本轮文件清单无效。', 'artifacts')
    result.update(started_at=attempt['created_at'], ended_at=now(), outcome='partial' if partial else 'complete',
                  artifacts=[{'path': 'report.md', 'format': 'md', 'purpose': '本轮自然回复'}, *extra],
                  changes=[{'path': 'report.md', 'reason': f'保存{client}的本轮最终回复'},
                           *[{'path': item['path'], 'reason': '本轮生成的文件'} for item in extra]],
                  errors=[dict(item) for item in errors])
    for check in result['validation']:
        if attempt['envelope'].get('conversation_input'):
            check.update(status='unknown', basis='已收到本轮正文；内容准确性尚未独立核验。')
        else:
            check['status'] = 'unknown' if partial else 'pass'
            check['basis'] = '本轮回复已完整收到，内容由项目验收。'
    outputs = Path(attempt['directory']) / 'outputs'
    report = outputs / 'report.md'
    keep_written = report.is_file() and not report.is_symlink() \
        and report.stat(follow_symlinks=False).st_size > 0
    if keep_written:
        result['changes'][0] = {'path': 'report.md', 'reason': f'{client}本轮写入的正文已保留'}
    else:
        atomic_output(outputs, 'report.md', body.encode())
    atomic_output(outputs, 'RESULT.json', encoded(result).encode())
    return result


