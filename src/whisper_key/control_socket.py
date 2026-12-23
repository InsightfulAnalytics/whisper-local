# control_socket.py
# Lets other processes drive dictation over a Unix socket: on Linux, Hyprland's
# key bindings and Omarchy's dictation adapter send start/stop/toggle/cancel
# here, since Wayland gives no app a global keyboard hook. Also the
# `whisper-local-ctl` command, a lean client that never loads the app itself.

import json
import logging
import os
import queue
import signal
import socket
import sys
import threading
from pathlib import Path

from .safe_io import atomic_write_text, file_lock

logger = logging.getLogger(__name__)

# Commands that change state run one at a time, in arrival order, on a worker
# thread: a "stop" transcribes before it returns, and a push-to-talk release
# must never overtake the press that started the recording.
ACTIONS = ('start', 'stop', 'toggle', 'cancel')
QUERIES = ('status',)

_SOCKET_NAME = 'whisper-local.sock'
_TEST_SOCKET_NAME = 'whisper-local-test.sock'
_MAX_COMMAND_BYTES = 256
_MAX_REPLY_BYTES = 64 * 1024


def socket_path(test_instance: bool = False) -> Path:
    name = _TEST_SOCKET_NAME if test_instance else _SOCKET_NAME
    runtime_dir = os.environ.get('XDG_RUNTIME_DIR')
    if runtime_dir:
        return Path(runtime_dir) / name
    from .utils import get_user_app_data_path
    # Dedicated 0700 subdirectory eliminates the bind/chmod race window when
    # XDG_RUNTIME_DIR is unset.
    return Path(get_user_app_data_path()) / 'run' / name


def is_supported() -> bool:
    return hasattr(socket, 'AF_UNIX') and sys.platform != 'win32'


# ---------------------------------------------------------------------------
# Server (runs inside the app)
# ---------------------------------------------------------------------------

class ControlServer:
    def __init__(self, state_manager, test_instance: bool = False):
        self.state_manager = state_manager
        self.path = socket_path(test_instance)
        self._listener = None
        self._actions = queue.Queue()
        self._running = False
        self._accept_thread = None
        self._action_thread = None

    def start(self):
        # Protect fallback directories before binding so no other user can
        # connect during the window between bind() and chmod().
        if not os.environ.get('XDG_RUNTIME_DIR'):
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self.path.parent, 0o700)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # The single-instance lock is already held, so a socket file left here
        # belongs to a dead process and is safe to replace.
        self.path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.path))
        os.chmod(self.path, 0o600)
        listener.listen(8)
        self._listener = listener
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name='control-accept')
        self._action_thread = threading.Thread(target=self._action_loop, daemon=True, name='control-actions')
        self._accept_thread.start()
        self._action_thread.start()
        logger.info(f"Control socket listening at {self.path}")

    def stop(self):
        self._running = False
        self._actions.put(None)
        if self._listener:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        for thread in (self._accept_thread, self._action_thread):
            if thread and thread is not threading.current_thread():
                thread.join(timeout=2.0)
        self._accept_thread = None
        self._action_thread = None
        self.path.unlink(missing_ok=True)

    # Dispatch each connection to its own short-lived thread so a slow or
    # silent client never stalls subsequent commands on the accept loop.
    def _accept_loop(self):
        while self._running:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return  # listener closed by stop()
            threading.Thread(
                target=self._handle_connection,
                args=(connection,),
                daemon=True,
                name='control-client',
            ).start()

    def _handle_connection(self, connection):
        with connection:
            try:
                self._serve(connection)
            except Exception as e:
                logger.warning(f"Control socket request failed: {e}")

    # One command per connection: read a line, answer with one JSON line.
    def _serve(self, connection):
        connection.settimeout(1.0)
        command = _read_line(connection, max_bytes=_MAX_COMMAND_BYTES).strip().lower()
        if command in ACTIONS:
            self._actions.put(command)
            reply = {'ok': True, 'queued': command}
        elif command in QUERIES:
            reply = {'ok': True, 'state': self.state_manager.get_current_state()}
        else:
            reply = {'ok': False, 'error': f"unknown command {command!r}",
                     'commands': list(ACTIONS + QUERIES)}
        connection.sendall((json.dumps(reply) + '\n').encode('utf-8'))

    def _action_loop(self):
        while True:
            command = self._actions.get()
            if command is None:
                return
            try:
                self._run(command)
            except Exception as e:
                logger.error(f"Control command {command!r} failed: {e}", exc_info=True)

    def _run(self, command: str):
        state_manager = self.state_manager
        recording = state_manager.audio_recorder.get_recording_status()
        logger.info(f"Control command: {command} (recording={recording})")
        if command == 'start':
            if not recording:
                state_manager.start_recording()
        elif command == 'stop':
            state_manager.stop_recording()
        elif command == 'toggle':
            if recording:
                state_manager.stop_recording()
            else:
                state_manager.start_recording()
        elif command == 'cancel':
            state_manager.cancel_recording_hotkey_pressed()


