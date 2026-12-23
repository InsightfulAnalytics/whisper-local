# setup_wizard.py
# Interactive CLI setup wizard for choosing initial Whisper model, recording
# mode, and microphone, then atomically merging overrides into user_settings.yaml.

import os
import platform
import shutil
import sys
from pathlib import Path

from ruamel.yaml import YAML

from .safe_io import locked_update_yaml
from .utils import get_user_app_data_path

GREEN = "\033[32m"
DIM = "\033[2m"
BOLD = "\033[1m"
CYAN = "\033[36m"
RESET = "\033[0m"

DEFAULT_MODELS = [
    ("tiny", "Tiny (75MB, fast, basic accuracy)", "any CPU"),
    ("base", "Base (140MB, good balance)", "modern CPU"),
    ("small", "Small (460MB, great accuracy)", "8+ cores or GPU"),
    ("medium", "Medium (1.5GB, very accurate)", "GPU recommended"),
    ("large-v3-turbo", "Large v3 Turbo (1.5GB, best accuracy + fast)", "GPU strongly recommended"),
]


def run_wizard() -> int:
    print(f"\n{BOLD}{CYAN}Whisper Local — Setup Wizard{RESET}")
    print(f"{DIM}Press Ctrl+C any time to abort. Nothing is saved until the final step.{RESET}\n")

    overrides = {}

    try:
        overrides.setdefault('whisper', {})['model'] = _ask_model()
        overrides.setdefault('hotkey', {})['recording_mode'] = _ask_mode()
        mic_name = _ask_mic()
        if mic_name is not None:
            overrides.setdefault('audio', {})['input_device'] = mic_name

        print(f"\n{BOLD}Summary{RESET}")
        print(f"  model:          {overrides['whisper']['model']}")
        print(f"  recording_mode: {overrides['hotkey']['recording_mode']}")
        if 'input_device' in overrides.get('audio', {}):
            print(f"  input_device:   {overrides['audio']['input_device']}")
        print()

        confirm = input(f"Write to user_settings.yaml? [Y/n] ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\nAborted; no changes made.")
        return 1

    if confirm in ('n', 'no'):
        print("Aborted; no changes made.")
        return 0

    _merge_into_user_settings(overrides)
    print(f"\n{GREEN}✓ Settings written.{RESET}  Restart whisper-local to pick them up.\n")
    return 0


def _ask_model() -> str:
    print(f"{BOLD}1. Which Whisper model?{RESET}")
    suggestion = _recommend_model()
    for i, (key, label, hint) in enumerate(DEFAULT_MODELS, 1):
        marker = f" {GREEN}← recommended for your hardware{RESET}" if key == suggestion else ""
        print(f"  {i}. {label}  {DIM}({hint}){RESET}{marker}")
    choice = input(f"\nChoose 1-{len(DEFAULT_MODELS)} [default: recommended]: ").strip()
    if not choice:
        return suggestion
    try:
        idx = int(choice) - 1
        if 0 <= idx < len(DEFAULT_MODELS):
            return DEFAULT_MODELS[idx][0]
    except ValueError:
        pass
    print(f"{DIM}Invalid choice '{choice}', using recommended ({suggestion}).{RESET}")
    return suggestion


def _ask_mode() -> str:
    print(f"\n{BOLD}2. Recording mode?{RESET}")
    print("  1. toggle        Press hotkey to start, press again (or stop key) to stop")
    print("  2. push_to_talk  Hold hotkey to record, release to stop (recommended)")
    choice = input("\nChoose 1 or 2 [default: 2]: ").strip()
    if choice in ('', '2'):
        return 'push_to_talk'
    if choice == '1':
        return 'toggle'
    print(f"{DIM}Invalid choice '{choice}', using push_to_talk.{RESET}")
    return 'push_to_talk'


# Returns the chosen microphone's name ("default" for the system default), or
# None when there is nothing to choose from.
def _ask_mic():
    try:
        import sounddevice as sd
    except ImportError:
        return None

    print(f"\n{BOLD}3. Which microphone?{RESET}")
    devices = []
    try:
        # Windows lists each microphone once per host API, and MME cuts names
        # short. The app uses WASAPI there, so only WASAPI names would match.
        hosts = [host['name'] for host in sd.query_hostapis()]
        for d in sd.query_devices():
            if d.get('max_input_channels', 0) > 0:
                if platform.system() != 'Windows' or 'WASAPI' in hosts[d['hostapi']]:
                    devices.append(d['name'])
    except Exception:
        return None

    if not devices:
        print(f"{DIM}(No input devices found, skipping){RESET}")
        return None

    try:
        default = sd.query_devices(kind='input')
        default_name = default.get('name', '')
    except Exception:
        default_name = ''

    displayed = devices[:12]
    print(f"  0. system default  {DIM}({default_name}){RESET}")
    for i, name in enumerate(displayed, 1):
        print(f"  {i}. {name}")

    choice = input(f"\nChoose 0-{len(displayed)} [default: 0]: ").strip()
    if not choice or choice == '0':
        return 'default'
    try:
        idx = int(choice) - 1
        if 0 <= idx < len(displayed):
            return displayed[idx]
    except ValueError:
        pass
    print(f"{DIM}Invalid choice '{choice}', using system default.{RESET}")
    return 'default'


def _recommend_model() -> str:
    cores = os.cpu_count() or 4
    has_gpu = _detect_gpu()
    if has_gpu:
        return 'large-v3-turbo'
    if cores >= 8:
        return 'small'
    if cores >= 4:
        return 'base'
    return 'tiny'


def _detect_gpu() -> bool:
    if platform.system() != 'Windows':
        return False
    if shutil.which('nvidia-smi'):
        return True
    return False


def _merge_into_user_settings(overrides: dict):
    user_path = Path(get_user_app_data_path()) / 'user_settings.yaml'

    def _mutate(existing):
        if not isinstance(existing, dict):
            existing = {}
        for section, values in overrides.items():
            if not isinstance(existing.get(section), dict):
                existing[section] = {}
            existing[section].update(values)
        return existing

    locked_update_yaml(user_path, _mutate)
