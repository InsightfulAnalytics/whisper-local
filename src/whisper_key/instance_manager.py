# instance_manager.py
# Single-instance guard and graceful takeover for Whisper Local.
# Reads the existing PID from the lock file or PID file, verifies process
# identity before sending SIGTERM, and cleans up only its own PID record.

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from .platform import instance_lock
from .safe_io import atomic_write_text
from .utils import get_user_app_data_path

logger = logging.getLogger(__name__)

_LOCK_RETRY_TIMEOUT = 5.0
_LOCK_RETRY_INTERVAL = 0.1
_WHISPER_MARKERS = (b"whisper-local", b"whisper_key", b"whisperkey")


def _pid_file(app_name: str) -> Path:
    return Path(get_user_app_data_path()) / f"{app_name}.pid"


# Prefer the platform lock file when it records a PID, falling back to the
# app-data PID file so lock/PID path mismatches do not hide a running instance.
def _candidate_pid_files(app_name: str) -> list[Path]:
    paths: list[Path] = []
    lock_path_fn = getattr(instance_lock, "_lock_path", None)
    if callable(lock_path_fn):
        try:
            paths.append(Path(lock_path_fn(app_name)))
        except Exception:
            pass
    elif sys.platform == "darwin":
        paths.append(Path.home() / f".{app_name}.lock")
    pid_path = _pid_file(app_name)
    if pid_path not in paths:
        paths.append(pid_path)
    return paths


def _read_pid_from_file(path: Path) -> Optional[int]:
    if not path.is_file():
        return None
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None
    if pid <= 0 or pid == os.getpid():
        return None
    return pid


def _read_existing_pid(app_name: str) -> Optional[int]:
    for path in _candidate_pid_files(app_name):
        pid = _read_pid_from_file(path)
        if pid is not None:
            return pid
    return None


def _write_pid(app_name: str):
    try:
        atomic_write_text(_pid_file(app_name), str(os.getpid()))
    except OSError as e:
        logger.warning(f"Could not write pid file: {e}")


# Verifies that `pid` actually belongs to a Whisper Local process before
# sending SIGTERM, preventing recycled PIDs from killing unrelated apps.
def _is_whisper_process(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False

    if sys.platform.startswith("linux"):
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().lower()
        except OSError:
            return False
        return any(marker in cmdline for marker in _WHISPER_MARKERS)

    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True, text=True, timeout=2.0,
            )
            cmdline = proc.stdout.lower().encode("utf-8", errors="ignore")
            return proc.returncode == 0 and any(marker in cmdline for marker in _WHISPER_MARKERS)
        except Exception:
            return False

    if sys.platform == "win32":
        # Prefer wmic when present, falling back to PowerShell CIM on Windows 11
        # 24H2+ where wmic has been removed.
        try:
            proc = subprocess.run(
                ["wmic", "process", "where", f"ProcessId={pid}", "get", "CommandLine"],
                capture_output=True, text=True, timeout=3.0,
            )
            cmdline = proc.stdout.lower().encode("utf-8", errors="ignore")
            return proc.returncode == 0 and any(marker in cmdline for marker in _WHISPER_MARKERS)
        except FileNotFoundError:
            try:
                proc = subprocess.run(
                    [
                        "powershell", "-NoProfile", "-Command",
                        f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine",
                    ],
                    capture_output=True, text=True, timeout=4.0,
                )
                cmdline = proc.stdout.lower().encode("utf-8", errors="ignore")
                return proc.returncode == 0 and any(marker in cmdline for marker in _WHISPER_MARKERS)
            except Exception:
                return False
        except Exception:
            return False

    return False


def _terminate(pid: int) -> bool:
    if not _is_whisper_process(pid):
        logger.warning(f"Refusing to terminate PID {pid}: not verified as a Whisper Local process")
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except (ProcessLookupError, PermissionError, OSError) as e:
        logger.warning(f"Could not terminate PID {pid}: {e}")
        return False


def _wait_for_lock(app_name: str):
    deadline = time.monotonic() + _LOCK_RETRY_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(_LOCK_RETRY_INTERVAL)
        handle = instance_lock.acquire_lock(app_name)
        if handle is not None:
            return handle
    return None


def guard_against_multiple_instances(app_name: str = "WhisperKeyLocal"):
    try:
        handle = instance_lock.acquire_lock(app_name)

        if handle is None:
            existing_pid = _read_existing_pid(app_name)
            if existing_pid:
                print(f"\nWhisper Local already running (PID {existing_pid}); replacing it...")
                _terminate(existing_pid)
            else:
                print("\nWhisper Local lock held by unknown process; waiting...")

            handle = _wait_for_lock(app_name)
            if handle is None:
                _fail_takeover()

            print("Lock acquired. Continuing startup.\n")

        logger.info("Primary instance acquired mutex")
        _write_pid(app_name)
        return handle

    except Exception as e:
        logger.error(f"Error with single instance check: {e}")
        raise


# Unlink the PID file only when it still points to this process, so a second
# instance that took over or exited early never erases the live instance's PID.
def cleanup_pid_file(app_name: str = "WhisperKeyLocal"):
    try:
        path = _pid_file(app_name)
        if not path.is_file():
            return
        try:
            owner_pid = int(path.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            return
        if owner_pid == os.getpid():
            path.unlink(missing_ok=True)
    except OSError:
        pass


# GetConsoleWindow() == 0 means no attached console window (windowless launch).
# Split out so tests can stub it: a real MessageBoxW is a blocking modal, so it
# must never fire in a headless/test/CI process (nobody is there to click OK).
def _console_attached() -> bool:
    try:
        import ctypes
        return ctypes.windll.kernel32.GetConsoleWindow() != 0
    except Exception:
        return True  # non-Windows / no ctypes -> assume a console, show no dialog


# Surface a message even when there's no visible console: the standalone .exe and
# autostart (pythonw) launch windowless, so a bare print() vanishes and the app
# appears to "silently close". Best-effort: any failure here must not mask the exit.
def _notify_no_console(title: str, message: str):
    print(f"\n{message}\n")
    if _console_attached():
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)  # MB_ICONERROR
    except Exception:
        pass


def _fail_takeover():
    _notify_no_console(
        "Whisper Local",
        "Whisper Local is already running but isn't responding, so this copy "
        "can't start.\n\nEnd the existing whisper-local / python process in Task "
        "Manager, then launch again.",
    )
    sys.exit(1)
