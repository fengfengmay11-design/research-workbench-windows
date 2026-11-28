"""Validate Windows filenames and the final path of an opened data handle."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path, PureWindowsPath
import stat

from .protocol import Problem, require


def local_disk(path):
    drive = Path(path).anchor
    return bool(drive and not drive.startswith("\\\\")
                and ctypes.windll.kernel32.GetDriveTypeW(str(drive)) in (2, 3, 6))


def regular_path(path):
    path = Path(path).absolute()
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        require(not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                '受管路径不能包含重解析点或链接。', 'path')
    return path


def read_file(root, parts, limit):
    import msvcrt
    require(all(not PureWindowsPath(p).is_reserved() and not p.endswith((' ', '.'))
                and not any(ord(c) < 32 or c in '<>:"|?*' for c in p) for p in parts),
            '产物路径含有 Windows 保留名称或字符。', 'path')
    try:
        path = regular_path(Path(root).joinpath(*parts))
        with path.open('rb') as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
                    '仅支持大小限制内的单链接普通文件。', 'path')
            name = ctypes.windll.kernel32.GetFinalPathNameByHandleW
            name.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
            name.restype = wintypes.DWORD
            buf = ctypes.create_unicode_buffer(32768)
            size = name(msvcrt.get_osfhandle(stream.fileno()), buf, len(buf), 0)
            require(0 < size < len(buf) and Path(buf.value.removeprefix('\\\\?\\')) == path,
                    '文件实际位置发生变化。', 'path')
            body = stream.read(limit + 1)
            require(len(body) <= limit, '文件太大。', 'size')
            return body
    except OSError as exc:
        raise Problem('无法读取受管文件。', 'path') from exc

