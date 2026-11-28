"""Validate workbench storage before creating state or following project paths."""
import ctypes
import os
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path

from .protocol import Problem, require


def local_volume(path):
    if os.name == 'nt':
        from .windows_io import local_disk
        return local_disk(path)
    if sys.platform != 'darwin':
        # Other POSIX platforms are supported for development.
        return True
    # Darwin getattrlist(2), ATTR_VOL_INFO | ATTR_VOL_MOUNTFLAGS, MNT_LOCAL.
    class Attributes(ctypes.Structure):
        _fields_ = [('count', ctypes.c_uint16), ('reserved', ctypes.c_uint16),
                    ('common', ctypes.c_uint32), ('volume', ctypes.c_uint32),
                    ('directory', ctypes.c_uint32), ('file', ctypes.c_uint32), ('fork', ctypes.c_uint32)]
    attrs = Attributes(count=5, volume=0x80004000)
    result = (ctypes.c_uint32 * 2)()
    status = ctypes.CDLL(None).getattrlist(os.fsencode(path), ctypes.byref(attrs),
                                           result, ctypes.sizeof(result), 0)
    return status == 0 and result[0] == ctypes.sizeof(result) and bool(result[1] & 0x1000)


def local_directory(path):
    path = Path(path).expanduser().absolute()
    # macOS exposes /tmp and /var as system aliases, including NSTemporaryDirectory.
    if sys.platform == 'darwin' and path.parts[1:2] in [('var',), ('tmp',)]:
        path = Path('/private', *path.parts[1:])
    require('..' not in path.parts and path.resolve() == path,
            '工作台数据目录不可通过符号链接重定向。', 'storage_path')
    names = [p.casefold() for p in path.parts]
    require(not any(p in {'cloudstorage', 'mobile documents', '.dropbox', 'dropbox', 'onedrive',
                          'icloud drive', 'google drive', 'googledrive', '坚果云'}
                    or p.startswith(('onedrive - ', 'dropbox (')) for p in names),
            '工作台数据须保存在本机，请移出云盘同步目录。', 'storage_path')
    existing = next(p for p in (path, *path.parents) if p.exists())
    require(existing.is_dir() and local_volume(existing),
            '无法确认数据目录位于本机磁盘。', 'storage_path')
    return path


@contextmanager
def new_project_directory(root, project_id):
    parent = local_directory(root / 'projects')
    try:
        parent.mkdir(mode=0o700, exist_ok=True)
    except FileExistsError:
        # Some managed macOS sandboxes report EEXIST for a concurrent mkdir
        # even when the directory is now present; verify rather than fail.
        require(parent.is_dir() and not parent.is_symlink(), '项目目录父路径不可用。', 'storage_path')
    directory = parent / project_id
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise Problem('项目目录已存在，请核对原项目。', 'duplicate', 409) from exc
    try:
        yield directory
    except BaseException:
        shutil.rmtree(directory)
        raise
