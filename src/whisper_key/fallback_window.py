# fallback_window.py
# Shows a copyable fallback window when dictation cannot be pasted into the
# active app. Spawns itself in a dedicated Python subprocess so it never creates
# a second tk.Tk() interpreter alongside LevelOverlay in the main process.

import json
import logging
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Optional

from .utils import python_module_command

logger = logging.getLogger(__name__)

WIDTH = 520
MIN_HEIGHT = 180
MAX_HEIGHT = 480
BG = '#0d1117'
PANEL = '#161b22'
BORDER = '#30363d'
TEXT = '#c9d1d9'
DIM = '#7d8590'
ACCENT = '#3fb950'
ACCENT_HOVER = '#46c155'
DEFAULT_REASON = "No text field was focused - your dictation is safe here."


class FallbackWindow:
    def __init__(self):
        self._available = self._check_tk()
        # Guard against stacking: only one fallback window subprocess runs at a
        # time. The transcript is copied to the clipboard before spawning, so
        # skipping a duplicate never loses text.
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen] = None

    def _check_tk(self) -> bool:
        try:
            import tkinter  # noqa: F401
            return True
        except ImportError:
            return False

    # Copies the transcript to the clipboard, then spawns an isolated Tk
    # subprocess to display it if one is not already open.
    def show(self, transcript: str, reason: Optional[str] = None):
        if not self._available or not transcript:
            return

        # Copy immediately so the transcript is always recoverable via paste
        # even if a fallback window is already open or the subprocess fails.
        try:
            import pyperclip
            pyperclip.copy(transcript)
        except Exception:
            pass

        with self._lock:
            if self._process is not None and self._process.poll() is None:
                logger.info("Fallback window already open; skipping duplicate "
                            "(transcript is already on the clipboard).")
                return

            payload_path = None
            try:
                fd, payload_path = tempfile.mkstemp(prefix='whisper-fallback-', suffix='.json')
                try:
                    os.chmod(payload_path, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(
                        {'transcript': transcript, 'reason': reason or DEFAULT_REASON},
                        f,
                    )

                self._process = subprocess.Popen(
                    python_module_command('whisper_key.fallback_window', '--payload', payload_path),
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            except Exception as e:
                logger.warning(f"Could not launch fallback window subprocess: {e}")
                self._process = None
                if payload_path:
                    try:
                        os.unlink(payload_path)
                    except OSError:
                        pass

    def _run_window(self, transcript: str, reason: str):
        show_fallback_window(transcript, reason)


# Renders the fallback Tk window on the calling thread. Call only from a
# dedicated process with no other Tk interpreter (FallbackWindow.show does that).
def show_fallback_window(transcript: str, reason: Optional[str] = None):
    reason = reason or DEFAULT_REASON
    try:
        import tkinter as tk
        import pyperclip

        root = tk.Tk(className='WhisperLocalFallback')
        root.title("Whisper Local - Dictation captured")
        root.configure(bg=BG)
        try:
            root.attributes('-topmost', True)
        except Exception:
            pass

        line_count = max(3, min(transcript.count('\n') + 1 + len(transcript) // 60, 18))
        height = min(MAX_HEIGHT, max(MIN_HEIGHT, 110 + line_count * 18))

        try:
            root.update_idletasks()
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            x = (sw - WIDTH) // 2
            y = (sh - height) // 2
            root.geometry(f"{WIDTH}x{height}+{x}+{y}")
        except Exception:
            root.geometry(f"{WIDTH}x{height}")

        outer = tk.Frame(root, bg=BG, bd=0, highlightthickness=0)
        outer.pack(fill='both', expand=True, padx=14, pady=12)

        tk.Label(outer, text="📋  Dictation captured",
                 bg=BG, fg=ACCENT,
                 font=('Segoe UI Semibold', 11),
                 anchor='w').pack(fill='x')

        tk.Label(outer, text=reason,
                 bg=BG, fg=DIM,
                 font=('Segoe UI', 9),
                 anchor='w', wraplength=WIDTH - 30, justify='left').pack(fill='x', pady=(2, 8))

        text_frame = tk.Frame(outer, bg=BORDER, bd=0, highlightthickness=0)
        text_frame.pack(fill='both', expand=True, pady=(0, 10))

        text_widget = tk.Text(
            text_frame, wrap='word', bg=PANEL, fg=TEXT,
            insertbackground=TEXT, bd=0, highlightthickness=0,
            padx=10, pady=8,
            font=('Segoe UI', 10),
            relief='flat',
        )
        text_widget.pack(fill='both', expand=True, padx=1, pady=1)
        text_widget.insert('1.0', transcript)
        text_widget.tag_add('sel', '1.0', 'end-1c')

        button_row = tk.Frame(outer, bg=BG)
        button_row.pack(fill='x')

        status_var = tk.StringVar(value="Already on your clipboard - paste anywhere with Ctrl+V.")
        status = tk.Label(button_row, textvariable=status_var,
                          bg=BG, fg=DIM, font=('Segoe UI', 9))
        status.pack(side='left')

        def _copy_full(_=None):
            try:
                pyperclip.copy(transcript)
                status_var.set("Copied! Paste anywhere with Ctrl+V.")
                btn_copy.configure(text="✓ Copied")
                root.after(1200, lambda: btn_copy.configure(text="Copy"))
            except Exception as e:
                status_var.set(f"Copy failed: {e}")

        # Let Tk copy a partial selection normally; copy the full transcript
        # only when nothing is selected.
        def _on_ctrl_c(_=None):
            try:
                if text_widget.tag_ranges('sel'):
                    return None
            except Exception:
                pass
            _copy_full()
            return 'break'

        def _dismiss(_=None):
            try:
                root.destroy()
            except Exception:
                pass

        btn_close = tk.Button(
            button_row, text="Close", command=_dismiss,
            bg=PANEL, fg=TEXT, activebackground=BORDER, activeforeground=TEXT,
            bd=0, relief='flat', padx=14, pady=6,
            font=('Segoe UI', 9),
            cursor='hand2',
        )
        btn_close.pack(side='right', padx=(8, 0))

        btn_copy = tk.Button(
            button_row, text="Copy", command=_copy_full,
            bg=ACCENT, fg='#0d1117', activebackground=ACCENT_HOVER, activeforeground='#0d1117',
            bd=0, relief='flat', padx=14, pady=6,
            font=('Segoe UI Semibold', 9),
            cursor='hand2',
        )
        btn_copy.pack(side='right')

        root.bind('<Escape>', _dismiss)
        root.bind('<Control-c>', _on_ctrl_c)
        text_widget.bind('<Control-c>', _on_ctrl_c)
        text_widget.focus_set()

        root.mainloop()
    except Exception as e:
        logger.warning(f"Fallback window failed: {e}")


def _main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--payload', required=True)
    args = parser.parse_args()

    payload_path = Path(args.payload)
    try:
        data = json.loads(payload_path.read_text(encoding='utf-8'))
    finally:
        try:
            payload_path.unlink(missing_ok=True)
        except OSError:
            pass

    transcript = str(data.get('transcript') or '')
    reason = data.get('reason') or DEFAULT_REASON
    if transcript:
        show_fallback_window(transcript, reason)


if __name__ == '__main__':
    _main()
