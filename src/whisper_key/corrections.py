# corrections.py
# Persistence for post-transcription corrections (postprocess.replacements) —
# the backing store for the history window's one-click "Fix this everywhere...".
# Writes user_settings.yaml directly (same pattern as dictionary.py) so callers
# don't need a live ConfigManager; the running app hot-reloads the postprocess
# section on file change, so a correction takes effect on the next dictation.

import logging
from pathlib import Path
from typing import List

from ruamel.yaml import YAML

from .safe_io import atomic_write_yaml, file_lock
from .utils import get_user_app_data_path

logger = logging.getLogger(__name__)
USER_SETTINGS = "user_settings.yaml"


def _settings_path() -> Path:
    return Path(get_user_app_data_path()) / USER_SETTINGS


# Read the current correction list from user_settings.yaml (empty if unset).
def list_replacements() -> List[dict]:
    path = _settings_path()
    if not path.exists():
        return []
    try:
        with open(path, encoding='utf-8') as f:
            data = YAML().load(f) or {}
        items = (data.get('postprocess') or {}).get('replacements') or []
        return [dict(i) for i in items if isinstance(i, dict)]
    except Exception as e:
        logger.warning(f"Could not read replacements: {e}")
        return []


# Append a correction (from_text -> to_text). Returns False for empty input, a
# no-op fix (from == to), or an existing identical rule; True once persisted.
def add_replacement(from_text: str, to_text: str,
                    whole_word: bool = True, case_sensitive: bool = False) -> bool:
    from_text = (from_text or '').strip()
    to_text = (to_text or '')
    if not from_text or from_text == to_text:
        return False

    path = _settings_path()
    yaml = YAML()
    yaml.preserve_quotes = True
    with file_lock(path):
        if path.exists():
            with open(path, encoding='utf-8') as f:
                data = yaml.load(f)
            if data is None:
                data = {}
        else:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(f"{path} does not contain a YAML mapping")

        postprocess = data.get('postprocess')
        if not isinstance(postprocess, dict):
            postprocess = {}
            data['postprocess'] = postprocess
        raw_items = postprocess.get('replacements')
        current = list(raw_items) if isinstance(raw_items, list) else []

        # Skip an exact duplicate, but allow updating target/flags for an
        # existing "from" by replacing that entry rather than stacking a second.
        # Match "from" case-insensitively (default matching mode).
        want_whole = bool(whole_word)
        want_case = bool(case_sensitive)
        for existing in current:
            if isinstance(existing, dict) and str(existing.get('from', '')).lower() == from_text.lower():
                existing_whole = bool(existing.get('whole_word', True))
                existing_case = bool(existing.get('case_sensitive', False))
                if (str(existing.get('to', '')) == to_text
                        and existing_whole == want_whole
                        and existing_case == want_case):
                    return False
                existing['from'] = from_text
                existing['to'] = to_text
                if want_whole:
                    existing.pop('whole_word', None)
                else:
                    existing['whole_word'] = False
                if want_case:
                    existing['case_sensitive'] = True
                else:
                    existing.pop('case_sensitive', None)
                postprocess['replacements'] = current
                _write(path, yaml, data)
                return True

        entry = {'from': from_text, 'to': to_text}
        if not want_whole:
            entry['whole_word'] = False
        if want_case:
            entry['case_sensitive'] = True
        current.append(entry)
        postprocess['replacements'] = current
        _write(path, yaml, data)
    return True


# Caller must hold file_lock(path).
def _write(path: Path, yaml: YAML, data: dict):
    atomic_write_yaml(path, data, yaml_instance=yaml, lock=False)
    logger.info("Saved a post-transcription correction to user_settings.yaml")
