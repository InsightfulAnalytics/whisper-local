# app_rules.py
# Loads per-app dictation overrides from app_rules.yaml and matches them against
# the active foreground window (imported lazily so pure helpers stay importable
# without OS-specific dependencies).

import logging
from pathlib import Path
from typing import Optional

from ruamel.yaml import YAML

# `foreground` is imported lazily inside match_for_foreground: the .platform
# chain pulls in OS-specific deps (pywin32 / pyobjc) that lean environments
# (CI smoke tests, dev checkouts) don't have. Keeping it lazy lets app_rules -
# and its pure formatting_overrides() helper - import anywhere.
from .safe_io import atomic_write_text, file_lock
from .utils import get_user_app_data_path, resolve_asset_path

USER_FILE = "app_rules.yaml"
DEFAULTS_FILE = "app_rules.defaults.yaml"

# Post-processing toggles a rule may override per app (e.g. code editors: no
# auto-capitalization or trailing periods; email: full sentences). Only keys
# present in the rule override the global postprocess config.
FORMATTING_KEYS = ('capitalize_first', 'ensure_punctuation',
                   'strip_trailing_period', 'inline_formatting')


def formatting_overrides(rule) -> dict:
    if not rule:
        return {}
    return {k: bool(rule[k]) for k in FORMATTING_KEYS if k in rule}


class AppRules:
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.rules: list = []
        self._file_sig = None
        self._mtime = 0
        self._path: Optional[Path] = None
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
            raw = data.get("rules", []) if isinstance(data, dict) else []
            if not isinstance(raw, list):
                raw = []
            self.rules = [r for r in raw if isinstance(r, dict)]
            self._file_sig = self._read_sig()
            self._mtime = self._file_sig[0] if self._file_sig else 0
        except Exception as e:
            self.logger.error(f"Failed to load {self._path}: {e}")

    def _reload_if_changed(self):
        if not self._path:
            return
        sig = self._read_sig()
        if sig is not None and sig != self._file_sig:
            self.logger.info(f"Reloading {self._path}")
            self._reload_from_disk()

    def match_for_foreground(self) -> Optional[dict]:
        self._reload_if_changed()
        if not self.rules:
            return None
        from .platform import foreground
        info = foreground.get_foreground_app()
        if not info:
            return None
        exe = info.get('exe', '').lower()
        title = info.get('title', '').lower()
        if not exe and not title:
            return None
        for rule in self.rules:
            if self._matches(rule, exe, title):
                return rule
        return None

    def _matches(self, rule: dict, exe: str, title: str) -> bool:
        patterns = rule.get('match')
        if isinstance(patterns, str):
            patterns = [patterns]
        if not patterns:
            return False
        for pattern in patterns:
            p = str(pattern).lower()
            if p and (p in exe or p in title):
                return True
        return False
