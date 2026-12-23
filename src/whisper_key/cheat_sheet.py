# cheat_sheet.py
# Pops up a window showing the user's currently configured hotkeys. Users forget
# their bindings mid-week, especially after editing user_settings.yaml. Reading
# the live config (not the defaults) means what the user sees is always what
# the app actually responds to. Also lists transform hotkeys when transforms_manager
# is supplied.

import logging
import threading

logger = logging.getLogger(__name__)

# Singleton guard - re-invoking the tray menu item or the CLI flag should just
# raise the existing window instead of stacking duplicates.
_thread_lock = threading.Lock()
_current_root = None
_opening = False


# Public entry point. Pass config_manager and transforms_manager from the running
# app when calling from the tray; the CLI path (--cheat-sheet) constructs a fresh
# ConfigManager since no app instance is running, and passes block=True to run
# the window on its own thread until closed (a daemon thread would die with it).
def show_cheat_sheet(config_manager=None, transforms_manager=None, block=False):
    global _current_root, _opening
    with _thread_lock:
        if _opening:
            return
        if _current_root is not None:
            try:
                if _current_root.winfo_exists():
                    _current_root.lift()
                    _current_root.focus_force()
                    return
            except Exception:
                pass
            _current_root = None
        _opening = True

    if block:
        _run(config_manager, transforms_manager)
        return
    threading.Thread(
        target=_run,
        args=(config_manager, transforms_manager),
        daemon=True,
        name='cheat-sheet',
    ).start()


def _run(config_manager, transforms_manager):
    global _current_root, _opening
    root = None
    try:
        import tkinter as tk
    except ImportError:
        with _thread_lock:
            _opening = False
        logger.warning("Tkinter not available; cheat sheet disabled")
        return

    try:
        _run_with_tk(tk, config_manager, transforms_manager)
    except Exception as e:
        logger.warning(f"Cheat sheet window failed: {e}")
    finally:
        with _thread_lock:
            if _current_root is not None:
                try:
                    if not _current_root.winfo_exists():
                        _current_root = None
                except Exception:
                    _current_root = None
            _opening = False


def _run_with_tk(tk, config_manager, transforms_manager):
    global _current_root, _opening

    BG = '#0d1117'
    BG2 = '#161b22'
    FG = '#c9d1d9'
    FG_DIM = '#8b949e'
    KEY_BG = '#21262d'
    ACCENT = '#1f6feb'

    # The CLI path (`--cheat-sheet`, which the tray also uses) has no running
    # app to borrow from, so it reads the settings and transforms itself.
    if config_manager is None:
        try:
            from .config_manager import ConfigManager
            config_manager = ConfigManager(quiet=True)
        except Exception as e:
            logger.error(f"Could not load config: {e}")
            return
        if transforms_manager is None:
            try:
                from .transforms import TransformsManager
                transforms_manager = TransformsManager()
            except Exception as e:
                logger.warning(f"Could not load transforms: {e}")

    cfg = config_manager.config or {}
    hk = cfg.get('hotkey', {}) or {}

    items = [
        ("Record / dictate", hk.get('recording_hotkey'),
         "Hold to start recording (release to stop in push-to-talk mode)"),
        ("Stop & paste", hk.get('stop_key'),
         "Stop recording and deliver text to the cursor"),
        ("Stop & auto-send (Enter)", hk.get('auto_send_key'),
         "Stop, paste, and press Enter — perfect for chat apps"),
        ("Cancel recording", hk.get('cancel_combination'),
         "Discard the current recording without transcribing"),
        ("Voice command mode", hk.get('command_hotkey'),
         "Say a trigger phrase from commands.yaml to run shortcuts/macros"),
        ("AI rephrase (PTT)", hk.get('rephrase_hotkey'),
         "Select text, hold, speak your instruction, release — the AI backend rewrites it"),
        ("Pause all hotkeys", hk.get('pause_hotkey'),
         "Disable every Whisper Local hotkey until pressed again"),
    ]

    transforms = []
    if transforms_manager:
        try:
            transforms = [
                (t.get('name'), t.get('hotkey'), t.get('prompt', '')[:60])
                for t in transforms_manager.list_transforms()
                if t.get('hotkey')
            ]
        except Exception:
            pass

    subtitle = "Change these in Settings → Hotkeys (changes take effect on next launch)."

    # On Linux the app binds no keys itself: Hyprland does, so show its
    # dictation bindings. Transform hotkeys are app-bound and so not active.
    from .platform import IS_LINUX
    if IS_LINUX:
        items = _hyprland_items()
        transforms = []
        subtitle = ("Bound in Hyprland: Omarchy's dictation keys and "
                    "~/.config/whisper-local/shortcuts.lua.")

    root = tk.Tk(className='WhisperLocalCheatSheet')
    with _thread_lock:
        _current_root = root
        _opening = False

    root.title("Whisper Local — Hotkey Cheat Sheet")
    root.geometry("620x560")
    root.configure(bg=BG)
    root.resizable(False, True)
    try:
        root.attributes('-topmost', True)
    except Exception:
        pass

    header = tk.Frame(root, bg=BG)
    header.pack(fill='x', padx=20, pady=(18, 4))
    tk.Label(header, text="🎯 Your current hotkeys",
             bg=BG, fg=FG, font=('Segoe UI', 14, 'bold')).pack(anchor='w')
    tk.Label(header, text=subtitle,
             bg=BG, fg=FG_DIM, font=('Segoe UI', 9)).pack(anchor='w', pady=(0, 4))

    body = tk.Frame(root, bg=BG)
    body.pack(fill='both', expand=True, padx=20, pady=(6, 10))

    def _row(parent, label, key, desc):
        row = tk.Frame(parent, bg=BG2)
        row.pack(fill='x', pady=3)
        inner = tk.Frame(row, bg=BG2)
        inner.pack(fill='x', padx=12, pady=8)
        tk.Label(inner, text=label, bg=BG2, fg=FG,
                 font=('Segoe UI', 10, 'bold'),
                 anchor='w', width=24).pack(side='left')
        key_text = (key or '—').upper() if key else '—'
        tk.Label(inner, text=key_text, bg=KEY_BG, fg=ACCENT,
                 font=('Consolas', 9, 'bold'),
                 padx=8, pady=2).pack(side='left', padx=(0, 10))
        # Wraps short of the row's edge: the label column and the widest key
        # leave about 210px, and a longer line was cut off rather than wrapped.
        tk.Label(inner, text=desc, bg=BG2, fg=FG_DIM,
                 font=('Segoe UI', 9), anchor='w', justify='left',
                 wraplength=210).pack(side='left', fill='x', expand=True)

    for label, key, desc in items:
        _row(body, label, key, desc)

    if transforms:
        tk.Label(body, text="\n🪄 Transform hotkeys",
                 bg=BG, fg=FG, font=('Segoe UI', 11, 'bold')).pack(anchor='w', pady=(8, 4))
        for name, key, prompt in transforms:
            _row(body, name.title(), key, prompt + ('…' if len(prompt) >= 60 else ''))

    footer = tk.Frame(root, bg=BG)
    footer.pack(fill='x', padx=20, pady=(0, 14))
    tk.Label(footer, text="Tip: press Ctrl+W or Esc to close this window.",
             bg=BG, fg=FG_DIM, font=('Segoe UI', 8)).pack(side='left')
    tk.Button(footer, text="Close", command=root.destroy,
              bg=KEY_BG, fg=FG, relief='flat',
              padx=14, pady=3, font=('Segoe UI', 9)).pack(side='right')

    root.bind('<Escape>', lambda e: root.destroy())
    root.bind('<Control-w>', lambda e: root.destroy())

    def _clear_ref():
        global _current_root
        with _thread_lock:
            if _current_root is root:
                _current_root = None
    root.protocol("WM_DELETE_WINDOW", lambda: (_clear_ref(), root.destroy()))

    try:
        root.mainloop()
    finally:
        _clear_ref()