# Reads until a newline or EOF up to max_bytes so replies longer than 256 bytes
# are never truncated.
def _read_line(connection, max_bytes: int = _MAX_REPLY_BYTES) -> str:
    data = bytearray()
    while b'\n' not in data and len(data) < max_bytes:
        remaining = max_bytes - len(data)
        chunk = connection.recv(min(4096, remaining))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data).split(b'\n', 1)[0].decode('utf-8', errors='replace')


# ---------------------------------------------------------------------------
# Client (`whisper-local-ctl`)
# ---------------------------------------------------------------------------

class NotRunning(ConnectionError):
    pass


def send_command(command: str, test_instance: bool = False, timeout: float = 2.0) -> dict:
    path = socket_path(test_instance)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:
            connection.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError) as e:
            raise NotRunning(f"Whisper Local is not running (no listener at {path})") from e
        connection.sendall((command.strip() + '\n').encode('utf-8'))
        raw_reply = _read_line(connection, max_bytes=_MAX_REPLY_BYTES)
        return json.loads(raw_reply or '{}')


# ---------------------------------------------------------------------------
# Bridge (`whisper-local-ctl --bridge`)
# ---------------------------------------------------------------------------
# Hyprland's shortcuts.lua keeps one bridge open through io.popen, so a key
# press costs a pipe write instead of starting a process. A Hyprland reload
# closes its end of the pipe and starts a new bridge, but every process
# Hyprland launched in between inherited a copy of that end, so the old bridge
# may never read end-of-file. Each new bridge retires the one it replaces.

# One PID file per Hyprland instance, so a nested Hyprland's bridge does not
# retire the main session's.
def _bridge_pid_path(test_instance: bool, hyprland_instance: str) -> Path:
    safe_instance = ''.join(c for c in hyprland_instance if c.isalnum() or c == '_')
    socket_file = socket_path(test_instance)
    return socket_file.with_name(f'{socket_file.stem}-bridge-{safe_instance or "default"}.pid')


# True only if `pid` still runs a bridge: a PID file can outlive its process,
# and the PID may since belong to something else.
def _is_bridge_process(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        arguments = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
    except OSError:
        return False
    return b'--bridge' in arguments and any(a.endswith(b'whisper-local-ctl') for a in arguments)


# Ends the bridge named in the PID file and records this one atomically under
# a file lock so concurrent bridge starts cannot race and orphan one another.
def _retire_previous_bridge(pid_path: Path) -> None:
    with file_lock(pid_path):
        try:
            previous_pid = int(pid_path.read_text(encoding='utf-8').strip())
        except (OSError, ValueError):
            previous_pid = None
        if previous_pid and previous_pid > 0 and previous_pid != os.getpid() and _is_bridge_process(previous_pid):
            try:
                os.kill(previous_pid, signal.SIGTERM)
            except OSError:
                pass
        atomic_write_text(pid_path, str(os.getpid()))


# Forwards each line of stdin as one command, for as long as stdin stays open.
# Errors are swallowed: a bridge that exited would break every binding until
# Hyprland reloads.
def _run_bridge(test_instance: bool) -> int:
    # io.popen hands the bridge Hyprland's signal mask, which blocks SIGTERM:
    # unblock it, or the next bridge could never retire this one.
    if hasattr(signal, 'pthread_sigmask'):  # absent on Windows, which has no bridge
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
    try:
        hyprland_instance = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE', '')
        _retire_previous_bridge(_bridge_pid_path(test_instance, hyprland_instance))
    except OSError as e:
        logger.debug(f"Could not retire the previous bridge: {e}")
    for line in sys.stdin:
        command = line.strip()
        if not command:
            continue
        try:
            send_command(command, test_instance)
        except Exception:
            pass
    return 0


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog='whisper-local-ctl',
        description='Control a running Whisper Local (start, stop, toggle, cancel, status).')
    parser.add_argument('command', nargs='?', choices=ACTIONS + QUERIES)
    parser.add_argument('--bridge', action='store_true',
                        help='Forward one command per stdin line until stdin closes')
    parser.add_argument('--test', action='store_true', help='Talk to the --test instance')
    args = parser.parse_args(argv)

    if args.bridge:
        return _run_bridge(args.test)
    if not args.command:
        parser.error('a command is required unless --bridge is given')

    try:
        reply = send_command(args.command, args.test)
    except NotRunning as e:
        print(e, file=sys.stderr)
        return 3
    print(json.dumps(reply))
    return 0 if reply.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
