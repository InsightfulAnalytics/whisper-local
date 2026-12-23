# console.py (Linux)
# Console hooks for the Linux build. The main service has no console to hide or
# show, so those are no-ops; run_in_terminal opens CLI actions (doctor, stats,
# self-test) in a floating terminal window so their output is actually visible.

import shlex
import shutil
import subprocess


def setup():
    pass


def owns_console():
    return False


def hide():
    pass


def show():
    pass


def is_minimized():
    return False


def start_minimize_monitor(on_minimize):
    pass


# Runs a command inside a detached terminal window with a pause at the end so
# output stays readable. Uses a dedicated app-id so window managers can float
# and centre it without colliding with the user's normal terminal rules.
def run_in_terminal(command, title="Whisper Local") -> bool:
    terminal = shutil.which('xdg-terminal-exec')
    if not terminal:
        return False
    shell_cmd = (
        f"{shlex.join(command)}; "
        "printf '\\nPress any key to close...'; "
        "read -r -n 1 -s"
    )
    subprocess.Popen(
        [terminal, '--app-id=whisper-local-term', f'--title={title}', '-e', 'bash', '-c', shell_cmd],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True
