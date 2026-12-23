# instance_lock.py (Linux)
# Single-instance guard: an exclusive flock on a file in the user's runtime
# directory. The kernel drops the lock when the process dies, so a crash never
# leaves a stale lock behind.

import fcntl
import os
from pathlib import Path

_lock_file = None


def _lock_path(app_name: str) -> Path:
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR')
    base = Path(runtime_dir) if runtime_dir else Path.home()
    return base / f".{app_name}.lock"


def acquire_lock(app_name: str):
    global _lock_file
    lock_file = None
    try:
        # Open without truncating first so a contender never wipes the holder's PID.
        fd = os.open(_lock_path(app_name), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            lock_file = os.fdopen(fd, 'r+', encoding='utf-8')
        except Exception:
            os.close(fd)
            raise
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        # Avoid leaking an earlier handle if the same process acquires again.
        if _lock_file is not None and _lock_file is not lock_file:
            release_lock(_lock_file)
        _lock_file = lock_file
        return lock_file
    except OSError:
        if lock_file is not None:
            lock_file.close()
        return None


def release_lock(handle):
    global _lock_file
    if handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            handle.close()
        except OSError:
            pass
    if handle is _lock_file:
        _lock_file = None
