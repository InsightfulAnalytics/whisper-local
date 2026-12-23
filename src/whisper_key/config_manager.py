# config_manager.py
# Loads, merges, validates, hot-reloads, and atomically persists Whisper Local
# settings (user_settings.yaml layered over config.defaults.yaml).

import os
import copy
import logging
from typing import Dict, Any, Optional
from io import StringIO

from ruamel.yaml import YAML

from .safe_io import atomic_write_text, file_lock
from .utils import resolve_asset_path, beautify_hotkey, get_user_app_data_path, get_version
from .platform import IS_LINUX, IS_MACOS

REPO_URL = "https://github.com/InsightfulAnalytics/whisper-local"


def _build_settings_header():
    version = get_version()
    ref = "master" if version.endswith("-dev") else f"v{version}"
    return (
        f"# Whisper Local {version} - User Settings\n"
        "#\n"
        f"# Available settings: {REPO_URL}/tree/{ref}?tab=readme-ov-file#%EF%B8%8F-configuration\n"
        f"# Defaults reference: {REPO_URL}/blob/{ref}/src/whisper_key/config.defaults.yaml\n"
        "\n"
    )

EXTENSIBLE_PATHS = {'whisper.models', 'streaming.models'}

def deep_merge_config(default_config: Dict[str, Any],
                      user_config: Dict[str, Any]) -> Dict[str, Any]:

    result = default_config.copy()

    for key, value in user_config.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge_config(result[key], value)
        else:
            result[key] = value

    return result


def _to_plain(obj):
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_plain(v) for v in obj]
    return obj


def _compute_overrides(config, defaults, path_prefix=''):
    overrides = {}
    for key, value in config.items():
        current_path = f"{path_prefix}.{key}" if path_prefix else key
        if key not in defaults:
            if current_path in EXTENSIBLE_PATHS or path_prefix in EXTENSIBLE_PATHS:
                overrides[key] = value
            continue
        if isinstance(value, dict) and isinstance(defaults[key], dict):
            nested = _compute_overrides(value, defaults[key], current_path)
            if nested:
                overrides[key] = nested
        elif value != defaults[key]:
            overrides[key] = value
    return overrides


def _parse_platform_value(value: str) -> str:
    parts = value.split(' | macos:')
    default_value = parts[0].strip()
    macos_value = parts[1].strip() if len(parts) > 1 else default_value
    return macos_value if IS_MACOS else default_value


def _resolve_platform_values(config: Dict[str, Any]) -> Dict[str, Any]:
    for key, value in config.items():
        if isinstance(value, dict):
            _resolve_platform_values(value)
        elif isinstance(value, str) and ' | macos:' in value:
            config[key] = _parse_platform_value(value)
    return config


# The postprocess.ollama block became postprocess.llm when a second backend
# (Claude) was added. Without this, an upgraded install keeps its old block, has it
# pruned as an unknown key, and silently loses AI polish. Rename in memory and say so.
# ponytail: delete this shim a release or two after the rename has shipped.
def _migrate_ollama_key(user_config: Dict[str, Any], logger):
    section = user_config.get('postprocess')
    if not isinstance(section, dict) or 'ollama' not in section or 'llm' in section:
        return
    section['llm'] = section.pop('ollama')
    logger.warning("postprocess.ollama renamed to postprocess.llm; applying the old block for now")
    print("   ⚠ Settings: 'postprocess.ollama' is now 'postprocess.llm'. "
          "Please rename that key in user_settings.yaml")


