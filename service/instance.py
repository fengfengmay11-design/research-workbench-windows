"""Hold one OS-released lock per data root until the desktop window exits."""
from contextlib import contextmanager
import os
from .local_storage import local_directory
from .protocol import Problem


@contextmanager
def single_instance(directory):
    root = local_directory(directory)
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'workbench.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Problem('此数据目录已在另一个工作台窗口中打开。','already_open') from exc
        yield root

