# instance_lock.py (Windows)
# Single-instance guard backed by a named Win32 mutex. Closes duplicate
# handles on contention and explicitly releases the mutex on shutdown.

import win32api
import win32event


def acquire_lock(app_name: str):
    mutex_name = f"{app_name}_SingleInstance"
    mutex_handle = win32event.CreateMutex(None, True, mutex_name)

    if win32api.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        if mutex_handle:
            win32api.CloseHandle(mutex_handle)
        return None

    return mutex_handle


def release_lock(handle):
    if not handle:
        return
    try:
        win32event.ReleaseMutex(handle)
    except Exception:
        pass
    try:
        win32api.CloseHandle(handle)
    except Exception:
        pass
