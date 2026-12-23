# transforms.py
# Loads user-defined LLM text transforms from transforms.yaml, captures the
# active selection safely via clipboard sentinel, runs the configured LLM
# backend, and pastes the rewritten text back while restoring the clipboard.

import logging
import time
import uuid
from pathlib import Path
from typing import List, Optional

import pyperclip
from ruamel.yaml import YAML

# `keyboard` is imported lazily inside the methods that need it. The chain
# .platform -> .platform.windows pulls in win32api, which doesn't exist on Linux.
# Keeping the import lazy means transforms.py is importable on CI (Linux smoke
# tests) and from tools that only need to read transforms.yaml metadata.
from .safe_io import atomic_write_text, file_lock
from .text_postprocess import _llm_polish, _provider
from .utils import get_user_app_data_path, resolve_asset_path

USER_FILE = "transforms.yaml"
DEFAULTS_FILE = "transforms.defaults.yaml"


class TransformsManager:
    def __init__(self, llm_config_provider=None, system_tray=None):
        self.logger = logging.getLogger(__name__)
        self.transforms: list = []
        self._file_sig = None
        self._mtime = 0
        self._path: Optional[Path] = None
        self.llm_config_provider = llm_config_provider
        self.system_tray = system_tray
        self._load()

    def _load(self):
        user_path = Path(get_user_app_data_path()) / USER_FILE
        user_path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(user_path):
            if not user_path.exists():
                defaults = Path(resolve_asset_path(DEFAULTS_FILE))
                if defaults.exists():
                    atomic_write_text(user_path, defaults.read_text(encoding="utf-8"))
        if not user_path.exists():
            return
        self._path = user_path
        self._reload_from_disk()

    def _read_sig(self) -> Optional[tuple[int, int]]:
        if not self._path:
            return None
        try:
            st = self._path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _reload_from_disk(self):
        if not self._path:
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                data = YAML().load(f) or {}
            raw = data.get("transforms", []) if isinstance(data, dict) else []
            if not isinstance(raw, list):
                raw = []
            self.transforms = [t for t in raw if isinstance(t, dict)]
            self._file_sig = self._read_sig()
            self._mtime = self._file_sig[0] if self._file_sig else 0
            self.logger.info(f"Loaded {len(self.transforms)} transforms")
        except Exception as e:
            self.logger.error(f"Failed to load transforms: {e}")

    def reload_if_changed(self):
        if not self._path:
            return
        sig = self._read_sig()
        if sig is not None and sig != self._file_sig:
            self.logger.info("Transforms file changed; reloading")
            self._reload_from_disk()

    def list_transforms(self) -> list:
        return list(self.transforms)

    def transforms_with_hotkeys(self) -> list:
        return [t for t in self.transforms if t.get('hotkey')]

    def find(self, name: str) -> Optional[dict]:
        if not name:
            return None
        for t in self.transforms:
            if t.get('name', '').lower() == name.lower():
                return t
        return None

    def apply(self, name: str) -> bool:
        self.reload_if_changed()
        transform = self.find(name)
        if not transform:
            self.logger.warning(f"Unknown transform: {name}")
            self._notify(f"Transform '{name}' not found")
            return False

        prompt = transform.get('prompt')
        if not prompt:
            self._notify(f"Transform '{name}' has no prompt")
            return False

        try:
            original_clipboard = pyperclip.paste() or ''
        except Exception:
            original_clipboard = ''

        # Place a unique sentinel on the clipboard before Ctrl+C so selecting
        # text that happens to match the existing clipboard is not misread as
        # "nothing selected".
        sentinel = f"__whisper_local_sel_{uuid.uuid4().hex}__"
        used_sentinel = False
        try:
            pyperclip.copy(sentinel)
            used_sentinel = True
        except Exception:
            used_sentinel = False

        import sys
        mod = 'cmd' if sys.platform == 'darwin' else 'ctrl'
        try:
            from .platform import keyboard as kb
            kb.send_hotkey(mod, 'c')
            time.sleep(0.12)
            selection = pyperclip.paste() or ''
        except Exception as e:
            self.logger.error(f"Selection capture failed: {e}")
            try:
                pyperclip.copy(original_clipboard)
            except Exception:
                pass
            return False

        has_selection = bool(selection) and (
            selection != sentinel if used_sentinel else selection != original_clipboard
        )
        if not has_selection:
            self.logger.info(f"Transform '{name}': no selection")
            self._notify(f"Select text first, then apply '{transform.get('name', name)}'")
            try: pyperclip.copy(original_clipboard)
            except Exception: pass
            return False

        if not self.llm_config_provider:
            self._notify("Transforms require LLM config (postprocess.llm)")
            try: pyperclip.copy(original_clipboard)
            except Exception: pass
            return False

        full_prompt = f"{prompt}\n\n{selection}"
        llm_cfg = dict(self.llm_config_provider() or {})
        llm_cfg['enabled'] = True
        llm_cfg['prompt'] = '{text}'
        # Per-transform model/timeout overrides have to land on the keys the
        # ACTIVE backend reads, or they silently do nothing after a provider switch.
        backend = _provider(llm_cfg)
        if transform.get('model'):
            llm_cfg['claude_model' if backend == 'claude' else 'model'] = transform['model']
        if transform.get('timeout') is not None:
            llm_cfg['claude_timeout' if backend == 'claude' else 'timeout'] = transform['timeout']

        result = _llm_polish(full_prompt, llm_cfg)
        if not result:
            self.logger.warning(f"Transform '{name}' returned empty from {backend}")
            self._notify(f"Transform '{name}' failed — {backend} unreachable?")
            try: pyperclip.copy(original_clipboard)
            except Exception: pass
            return False

        try:
            from .platform import keyboard as kb
            pyperclip.copy(result)
            time.sleep(0.05)
            kb.send_hotkey(mod, 'v')
            time.sleep(0.2)
        finally:
            try: pyperclip.copy(original_clipboard)
            except Exception: pass

        self.logger.info(f"Transform '{name}' applied: {len(selection)} → {len(result)} chars")
        print(f"   ✓ Transform '{transform.get('name', name)}' applied")
        return True

    def _notify(self, msg: str):
        if self.system_tray:
            try:
                self.system_tray.notify(msg)
            except Exception:
                pass
        print(f"   ⚠ {msg}")
