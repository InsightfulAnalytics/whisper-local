# window_glow.py (Linux)
# Backend for the WindowGlow indicator. A helper process draws the glow
# (glow_helper.py): it needs GTK 4 with layer-shell, and the tray icon has
# already loaded GTK 3 into this process, which can't hold both. This module
# starts the helper with libgtk4-layer-shell preloaded (it has to load before
# libwayland-client) and sends it one short command per frame on its stdin.

import ctypes.util
import logging
import os
import subprocess
import threading
import time

from ...utils import python_module_command
from . import glow_shape, hyprland

logger = logging.getLogger(__name__)

_HELPER_MODULE = 'whisper_key.platform.linux.glow_helper'
_MAX_STARTS = 3          # a helper that keeps dying is given up on for the session
_RESTART_DELAY_S = 5.0   # and is not restarted more often than this

_lock = threading.Lock()
_process = None
_starts = 0
_last_start = 0.0
_stopped = False         # blocks stray frames from respawning after stop()
_layer_shell = None      # library name, looked up once


def _layer_shell_library() -> str:
    global _layer_shell
    if _layer_shell is None:
        _layer_shell = ctypes.util.find_library('gtk4-layer-shell') or ''
    return _layer_shell


def is_supported() -> bool:
    return hyprland.is_available() and bool(_layer_shell_library())


def _helper_command():
    return python_module_command(_HELPER_MODULE)


# ---------------------------------------------------------------------------
# Helper process (callers hold _lock)
# ---------------------------------------------------------------------------

def _running() -> bool:
    return _process is not None and _process.poll() is None


def _spawn() -> bool:
    global _process, _starts, _last_start
    env = dict(os.environ)
    env['LD_PRELOAD'] = ' '.join(filter(None, (_layer_shell_library(), env.get('LD_PRELOAD'))))
    _starts += 1
    _last_start = time.monotonic()
    try:
        _process = subprocess.Popen(_helper_command(), stdin=subprocess.PIPE, env=env)
        # Never block a frame on a busy helper: a full pipe drops the frame instead.
        os.set_blocking(_process.stdin.fileno(), False)
        return True
    except OSError as e:
        logger.warning(f"Failed to start window glow helper: {e}")
        _process = None
        return False


# Starts the helper if it isn't running, unless stopped or out of retries.
def _ensure_running() -> bool:
    if _stopped:
        return False
    if _running():
        return True
    # Enforce the session retry cap even if stop() cleared _process.
    if _starts >= _MAX_STARTS:
        return False
    if _last_start > 0.0 and time.monotonic() - _last_start < _RESTART_DELAY_S:
        return False
    if _process is not None:  # it was running and has died
        logger.warning(f"Window glow helper exited ({_process.returncode}); restarting it")
    return _spawn()


# Writes one command to the running helper; callers hold _lock.
def _write_locked(state: str, level: float = 0.0):
    if not _running():
        return
    try:
        # Under PIPE_BUF bytes, so the write is all or nothing.
        os.write(_process.stdin.fileno(), glow_shape.format_command(state, level).encode('ascii'))
    except BlockingIOError:
        pass  # the helper is behind; the next frame catches up
    except OSError as e:
        logger.debug(f"Window glow helper unreachable: {e}")


def _send(state: str, level: float = 0.0):
    with _lock:
        if not _ensure_running():
            return
        _write_locked(state, level)


# ---------------------------------------------------------------------------
# Backend API
# ---------------------------------------------------------------------------

def start():
    global _stopped
    with _lock:
        _stopped = False
        _ensure_running()


# state: "recording", "processing", "success" or "failure"; level: 0 to 1.
def show(state: str, level: float = 0.0):
    _send(state, level)


# Sends hide under the same lock as _running() so clear() never respawns a dead helper.
def clear():
    with _lock:
        _write_locked('hide')


# Closing stdin tells the helper to exit; always reap after kill().
def stop():
    global _process, _stopped
    with _lock:
        _stopped = True
        process, _process = _process, None
    if process is None:
        return
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            logger.warning("Window glow helper did not exit after SIGKILL")
