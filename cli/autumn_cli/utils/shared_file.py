"""Replace a file that other programs may have open.

On Windows ``os.replace`` fails with "Access is denied" while anything has the
target open, even an antivirus scan of a file written a moment ago. A POSIX
rename does not, provided the other program opened the file with delete sharing.
Scanners do; Python's ``open`` does not, so read such files with
``opener=shared_opener``. Elsewhere these are the ordinary calls.
"""

from __future__ import annotations

import os
import sys

if sys.platform == "win32":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _DELETE = 0x00010000
    _SHARE_ALL = 0x7  # read | write | delete
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _FILE_RENAME_INFO_EX = 22
    _REPLACE_IF_EXISTS = 0x1
    _POSIX_SEMANTICS = 0x2
    # Not NTFS, or Windows older than 10 1607: invalid function, not supported,
    # invalid parameter.
    _UNSUPPORTED = (1, 50, 87)

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    def _last_error(path: str) -> OSError:
        code = ctypes.get_last_error()
        return OSError(None, ctypes.FormatError(code).strip(), path, code)

    def _open_handle(path: str, access: int) -> int:
        handle = _kernel32.CreateFileW(
            path, access, _SHARE_ALL, None, _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None
        )
        if handle == _INVALID_HANDLE:
            raise _last_error(path)
        return handle

    def _posix_rename(source: str, target: str) -> None:
        size = len(target.encode("utf-16-le"))

        class FileRenameInfo(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("RootDirectory", wintypes.HANDLE),
                ("FileNameLength", wintypes.DWORD),
                ("FileName", wintypes.WCHAR * (size // 2 + 1)),
            ]

        info = FileRenameInfo(_REPLACE_IF_EXISTS | _POSIX_SEMANTICS, None, size, target)
        handle = _open_handle(source, _DELETE)
        try:
            if not _kernel32.SetFileInformationByHandle(
                handle, _FILE_RENAME_INFO_EX, ctypes.byref(info), ctypes.sizeof(info)
            ):
                raise _last_error(target)
        finally:
            _kernel32.CloseHandle(handle)

    def replace_file(source: str | os.PathLike, target: str | os.PathLike) -> None:
        """Atomically move ``source`` over ``target``."""
        try:
            _posix_rename(os.path.abspath(source), os.path.abspath(target))
        except OSError as error:
            if error.winerror not in _UNSUPPORTED:
                raise
            os.replace(source, target)

    def shared_opener(path: str, flags: int) -> int:
        """``open`` opener for reading a file without blocking its replacement."""
        return msvcrt.open_osfhandle(_open_handle(os.fspath(path), _GENERIC_READ), flags)

else:
    replace_file = os.replace
    shared_opener = None
