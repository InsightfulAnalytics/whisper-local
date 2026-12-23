# voice_commands.py
# Loads, watches, matches, and executes user-defined voice commands from
# commands.yaml. Supports shell commands (with risky/untrusted confirmation),
# hotkeys, template-expanded typing, LLM rephrase, and chained actions.

import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Optional

import pyperclip
from ruamel.yaml import YAML

from .safe_io import atomic_write_text, file_lock
from .utils import resolve_asset_path, get_user_app_data_path
from .platform import keyboard

RISKY_PATTERNS = re.compile(
    r'\b(rm\s+-r|del\s+/[sq]|format\s+\w:|shutdown|reg\s+delete|sudo|takeown|del\s+/f)\b'
    r'|>(?!\s*null)|\|\s*(out-file|tee)\b',
    flags=re.IGNORECASE,
)


class VoiceCommandManager:
    def __init__(self, enabled=True, clipboard_manager=None, log_transcriptions=False, llm_config_provider=None):
        self.enabled = enabled
        self.clipboard_manager = clipboard_manager
        self.log_transcriptions = log_transcriptions
        self.llm_config_provider = llm_config_provider
        self.logger = logging.getLogger(__name__)

        if not self.enabled:
            self.logger.info("Voice commands disabled by configuration")
            return

        defaults_path = resolve_asset_path("commands.defaults.yaml")
        user_path = os.path.join(get_user_app_data_path(), "commands.yaml")
        self._spawned_processes = []
        self._commands_sig = None

        Path(user_path).parent.mkdir(parents=True, exist_ok=True)
        with file_lock(user_path):
            if not os.path.exists(user_path):
                atomic_write_text(user_path, Path(defaults_path).read_text(encoding='utf-8'))
                self.logger.info(f"Created user commands file from defaults: {user_path}")

            yaml = YAML()
            try:
                with open(user_path, 'r', encoding='utf-8') as f:
                    data = yaml.load(f)
            except Exception as e:
                self.logger.error(f"Failed to parse {user_path}: {e}")
                raise

        self.commands_path = user_path
        self._commands_sig = self._read_file_sig()
        self._commands_mtime = self._commands_sig[0] if self._commands_sig else 0
        raw_commands = data.get('commands', []) if isinstance(data, dict) else []
        if not isinstance(raw_commands, list):
            raw_commands = []
        self.commands = self._validate_commands(raw_commands)
        self.commands.sort(key=lambda cmd: len(cmd.get('trigger', '')), reverse=True)
        self.logger.info(f"Loaded {len(self.commands)} voice commands")

    # Filters out malformed entries and ensures every command has a match rule
    # and exactly one primary action.
    def _validate_commands(self, raw_commands: list) -> list:
        valid = []
        for i, cmd in enumerate(raw_commands):
            if not isinstance(cmd, dict):
                self.logger.warning(f"Command {i}: expected mapping, skipping")
                continue
            trigger = cmd.get('trigger', '')
            has_match = bool(trigger or cmd.get('match_regex'))
            action_count = sum(1 for key in ('run', 'hotkey', 'type', 'rephrase') if key in cmd)

            if not has_match:
                self.logger.warning(f"Command {i}: missing trigger and match_regex, skipping")
                continue

            if action_count != 1:
                self.logger.warning(f"Command '{trigger}': needs exactly one of 'run', 'hotkey', 'type', or 'rephrase', skipping")
                continue

            valid.append(cmd)
        return valid

    # Strips punctuation and collapses whitespace so spoken text and triggers
    # containing punctuation compare consistently.
    @staticmethod
    def _normalize_phrase(text: str) -> str:
        return ' '.join(re.sub(r'[^\w\s]', '', (text or '').lower()).split())

    def match_command(self, text: str) -> Optional[dict]:
        self._reload_if_changed()
        normalized = self._normalize_phrase(text)

        for command in self.commands:
            raw_trigger = command.get('trigger', '')
            trigger = self._normalize_phrase(raw_trigger)
            regex_pattern = command.get('match_regex')

            if regex_pattern:
                try:
                    if re.search(regex_pattern, text, flags=re.IGNORECASE):
                        return command
                except re.error as e:
                    self.logger.warning(f"Invalid regex in command '{raw_trigger}': {e}")
                    continue

            if trigger and trigger in normalized:
                return command

        return None

    # Captures the current selection without confusing "selected text happens to
    # match the existing clipboard" with "nothing was selected".
    def _capture_selection(self, original_clipboard: str, delay_s: float = 0.1) -> tuple[str, bool]:
        import time
        sentinel = f"__whisper_local_sel_{uuid.uuid4().hex}__"
        used_sentinel = False
        try:
            pyperclip.copy(sentinel)
            used_sentinel = True
        except Exception:
            used_sentinel = False

        try:
            copy_mod = 'cmd' if sys.platform == 'darwin' else 'ctrl'
            keyboard.send_hotkey(copy_mod, 'c')
            time.sleep(delay_s)
            selection_text = pyperclip.paste() or ''
        except Exception:
            selection_text = ''
        finally:
            if used_sentinel:
                try:
                    pyperclip.copy(original_clipboard)
                except Exception:
                    pass

        if not selection_text:
            return '', False
        if used_sentinel:
            return ('', False) if selection_text == sentinel else (selection_text, True)
        if selection_text == original_clipboard:
            return '', False
        try:
            pyperclip.copy(original_clipboard)
        except Exception:
            pass
        return selection_text, True

    # Expand ${clipboard} / ${selection} template vars in a single pass so a
    # selection containing literal "${clipboard}" is never expanded a second time.
    # When shell_safe is True (i.e. the result is headed for a shell `run:`
    # command), each substituted value is shlex.quote()'d so metacharacters
    # can't break out of an argument. shlex.quote is POSIX-correct; on Windows
    # cmd.exe it isn't a complete defence, which is why _execute_shell ALSO
    # forces a confirmation whenever a run: command contains template vars.
    def _expand_template(self, value: str, shell_safe: bool = False) -> str:
        if not value or '${' not in value:
            return value
        try:
            clipboard_text = pyperclip.paste() or ''
        except Exception:
            clipboard_text = ''

        def _sub(text: str) -> str:
            return shlex.quote(text) if shell_safe else text

        selection_text = None
        if '${selection}' in value:
            selection_text, _ = self._capture_selection(clipboard_text, delay_s=0.1)

        replacements = {
            'clipboard': clipboard_text,
            'selection': selection_text if selection_text is not None else '',
        }

        def _replace_match(match: re.Match) -> str:
            return _sub(replacements[match.group(1)])

        return re.sub(r'\$\{(selection|clipboard)\}', _replace_match, value)

    def _read_file_sig(self) -> Optional[tuple[int, int]]:
        try:
            st = os.stat(self.commands_path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _reload_if_changed(self):
        if not getattr(self, 'commands_path', None):
            return
        current_sig = self._read_file_sig()
        if current_sig is None or current_sig == getattr(self, '_commands_sig', None):
            return

        self.logger.info(f"Detected change to {self.commands_path}, reloading commands")
        try:
            yaml = YAML()
            with open(self.commands_path, 'r', encoding='utf-8') as f:
                data = yaml.load(f)
            raw = data.get('commands', []) if isinstance(data, dict) else []
            if not isinstance(raw, list):
                raw = []
            new_commands = self._validate_commands(raw)
            new_commands.sort(key=lambda cmd: len(cmd.get('trigger', '')), reverse=True)
            self.commands = new_commands
            self._commands_sig = current_sig
            self._commands_mtime = current_sig[0]
            self.logger.info(f"Reloaded {len(self.commands)} voice commands")
            print(f"   🔄 Reloaded {len(self.commands)} voice commands from commands.yaml")
        except Exception as e:
            self.logger.error(f"Failed to reload commands: {e}")
            print(f"   ⚠ Failed to reload commands.yaml: {e}")

    def execute_command(self, command: dict, use_auto_enter: bool = False):
        trigger = command.get('trigger', '')
        self._execute_action(command, trigger, use_auto_enter)
        for step in command.get('then', []) or []:
            if isinstance(step, dict):
                self._execute_action(step, trigger + " · then", use_auto_enter=False)

    def _execute_action(self, command: dict, trigger: str, use_auto_enter: bool = False):
        if 'run' in command:
            # If the command pulls in clipboard/selection content, that content is
            # untrusted — force a confirmation so the user always sees the final
            # command before it runs, regardless of the risky-pattern heuristic.
            had_untrusted = '${' in (command['run'] or '')
            expanded = self._expand_template(command['run'], shell_safe=True)
            self._execute_shell(expanded, trigger,
                                 require_confirm=command.get('confirm', None),
                                 force_confirm=had_untrusted)
        elif 'hotkey' in command:
            self._send_hotkey(command['hotkey'], trigger)
        elif 'type' in command:
            self._deliver_text(self._expand_template(command['type']), trigger, use_auto_enter)
        elif 'rephrase' in command:
            self._execute_rephrase(command['rephrase'], trigger)
        elif 'delay' in command:
            import time
            try:
                seconds = float(command['delay'])
            except (TypeError, ValueError):
                seconds = 0.0
            seconds = max(0.0, min(60.0, seconds))
            time.sleep(seconds)

    def _execute_rephrase(self, instruction: str, trigger: str):
        import time
        from .text_postprocess import _llm_polish, _provider

        if not self.llm_config_provider:
            print("   ✗ Rephrase requires LLM config (postprocess.llm); nothing wired")
            return

        try:
            original_clipboard = pyperclip.paste() or ''
        except Exception:
            original_clipboard = ''

        selection, has_selection = self._capture_selection(original_clipboard, delay_s=0.12)

        if not has_selection:
            print(f"   ✗ Nothing selected to rephrase ({trigger})")
            try: pyperclip.copy(original_clipboard)
            except Exception: pass
            return

        full_prompt = (
            f"{instruction}\n\n"
            "Output ONLY the rewritten text with no preamble, no quotes, no commentary.\n\n"
            f"Input:\n{selection}"
        )
        llm_cfg = dict(self.llm_config_provider() or {})
        llm_cfg['enabled'] = True
        llm_cfg['prompt'] = '{text}'

        polished = _llm_polish(full_prompt, llm_cfg)
        if not polished:
            print(f"   ✗ Rephrase failed — {_provider(llm_cfg)} unreachable or returned nothing")
            try: pyperclip.copy(original_clipboard)
            except Exception: pass
            return

        try:
            pyperclip.copy(polished)
            time.sleep(0.05)
            keyboard.send_hotkey('ctrl', 'v')
            time.sleep(0.2)
        finally:
            try: pyperclip.copy(original_clipboard)
            except Exception: pass

        self.logger.info(f"Rephrased via '{trigger}': {len(selection)} → {len(polished)} chars")
        print(f"   ✓ Rephrased: {trigger}")

    def _execute_shell(self, run_str: str, trigger: str, require_confirm: Optional[bool] = None,
                       force_confirm: bool = False):
        is_risky = bool(RISKY_PATTERNS.search(run_str))
        # Explicit confirm: setting wins; otherwise confirm if risky OR if the
        # command was built from untrusted clipboard/selection content.
        if require_confirm is not None:
            needs_confirm = require_confirm or force_confirm
        else:
            needs_confirm = is_risky or force_confirm
        if needs_confirm and not self._confirm_risky_command(trigger, run_str):
            self.logger.info(f"User declined risky command '{trigger}'")
            print(f"   ✗ Cancelled: {trigger}")
            return

        # Reap finished child handles so spawned commands don't accumulate zombies.
        spawned = getattr(self, '_spawned_processes', None)
        if spawned is None:
            spawned = []
            self._spawned_processes = spawned
        spawned[:] = [p for p in spawned if p.poll() is None]

        try:
            proc = subprocess.Popen(run_str, shell=True)
            spawned.append(proc)
            self.logger.info(f"Executed command '{trigger}' (pid={proc.pid}): {run_str}")
            print(f"   Executed: {trigger}")
        except Exception as e:
            self.logger.error(f"Failed to execute command '{trigger}': {e}")
            print(f"   Failed to execute command: {e}")

    # Prompts before running risky or template-expanded shell commands. Fails
    # closed (returns False) on every platform if no interactive dialog can be
    # shown or if the user cancels.
    def _confirm_risky_command(self, trigger: str, run_str: str) -> bool:
        title = "Whisper Local - Confirm command"
        message = f"Voice command '{trigger}' would run:\n\n{run_str}\n\nProceed?"

        if os.name == 'nt':
            try:
                import ctypes
                MB_YESNO = 0x4
                MB_ICONWARNING = 0x30
                MB_DEFBUTTON2 = 0x100
                IDYES = 6
                result = ctypes.windll.user32.MessageBoxW(
                    0,
                    message,
                    title,
                    MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
                )
                return result == IDYES
            except Exception as e:
                self.logger.error(f"Could not show confirm dialog: {e}")
                return False

        # Prefer native desktop dialog helpers on POSIX so we don't spawn a
        # second Tk root inside the main process.
        if shutil.which('zenity'):
            try:
                result = subprocess.run(
                    ['zenity', '--question', '--title', title, '--text', message,
                     '--default-cancel', '--no-markup'],
                    check=False,
                )
                return result.returncode == 0
            except Exception as e:
                self.logger.error(f"zenity confirm dialog failed: {e}")
                return False

        if sys.platform == 'darwin' and shutil.which('osascript'):
            # Pass title and message via argv so quotes or markup in expanded
            # command text can never inject AppleScript.
            script = (
                'on run argv\n'
                'display dialog (item 2 of argv) with title (item 1 of argv) '
                'buttons {"No", "Yes"} default button "No" with icon caution\n'
                'end run'
            )
            try:
                result = subprocess.run(
                    ['osascript', '-e', script, '--', title, message],
                    capture_output=True,
                    check=False,
                )
                return result.returncode == 0
            except Exception as e:
                self.logger.error(f"osascript confirm dialog failed: {e}")
                return False

        if shutil.which('kdialog'):
            import html as _html
            try:
                result = subprocess.run(
                    ['kdialog', '--title', title,
                     '--warningyesno', _html.escape(message, quote=False),
                     '--default', 'No'],
                    check=False,
                )
                return result.returncode == 0
            except Exception as e:
                self.logger.error(f"kdialog confirm dialog failed: {e}")
                return False

        # Fallback: run a tiny isolated Tk messagebox in a subprocess so it
        # never collides with LevelOverlay's Tk interpreter.
        if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
            script = (
                "import sys, tkinter as tk; from tkinter import messagebox; "
                "r = tk.Tk(className='WhisperLocalConfirm'); r.withdraw(); "
                "r.attributes('-topmost', True); "
                "ok = messagebox.askyesno(sys.argv[1], sys.argv[2], default='no', icon='warning', parent=r); "
                "r.destroy(); sys.exit(0 if ok else 1)"
            )
            try:
                result = subprocess.run(
                    [sys.executable, '-P', '-c', script, title, message],
                    check=False,
                )
                return result.returncode == 0
            except Exception as e:
                self.logger.error(f"Tk confirm dialog failed: {e}")
                return False

        self.logger.warning(
            f"No interactive confirmation dialog available for risky command '{trigger}'; denying"
        )
        return False

    def _send_hotkey(self, hotkey_str: str, trigger: str):
        keys = [k.strip() for k in hotkey_str.lower().split('+')]
        try:
            keyboard.send_hotkey(*keys)
            self.logger.info(f"Sent hotkey '{trigger}': {hotkey_str}")
            print(f"   ✓ Sent hotkey: {trigger} [{hotkey_str}]")
        except Exception as e:
            self.logger.error(f"Failed to send hotkey '{trigger}': {e}")
            print(f"   Failed to send hotkey: {e}")

    def _deliver_text(self, text: str, trigger: str, use_auto_enter: bool = False):
        try:
            if self.clipboard_manager:
                self.clipboard_manager.deliver_transcription(text, use_auto_enter)
                if self.log_transcriptions:
                    self.logger.info(f"Delivered text '{trigger}': {text}")
                else:
                    self.logger.info(f"Delivered text for '{trigger}'")
                print(f"   ✓ Typed: {text}")
            else:
                self.logger.error("No clipboard manager available for type command")
                print(f"   Failed: clipboard manager not available")
        except Exception as e:
            self.logger.error(f"Failed to deliver text '{trigger}': {e}")
            print(f"   Failed to deliver text: {e}")
