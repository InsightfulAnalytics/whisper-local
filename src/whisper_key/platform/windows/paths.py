# paths.py (Windows)
# Resolves the per-user app data directory and opens files with the shell.

import os
from pathlib import Path


def get_app_data_path():
    appdata = os.environ.get('APPDATA')
    base = Path(appdata) if appdata else Path.home() / 'AppData' / 'Roaming'
    return base / 'whisperkey'


def open_file(path):
    os.startfile(path)
