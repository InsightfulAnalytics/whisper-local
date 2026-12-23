# first_run.py
# Shows a one-time welcome window on the very first launch, spawned in its own
# Python subprocess so it never creates a second tk.Tk() interpreter alongside
# LevelOverlay. A flag file in the user app-data directory marks completion.

import logging
import subprocess
import sys
import threading
from pathlib import Path

from .safe_io import atomic_write_text
from .utils import get_user_app_data_path, python_module_command

logger = logging.getLogger(__name__)

# Sentinel file written after the user dismisses the welcome window.
_FLAG_FILE = 'first_run_complete.txt'

_proc_lock = threading.Lock()
_welcome_process = None


# Returns True only when the user has never completed first-run before.
# Cheap call (just a filesystem stat) safe to invoke on every launch.
def is_first_run() -> bool:
    return not (Path(get_user_app_data_path()) / _FLAG_FILE).exists()


# Called from the welcome window's Close handler. Writes the sentinel atomically
# so we don't re-show on next launch.
def mark_first_run_complete():
    try:
        path = Path(get_user_app_data_path()) / _FLAG_FILE
        atomic_write_text(path, "ok")
    except Exception as e:
        logger.debug(f"Could not write first-run flag: {e}")


# Spawns the welcome window in a separate Python subprocess so it never runs a
# second Tk interpreter in the main app process. `hotkey_label` is the user's
# current configured recording hotkey, displayed in the tip text.
def show_welcome_window(on_close=None, hotkey_label: str = "Ctrl+Win"):
    global _welcome_process
    with _proc_lock:
        if _welcome_process is not None and _welcome_process.poll() is None:
            return
        try:
            proc = subprocess.Popen(
                python_module_command('whisper_key.first_run', '--hotkey', hotkey_label),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            _welcome_process = proc
        except Exception as e:
            logger.warning(f"Could not launch welcome window subprocess: {e}")
            if on_close:
                on_close()
            return

    if on_close:
        def _wait():
            try:
                proc.wait()
            finally:
                on_close()
        threading.Thread(target=_wait, daemon=True, name='welcome-waiter').start()


def _tray_tip_body() -> str:
    if sys.platform == 'win32':
        return (
            "On Windows the tray hides icons by default. Click the ^ arrow on the "
            "taskbar and drag the Whisper Local icon out for one-click access."
        )
    if sys.platform == 'darwin':
        return (
            "Look for the Whisper Local icon in the macOS menu bar for status, "
            "profiles, history, and settings."
        )
    return (
        "Check your desktop system tray or status bar for the Whisper Local icon "
        "to access status, profiles, history, and settings."
    )


def _run_welcome(on_close, hotkey_label):
    try:
        import tkinter as tk
    except ImportError:
        logger.warning("Tkinter unavailable - skipping welcome window")
        if on_close:
            on_close()
        return

    BG = '#0d1117'
    BG2 = '#161b22'
    FG = '#c9d1d9'
    FG_DIM = '#8b949e'
    ACCENT = '#1f6feb'

    root = tk.Tk(className='WhisperLocalFirstRun')
    root.title("Welcome to Whisper Local")
    root.geometry("560x460")
    root.configure(bg=BG)
    root.resizable(False, False)
    try:
        root.attributes('-topmost', True)
    except Exception:
        pass

    container = tk.Frame(root, bg=BG)
    container.pack(fill='both', expand=True, padx=24, pady=20)

    tk.Label(container, text="👋  Welcome to Whisper Local",
             bg=BG, fg=FG, font=('Segoe UI', 16, 'bold')).pack(anchor='w')
    tk.Label(container, text="Free, fully offline AI dictation. Three quick things:",
             bg=BG, fg=FG_DIM, font=('Segoe UI', 10)).pack(anchor='w', pady=(2, 14))

    items = [
        ("1.", f"Hold {hotkey_label} anywhere, speak, release.",
         "Your words appear at the cursor in any app: chat, code, browser, terminal."),
        ("2.", "The tray icon shows status & settings.", _tray_tip_body()),
        ("3.", "Run --doctor or --selftest if anything's off.",
         "Both ship with the app and surface common issues (mic permissions, missing model, etc.)."),
    ]

    for num, title, body in items:
        row = tk.Frame(container, bg=BG2, bd=0)
        row.pack(fill='x', pady=4)
        inner = tk.Frame(row, bg=BG2)
        inner.pack(fill='x', padx=14, pady=10)
        tk.Label(inner, text=num, bg=BG2, fg=ACCENT,
                 font=('Segoe UI', 12, 'bold')).pack(side='left', anchor='n')
        body_frame = tk.Frame(inner, bg=BG2)
        body_frame.pack(side='left', fill='x', expand=True, padx=(10, 0))
        tk.Label(body_frame, text=title, bg=BG2, fg=FG,
                 font=('Segoe UI', 10, 'bold'),
                 anchor='w', justify='left', wraplength=440).pack(fill='x')
        tk.Label(body_frame, text=body, bg=BG2, fg=FG_DIM,
                 font=('Segoe UI', 9),
                 anchor='w', justify='left', wraplength=440).pack(fill='x', pady=(2, 0))

    tk.Label(container,
             text="No audio or transcripts ever leave your machine. Promise.",
             bg=BG, fg=FG_DIM, font=('Segoe UI', 9, 'italic')).pack(anchor='w', pady=(14, 0))

    # Opt-in autostart: offered here, off unless the user ticks it. Only shown on
    # platforms where we can actually wire it up (Windows / macOS).
    from . import autostart
    autostart_var = tk.BooleanVar(value=False)
    if autostart.is_supported():
        cb = tk.Checkbutton(
            container, variable=autostart_var,
            text="  Start Whisper Local automatically when I log in",
            bg=BG, fg=FG, selectcolor=BG2, activebackground=BG, activeforeground=FG,
            font=('Segoe UI', 9), anchor='w', bd=0, highlightthickness=0,
        )
        cb.pack(anchor='w', pady=(10, 0))

    btn_frame = tk.Frame(container, bg=BG)
    btn_frame.pack(fill='x', pady=(14, 0))

    def _done():
        mark_first_run_complete()
        if autostart_var.get():
            try:
                autostart.enable()
            except Exception as e:
                logger.debug(f"Autostart enable from welcome failed: {e}")
        try:
            root.destroy()
        except Exception:
            pass
        if on_close:
            on_close()

    tk.Button(btn_frame, text="Got it - let's dictate",
              command=_done, bg=ACCENT, fg='white', relief='flat',
              padx=22, pady=6, font=('Segoe UI', 10, 'bold')).pack(side='right')

    root.protocol("WM_DELETE_WINDOW", _done)
    root.mainloop()


def _main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--hotkey', default='Ctrl+Win')
    args = parser.parse_args()
    _run_welcome(on_close=None, hotkey_label=args.hotkey)


if __name__ == '__main__':
    _main()
