# profiles.py
# Loads named settings profiles from profiles.yaml and applies their overrides
# onto user_settings.yaml via ConfigManager using deep merges so sibling keys
# in nested config sections are preserved.

from pathlib import Path
from typing import Dict, List, Optional

from ruamel.yaml import YAML

from .config_manager import deep_merge_config
from .safe_io import atomic_write_text, file_lock, locked_update_yaml
from .utils import get_user_app_data_path, resolve_asset_path

PROFILES_FILE = "profiles.yaml"
PROFILES_DEFAULTS = "profiles.defaults.yaml"


class ProfileManager:
    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.profiles: Dict[str, dict] = {}
        self.active: Optional[str] = None
        self._load()

    def _load(self):
        user_path = Path(get_user_app_data_path()) / PROFILES_FILE
        user_path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(user_path):
            if not user_path.exists():
                defaults = Path(resolve_asset_path(PROFILES_DEFAULTS))
                if defaults.exists():
                    atomic_write_text(user_path, defaults.read_text(encoding="utf-8"))

        if not user_path.exists():
            return

        try:
            with open(user_path, encoding="utf-8") as f:
                data = YAML().load(f) or {}
        except Exception:
            return

        if not isinstance(data, dict):
            return
        raw_profiles = data.get("profiles", {}) or {}
        self.profiles = {
            k: v for k, v in raw_profiles.items() if isinstance(v, dict)
        } if isinstance(raw_profiles, dict) else {}
        self.active = data.get("active") or None

    def list_profiles(self) -> List[str]:
        return list(self.profiles.keys())

    def get_active(self) -> Optional[str]:
        return self.active

    # Deep-merges nested override dicts against the current config so sibling
    # keys (e.g. other postprocess.llm fields) are never wiped.
    def apply(self, name: str) -> bool:
        if name not in self.profiles:
            return False
        overrides = self.profiles[name].get("overrides", {})
        if not isinstance(overrides, dict):
            return False
        for section, values in overrides.items():
            if not isinstance(values, dict):
                continue
            current_section = self.config_manager.config.get(section, {})
            if not isinstance(current_section, dict):
                current_section = {}
            for key, value in values.items():
                current_val = current_section.get(key)
                if isinstance(current_val, dict) and isinstance(value, dict):
                    value = deep_merge_config(current_val, value)
                self.config_manager.update_user_setting(section, key, value)
        self.active = name
        self._persist_active()
        return True

    def _persist_active(self):
        path = Path(get_user_app_data_path()) / PROFILES_FILE
        if not path.exists():
            return
        try:
            def _set_active(data):
                if not isinstance(data, dict):
                    return data
                data["active"] = self.active
                return data
            locked_update_yaml(path, _set_active)
        except Exception:
            pass
