# safe_io.py
# Shared atomic file writes and advisory cross-platform locking helpers.
# Used by YAML config/data managers so concurrent processes or crashes never
# truncate user files or lose updates written from another window.

import contextlib
import io
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

# In-process lock table prevents threads in the same process from racing on
# POSIX flock (which is per open file description, though separate opens lock
# properly) and Windows byte-range locks (which behave inconsistently across
# threads). Guarded by _PROCESS_LOCKS_GUARD.
_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.Lock] = {}
# Track per-thread held lock paths so same-thread re-entry reuses the already
# acquired advisory lock instead of opening a second POSIX flock() fd and
# deadlocking against itself.
_HELD_LOCKS = threading.local()


def _get_process_lock(key: str) -> threading.Lock:
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[key] = lock
        return lock


def _lock_file_handle(handle) -> None:
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        # Ensure at least 1 byte exists for Windows byte-range locking.
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b' ')
            handle.flush()
            handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_file_handle(handle) -> None:
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# Acquires both an in-process RLock and a cross-process advisory lock on a
# sibling .lock file so the target file itself can be atomically replaced
# without breaking lock identity across processes.
@contextlib.contextmanager
def file_lock(path: os.PathLike | str) -> Iterator[None]:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.parent / f".{target.name}.lock"
    key = str(lock_path)

    held = getattr(_HELD_LOCKS, 'depths', None)
    if held is None:
        held = {}
        _HELD_LOCKS.depths = held

    if held.get(key, 0) > 0:
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return

    proc_lock = _get_process_lock(key)
    with proc_lock:
        # Open with a+b (never 'w') so existing lock content is never truncated
        # before acquiring the advisory lock.
        with open(lock_path, 'a+b') as handle:
            _lock_file_handle(handle)
            held[key] = 1
            try:
                yield
            finally:
                held.pop(key, None)
                with contextlib.suppress(OSError):
                    _unlock_file_handle(handle)


# Writes text atomically via a same-directory temp file + fsync + os.replace.
# Ensures parent directories exist and removes the temp file on failure.
def atomic_write_text(
    path: os.PathLike | str,
    content: str,
    encoding: str = 'utf-8',
    mode: Optional[int] = None,
) -> None:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, 'w', encoding=encoding, newline='') as tmp_file:
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        if mode is not None:
            with contextlib.suppress(OSError):
                os.chmod(tmp_name, mode)
        elif target.exists():
            with contextlib.suppress(OSError):
                existing_mode = target.stat().st_mode & 0o777
                os.chmod(tmp_name, existing_mode)
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


# Dumps YAML into memory first and atomically replaces the target file so a
# serialization error never leaves a half-written config file on disk.
def atomic_write_yaml(
    path: os.PathLike | str,
    data: Any,
    yaml_instance: Any = None,
    lock: bool = True,
) -> None:
    if yaml_instance is None:
        from ruamel.yaml import YAML
        yaml_instance = YAML()
        yaml_instance.preserve_quotes = True

    buffer = io.StringIO()
    yaml_instance.dump(data, buffer)
    rendered = buffer.getvalue()

    if lock:
        with file_lock(path):
            atomic_write_text(path, rendered)
    else:
        atomic_write_text(path, rendered)


# Reads a YAML file under lock, applies mutate_fn(data), and atomically writes
# the result back. Propagates parse errors instead of wiping user data.
def locked_update_yaml(
    path: os.PathLike | str,
    mutate_fn: Callable[[Any], Any],
    yaml_instance: Any = None,
    default_factory: Callable[[], Any] = dict,
) -> Any:
    if yaml_instance is None:
        from ruamel.yaml import YAML
        yaml_instance = YAML()
        yaml_instance.preserve_quotes = True

    target = Path(path).expanduser()
    with file_lock(target):
        if target.exists():
            text = target.read_text(encoding='utf-8')
            data = yaml_instance.load(text)
            if data is None:
                data = default_factory()
        else:
            data = default_factory()

        updated = mutate_fn(data)
        if updated is None:
            updated = data

        buffer = io.StringIO()
        yaml_instance.dump(updated, buffer)
        atomic_write_text(target, buffer.getvalue())
        return updated


# Helper to convert mono or multi-channel numpy audio arrays into 1-D mono
# without interleaving channels (which .flatten() wrongly does on stereo).
def downmix_to_mono(audio_data):
    if getattr(audio_data, 'ndim', 1) == 1:
        return audio_data
    if audio_data.ndim == 2:
        if audio_data.shape[1] == 1:
            return audio_data[:, 0]
        mono = audio_data.mean(axis=1)
        # numpy.mean() promotes integer PCM (e.g. int16) to float64 without
        # rescaling to [-1, 1]; preserve the original integer dtype so callers
        # inspecting dtype do not clip int16 samples as out-of-range floats.
        orig_dtype = getattr(audio_data, 'dtype', None)
        if orig_dtype is not None and getattr(orig_dtype, 'kind', None) in ('i', 'u'):
            return mono.round().astype(orig_dtype)
        return mono
    return audio_data.reshape(-1)
