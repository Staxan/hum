"""Системные операции hum для Windows и Unix."""
import errno
import os
import subprocess
from typing import Any


def acquire(path):
    """Удерживать блокировку до закрытия файла. Занятый файл даёт None."""
    handle = open(path, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            # Windows разрешает заблокировать байт за концом пустого файла.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return None
        raise
    return handle


def protect(path):
    """Закрыть наследование прав Windows. Доступ получают владелец и SYSTEM."""
    if os.name != 'nt':
        path.chmod(0o600)
        return
    import ctypes as ct
    from ctypes import wintypes as wt
    api = ct.WinDLL('advapi32', use_last_error=True)
    convert = api.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.c_void_p]
    apply = api.SetFileSecurityW
    apply.argtypes = [wt.LPCWSTR, wt.DWORD, ct.c_void_p]
    descriptor = ct.c_void_p()
    if not convert('D:P(A;;FA;;;OW)(A;;FA;;;SY)', 1, ct.byref(descriptor), None):
        raise ct.WinError(ct.get_last_error())
    try:
        # DACL_SECURITY_INFORMATION и PROTECTED_DACL_SECURITY_INFORMATION.
        if not apply(str(path), 0x80000004, descriptor):
            raise ct.WinError(ct.get_last_error())
    finally:
        ct.windll.kernel32.LocalFree(descriptor)


def detached() -> dict[str, Any]:
    """Отделить вспомогательный процесс от консоли Gateway."""
    if os.name == 'nt':
        return {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
    return {'start_new_session': True}