# =============================================================================
# Hyprland dictation keys (Linux)
# =============================================================================

# Hyprland's modifier bits, in the order a combination is usually written.
_HYPR_MODIFIERS = ((4, 'Ctrl'), (64, 'Super'), (8, 'Alt'), (1, 'Shift'))

# A key that is itself a modifier sets its own bit while held ("Alt_R" arrives
# with the Alt bit), which would read as "Alt+Right Alt".
_HYPR_MODIFIER_KEY_BITS = {'Control': 4, 'Super': 64, 'Alt': 8, 'Shift': 1}

_HYPR_KEY_NAMES = {
    'SPACE': 'Space', 'RETURN': 'Enter', 'Escape': 'Esc', 'TAB': 'Tab',
    'Alt_R': 'Right Alt', 'Alt_L': 'Left Alt',
    'Control_R': 'Right Ctrl', 'Control_L': 'Left Ctrl',
    'Super_R': 'Right Super', 'Super_L': 'Left Super',
    'Shift_R': 'Right Shift', 'Shift_L': 'Left Shift',
}


# Writes one Hyprland binding as a key combination, e.g. "Ctrl+Alt+Space".
def _hyprland_combo(bind: dict) -> str:
    key = bind.get('key') or ''
    modmask = bind.get('modmask') or 0
    own_bit = _HYPR_MODIFIER_KEY_BITS.get(key.split('_')[0], 0)
    modifiers = [name for bit, name in _HYPR_MODIFIERS if modmask & bit and bit != own_bit]
    return '+'.join(modifiers + [_HYPR_KEY_NAMES.get(key, key)])


# Pure core: turns Hyprland's binding list into cheat-sheet rows (label, key,
# what it does). Picks bindings whose description mentions dictation. A key
# bound on press and on release is push-to-talk, so the pair is one row.
def hyprland_rows(binds: list) -> list:
    dictation = [b for b in binds if 'dictation' in (b.get('description') or '').lower()]
    released = {(b.get('modmask'), b.get('key')) for b in dictation if b.get('release')}

    rows = []
    for bind in dictation:
        if bind.get('release'):
            continue
        combo = _hyprland_combo(bind)
        label = (bind.get('description') or '').removeprefix('Whisper Local: ')
        label = label[:1].upper() + label[1:]
        if (bind.get('modmask'), bind.get('key')) in released:
            rows.append(("Push to talk", f"Hold {combo}",
                         "Hold to record; release to stop and paste"))
        elif 'cancel' in label.lower():
            rows.append((label, combo,
                         "Discard the recording without transcribing (only while recording)"))
        elif 'toggle' in label.lower():
            rows.append((label, combo, "Press to start; press again to stop and paste"))
        else:
            rows.append((label, combo, ""))
    return rows


# Reads the live bindings over Hyprland's socket. Says so in a row when there
# are none to show, rather than leaving the window empty.
def _hyprland_items() -> list:
    try:
        from .platform.linux import hyprland
        rows = hyprland_rows(hyprland.binds())
    except Exception as e:
        logger.warning(f"Could not read Hyprland's key bindings: {e}")
        rows = []
    return rows or [("No dictation keys found", None,
                     "Hyprland isn't reachable, or no binding mentions dictation")]