class ConfigManager:   
    def __init__(self, config_path: str = None, use_user_settings: bool = True, quiet: bool = False):
        if config_path is None:
            config_path = resolve_asset_path("config.defaults.yaml")
        
        self.default_config_path = config_path
        self.use_user_settings = use_user_settings
        self.config = {}
        self.logger = logging.getLogger(__name__)
        
        self.config_path = self._determine_config_path(use_user_settings, config_path)
        
        self.config = self._load_config()

        # Baseline file signature for postprocess hot-reload (see get_postprocess_config).
        self._postprocess_sig = self._read_user_settings_sig() if self.use_user_settings else None
        self._postprocess_mtime = self._postprocess_sig[0] if self._postprocess_sig else None

        if not quiet:
            self._print_config_status()

        self.logger.info("Configuration loaded successfully")
    
    def _determine_config_path(self, use_user_settings: bool, config_path: str) -> str:
        if use_user_settings:
            whisperkey_dir = get_user_app_data_path()
            self.user_settings_path = os.path.join(whisperkey_dir, 'user_settings.yaml')
            return self.user_settings_path
        else:
            return config_path
    
    
    def _read_user_settings_sig(self) -> Optional[tuple[int, int]]:
        try:
            st = os.stat(self.user_settings_path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _ensure_user_settings_exist(self):
        user_settings_dir = os.path.dirname(self.user_settings_path)

        if not os.path.exists(user_settings_dir):
            os.makedirs(user_settings_dir, exist_ok=True)

        with file_lock(self.user_settings_path):
            if not os.path.exists(self.user_settings_path):
                atomic_write_text(self.user_settings_path, _build_settings_header())
                self.logger.info(f"Created user settings at {self.user_settings_path}")
    
    def _remove_unused_keys_from_user_config(self, user_config: Dict[str, Any], default_config: Dict[str, Any]):

        sections_to_remove = []

        for section, values in user_config.items():
            if section not in default_config:
                self.logger.info(f"Removed invalid config section: {section}")
                sections_to_remove.append(section)
            elif isinstance(values, dict) and isinstance(default_config[section], dict):
                keys_to_remove = []
                for key in values.keys():
                    if key not in default_config[section] and f"{section}.{key}" not in EXTENSIBLE_PATHS:
                        self.logger.info(f"Removed invalid config key: {section}.{key}")
                        keys_to_remove.append(key)

                for key in keys_to_remove:
                    del values[key]

        for section in sections_to_remove:
            del user_config[section]
    
    def _load_config(self):

        default_config = self._load_default_config()
        self._defaults_baseline = validate_config(
            _resolve_platform_values(copy.deepcopy(default_config)),
            default_config,
            self.logger,
        )

        if self.use_user_settings:
            self._ensure_user_settings_exist()

            try:
                yaml = YAML()
                with open(self.config_path, 'r', encoding='utf-8') as file:
                    user_config = yaml.load(file)

                if user_config is None:
                    user_config = {}

                _migrate_ollama_key(user_config, self.logger)
                self._remove_unused_keys_from_user_config(user_config, default_config)
                merged_config = deep_merge_config(default_config, user_config)
                resolved_config = _resolve_platform_values(merged_config)
                self.logger.info(f"Loaded user configuration from {self.config_path}")

                validated_config = validate_config(resolved_config, default_config, self.logger)
                self.config = validated_config

                return validated_config

            except Exception as e:
                if "YAML" in str(e):
                    self.logger.error(f"Error parsing user YAML config: {e}")
                else:
                    self.logger.error(f"Error loading user config file: {e}")
                print(f"   ✗ Error loading user settings, using defaults: {e}")

        self.logger.info(f"Using default configuration from {self.default_config_path}")
        return _resolve_platform_values(default_config)
    
    def _load_default_config(self) -> Dict[str, Any]:
        try:
            yaml = YAML()
            with open(self.default_config_path, 'r', encoding='utf-8') as file:
                default_config = yaml.load(file)
            
            if default_config:
                self.logger.info(f"Loaded default configuration from {self.default_config_path}")
                return default_config
            else:
                self.logger.error(f"Default config file {self.default_config_path} is empty")
                raise ValueError("Default configuration is empty")
                
        except Exception as e:
            if "YAML" in str(e):
                self.logger.error(f"Error parsing default YAML config: {e}")
            else:
                self.logger.error(f"Error loading default config file: {e}")
            raise

    # Writes a full YAML overrides dict atomically under the sibling lock.
    def _write_user_config(self, user_config):
        yaml = YAML()
        yaml.preserve_quotes = True
        yaml.indent(mapping=2, sequence=4, offset=2)

        body = StringIO()
        yaml.dump(_to_plain(user_config), body)

        content = _build_settings_header() + body.getvalue()
        with file_lock(self.user_settings_path):
            atomic_write_text(self.user_settings_path, content)

    def _print_config_status(self):
        print("📁 Loading configuration...")

        if self.use_user_settings:
            config_dir = os.path.dirname(self.user_settings_path)
            display_dir = self._display_path(config_dir)
            settings_file = os.path.basename(self.user_settings_path)
            print(f"   ✓ Local settings: {display_dir}{os.sep}{settings_file}")

            if self.get_voice_commands_config().get('enabled', True):
                print(f"   ✓ Voice commands: {display_dir}{os.sep}commands.yaml")
            else:
                print(f"   ✓ Voice commands: disabled")

    def _display_path(self, path: str) -> str:
        if IS_MACOS or IS_LINUX:
            home = os.path.expanduser("~")
            if path.startswith(home):
                return "~" + path[len(home):]
        else:
            appdata = os.getenv('APPDATA', '')
            if appdata and path.startswith(appdata):
                return "%APPDATA%" + path[len(appdata):]
        return path
    
    def _get_stop_key_display(self) -> str:
        return beautify_hotkey(self.config['hotkey']['stop_key'])

    def print_stop_instructions_based_on_config(self):
        recording_mode = self.config['hotkey'].get('recording_mode', 'toggle')

        if recording_mode == 'push_to_talk':
            print("   Release key to stop and transcribe")
            return

        stop_key = self._get_stop_key_display()
        auto_paste_enabled = self.config['clipboard']['auto_paste']
        auto_send_key = self.config['hotkey'].get('auto_send_key', '')

        if auto_paste_enabled:
            print(f"   [{stop_key}] to stop and auto-paste")
        else:
            print(f"   [{stop_key}] to stop and copy to clipboard")

        if auto_paste_enabled and auto_send_key:
            print(f"   [{beautify_hotkey(auto_send_key)}] to auto-paste and send with ENTER")

    def print_startup_hotkey_instructions(self):
        # On Linux Hyprland owns the keys (platform/linux/hotkeys.py), so the
        # hotkey settings here describe nothing the user can press.
        if IS_LINUX:
            print("   Hotkeys are bound in Hyprland: ~/.config/whisper-local/shortcuts.lua")
            return
        recording_hotkey = beautify_hotkey(self.config['hotkey']['recording_hotkey'])
        recording_mode = self.config['hotkey'].get('recording_mode', 'toggle')
        mode_hint = " (hold to record)" if recording_mode == "push_to_talk" else ""
        print(f"   [{recording_hotkey}] for transcription{mode_hint}")

        if self.get_voice_commands_config().get('enabled', True):
            command_hotkey = self.config['hotkey'].get('command_hotkey')
            if command_hotkey:
                print(f"   [{beautify_hotkey(command_hotkey)}] for voice commands")

    def print_command_stop_instructions(self):
        stop_key = self._get_stop_key_display()
        auto_send_key = self.config['hotkey'].get('auto_send_key', '')
        keys = f"{stop_key}/{beautify_hotkey(auto_send_key)}" if auto_send_key else stop_key
        print(f"   [{keys}] to stop and execute command")
    
    def get_whisper_config(self) -> Dict[str, Any]:
        return self.config['whisper'].copy()
    
    def get_hotkey_config(self) -> Dict[str, Any]:
        return self.config['hotkey'].copy()
    
    def get_audio_config(self) -> Dict[str, Any]:
        return self.config['audio'].copy()

    def get_audio_host(self) -> Optional[str]:
        return self.config['audio'].get('host')
    
    def get_clipboard_config(self) -> Dict[str, Any]:
        return self.config['clipboard'].copy()
    
    def get_logging_config(self) -> Dict[str, Any]:
        return self.config['logging'].copy()
    
    def get_vad_config(self) -> Dict[str, Any]:
        return self.config['vad'].copy()
    
    def get_system_tray_config(self) -> Dict[str, Any]:
        return self.config['system_tray'].copy()
    
    def get_audio_feedback_config(self) -> Dict[str, Any]:
        return self.config['audio_feedback'].copy()

    def get_voice_commands_config(self) -> Dict[str, Any]:
        return self.config.get('voice_commands', {}).copy()

    def get_console_config(self) -> Dict[str, Any]:
        return self.config.get('console', {}).copy()

    def get_postprocess_config(self) -> Dict[str, Any]:
        # Hot-reload the postprocess section if user_settings.yaml changed on disk,
        # so Settings-GUI/manual edits to formatting (filler words, inline
        # replacements, absorb, Ollama) apply on the NEXT dictation without an app
        # restart. Scoped to postprocess only - the one section read fresh per
        # delivery with no separately-cached consumer.
        self._reload_postprocess_if_changed()
        return copy.deepcopy(self.config.get('postprocess', {}))

    def _reload_postprocess_if_changed(self):
        if not self.use_user_settings:
            return
        sig = self._read_user_settings_sig()
        if sig is None or sig == getattr(self, '_postprocess_sig', None):
            return
        try:
            default_config = self._load_default_config()
            yaml = YAML()
            with open(self.config_path, 'r', encoding='utf-8') as f:
                user_config = yaml.load(f)
            if user_config is None:
                user_config = {}
            if not isinstance(user_config, dict):
                self.logger.warning("Ignoring non-mapping user_settings.yaml during postprocess reload")
                return
            _migrate_ollama_key(user_config, self.logger)
            self._remove_unused_keys_from_user_config(user_config, default_config)
            merged = deep_merge_config(default_config, user_config)
            resolved = _resolve_platform_values(merged)
            validated = validate_config(resolved, default_config, self.logger)
            new_pp = validated.get('postprocess')
            if new_pp is not None:
                self.config['postprocess'] = copy.deepcopy(new_pp)
                self._postprocess_sig = sig
                self._postprocess_mtime = sig[0]
                self.logger.debug("Reloaded postprocess config from disk")
        except Exception as e:
            self.logger.debug(f"postprocess hot-reload failed: {e}")

    def get_streaming_config(self) -> Dict[str, Any]:
        return self.config.get('streaming', {}).copy()

    def get_log_file_path(self) -> str:
        log_filename = self.config['logging']['file']['filename']
        return os.path.join(get_user_app_data_path(), log_filename)

    def get_setting(self, section: str, key: str) -> Any:
        return self.config[section][key]
    
    # Recursively patches only the modified leaf keys into the round-trip YAML
    # document so existing comments and keys edited by other processes survive.
    def _patch_mapping(self, target_map, new_value, default_value):
        if isinstance(new_value, dict) and isinstance(default_value, dict):
            for k, v in new_value.items():
                if k in default_value:
                    d_val = default_value[k]
                    if isinstance(v, dict) and isinstance(d_val, dict):
                        existing = target_map.get(k)
                        if not isinstance(existing, dict):
                            existing = {}
                        self._patch_mapping(existing, v, d_val)
                        if existing:
                            target_map[k] = existing
                        else:
                            target_map.pop(k, None)
                    elif v != d_val:
                        target_map[k] = _to_plain(v)
                    else:
                        target_map.pop(k, None)
                else:
                    target_map[k] = _to_plain(v)
        return target_map

    # Re-reads user_settings.yaml under lock and patches only the modified keys
    # (preserving YAML comments and unrelated keys like hotwords or corrections
    # added concurrently by another process).
    def _save_user_overrides(self, modified_paths=None):
        try:
            yaml = YAML()
            yaml.preserve_quotes = True
            yaml.indent(mapping=2, sequence=4, offset=2)

            with file_lock(self.user_settings_path):
                existed = os.path.exists(self.user_settings_path)
                if existed:
                    with open(self.user_settings_path, 'r', encoding='utf-8') as f:
                        doc = yaml.load(f)
                    if doc is None:
                        doc = {}
                else:
                    doc = {}

                if not isinstance(doc, dict):
                    raise ValueError(f"{self.user_settings_path} does not contain a YAML mapping")

                if modified_paths:
                    pairs = modified_paths
                else:
                    pairs = [
                        (section, key)
                        for section, values in self.config.items()
                        if isinstance(values, dict)
                        for key in values.keys()
                    ]

                for section, key in pairs:
                    if section not in self.config or not isinstance(self.config[section], dict):
                        continue
                    if key not in self.config[section]:
                        continue
                    new_val = self.config[section][key]
                    default_sec = self._defaults_baseline.get(section, {})
                    default_val = default_sec.get(key) if isinstance(default_sec, dict) else None

                    if isinstance(new_val, dict) and isinstance(default_val, dict):
                        sec_map = doc.get(section)
                        if not isinstance(sec_map, dict):
                            sec_map = {}
                        sub_map = sec_map.get(key)
                        if not isinstance(sub_map, dict):
                            sub_map = {}
                        self._patch_mapping(sub_map, new_val, default_val)
                        if sub_map:
                            sec_map[key] = sub_map
                            doc[section] = sec_map
                        else:
                            sec_map.pop(key, None)
                            if not sec_map:
                                doc.pop(section, None)
                    elif new_val != default_val:
                        sec_map = doc.get(section)
                        if not isinstance(sec_map, dict):
                            sec_map = {}
                        sec_map[key] = _to_plain(new_val)
                        doc[section] = sec_map
                    else:
                        sec_map = doc.get(section)
                        if isinstance(sec_map, dict):
                            sec_map.pop(key, None)
                            if not sec_map:
                                doc.pop(section, None)

                body = StringIO()
                yaml.dump(doc, body)
                rendered = body.getvalue()
                if not existed:
                    rendered = _build_settings_header() + rendered
                atomic_write_text(self.user_settings_path, rendered)

            self._postprocess_sig = self._read_user_settings_sig()
            self._postprocess_mtime = self._postprocess_sig[0] if self._postprocess_sig else None
            self.logger.info(f"User overrides saved to {self.user_settings_path}")
        except Exception as e:
            self.logger.error(f"Error saving user overrides to {self.user_settings_path}: {e}")
            raise
    
    def update_audio_host(self, host_name: Optional[str]):
        self.update_user_setting('audio', 'host', host_name)

    def update_user_setting(self, section: str, key: str, value: Any):
        try:
            old_value = None
            if section in self.config and key in self.config[section]:
                old_value = self.config[section][key]

                if old_value != value:
                    self.config[section][key] = value
                    self._save_user_overrides(modified_paths=[(section, key)])

                    self.logger.debug(f"Updated setting {section}.{key}: {old_value} -> {value}")
            else:
                self.logger.error(f"Setting {section}:{key} does not exist")

        except Exception as e:
            self.logger.error(f"Error updating user setting {section}.{key}: {e}")
            raise


def _get_config_value_at_path(config_dict, path):
    keys = path.split('.')
    current = config_dict
    for key in keys:
        current = current[key]
    return current


def _set_config_value_at_path(config_dict, path, value):
    keys = path.split('.')
    current = config_dict
    for key in keys[:-1]:
        current = current[key]
    current[keys[-1]] = value


def _set_to_default(config, default_config, path, prev_value, logger):
    default_value = _get_config_value_at_path(default_config, path)
    _set_config_value_at_path(config, path, default_value)
    logger.warning(f"{prev_value} value not validated for config {path}, setting to default")


def _validate_numeric_range(config, default_config, path, logger, min_val=None, max_val=None):
    current_value = _get_config_value_at_path(config, path)

    if not isinstance(current_value, (int, float)):
        logger.warning(f"{current_value} must be numeric")
        _set_to_default(config, default_config, path, current_value, logger)
    elif min_val is not None and current_value < min_val:
        logger.warning(f"{current_value} must be >= {min_val}")
        _set_to_default(config, default_config, path, current_value, logger)
    elif max_val is not None and current_value > max_val:
        logger.warning(f"{current_value} must be <= {max_val}")
        _set_to_default(config, default_config, path, current_value, logger)


def _resolve_hotkey_conflicts(config, default_config, stop_key, auto_send_key, recording_hotkey, command_hotkey, logger):
    if stop_key == auto_send_key:
        logger.warning(f"   ✗ Auto-send key disabled: '{auto_send_key}' conflicts with stop key")
        _set_config_value_at_path(config, 'hotkey.auto_send_key', '')

    if stop_key == recording_hotkey:
        logger.warning(f"   ✗ Stop key '{stop_key}' conflicts with recording hotkey, resetting to default")
        _set_to_default(config, default_config, 'hotkey.stop_key', stop_key, logger)

    if command_hotkey and command_hotkey == recording_hotkey:
        logger.warning(f"   ✗ Command hotkey disabled: '{command_hotkey}' conflicts with recording hotkey")
        _set_config_value_at_path(config, 'hotkey.command_hotkey', '')


def validate_config(config, default_config, logger):
    _validate_numeric_range(config, default_config, 'audio.max_duration', logger, min_val=0)

    # A device number (the old format) may by now belong to another device
    input_device = _get_config_value_at_path(config, 'audio.input_device')
    if not isinstance(input_device, str):
        _set_to_default(config, default_config, 'audio.input_device', input_device, logger)

    _validate_numeric_range(config, default_config, 'vad.vad_onset_threshold', logger, min_val=0.0, max_val=1.0)
    _validate_numeric_range(config, default_config, 'vad.vad_offset_threshold', logger, min_val=0.0, max_val=1.0)
    _validate_numeric_range(config, default_config, 'vad.vad_min_speech_duration', logger, min_val=0.001, max_val=5.0)
    _validate_numeric_range(config, default_config, 'vad.vad_silence_timeout_seconds', logger, min_val=1.0, max_val=36000.0)

    recording_mode = _get_config_value_at_path(config, 'hotkey.recording_mode')
    if recording_mode not in ('toggle', 'push_to_talk'):
        _set_to_default(config, default_config, 'hotkey.recording_mode', recording_mode, logger)

    stop_key = _get_config_value_at_path(config, 'hotkey.stop_key')
    auto_send_key = _get_config_value_at_path(config, 'hotkey.auto_send_key')
    recording_hotkey = _get_config_value_at_path(config, 'hotkey.recording_hotkey')
    command_hotkey = _get_config_value_at_path(config, 'hotkey.command_hotkey')
    _resolve_hotkey_conflicts(config, default_config, stop_key, auto_send_key, recording_hotkey, command_hotkey, logger)

    return config
