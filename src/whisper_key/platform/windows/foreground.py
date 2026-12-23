# foreground.py (Windows)
# Reports the focused window's exe name, full path, and title for per-app rules.
# Uses PROCESS_QUERY_LIMITED_INFORMATION + QueryFullProcessImageNameW so elevated
# windows resolve cleanly, with explicit 64-bit ctypes handle signatures.

import ctypes
import ctypes.wintypes as wt
import logging
import os

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL('user32', use_last_error=True)
_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wt.HWND
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_user32.GetWindowThreadProcessId.restype = wt.DWORD
_user32.GetWindowTextLengthW.argtypes = [wt.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int

_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)
]
_kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ERROR_INSUFFICIENT_BUFFER = 122


# Queries the executable path for an open process handle, retrying with a
# larger buffer for long paths.
def _query_process_path(handle) -> str:
    for capacity in (1024, 4096, 32768):
        buf = ctypes.create_unicode_buffer(capacity)
        size = wt.DWORD(capacity)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
            return ''
    return ''


def get_foreground_app() -> dict:
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return {}

        pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == 0:
            return {}

        handle = _kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
        )
        if not handle:
            return {}

        try:
            exe_path = _query_process_path(handle)
        finally:
            _kernel32.CloseHandle(handle)

        title_len = _user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(max(0, title_len) + 1)
        if title_len > 0:
            _user32.GetWindowTextW(hwnd, title_buf, title_len + 1)

        return {
            'exe': os.path.basename(exe_path).lower() if exe_path else '',
            'path': exe_path,
            'title': title_buf.value,
        }
    except Exception as e:
        logger.debug(f"Foreground app probe failed: {e}")
        return {}
