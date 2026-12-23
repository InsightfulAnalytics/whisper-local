import os
import subprocess
import sys
import importlib.resources
import tomllib
from pathlib import Path

class OptionalComponent:
    def __init__(self, component):
        self._component = component
    
    def __getattr__(self, name):
        if self._component and hasattr(self._component, name):
            attr = getattr(self._component, name)
            return attr
        else:
            # Return a no-op function for missing methods/attributes
            return lambda *args, **kwargs: None


def beautify_hotkey(hotkey_string: str) -> str:
    if not hotkey_string:
        return ""

    return hotkey_string.upper()

def parse_hotkey(hotkey_string: str) -> list:
    if not hotkey_string:
        return []
    return [part.strip() for part in hotkey_string.lower().split('+') if part.strip()]

def is_installed_package():
    # Check path segments rather than substring matching so a checkout folder
    # named "my-site-packages" is not misclassified as an installed package.
    parts = Path(__file__).parts
    return 'site-packages' in parts or 'dist-packages' in parts

def get_user_app_data_path():
    # On Linux CI / unsupported platforms, .platform doesn't ship a `paths`
    # module. Fall back to ~/.whisperkey so tests and tools that just need a
    # directory keep working — actual app functionality is Windows/macOS only.
    try:
        from .platform import paths
        whisperkey_dir = paths.get_app_data_path()
    except ImportError:
        whisperkey_dir = Path.home() / ".whisperkey"
    whisperkey_dir.mkdir(parents=True, exist_ok=True)
    return str(whisperkey_dir)

def open_file(path):
    # Best-effort on Linux: log only, don't crash. Real Windows/macOS path goes
    # through the platform module's xdg-open / explorer.exe wrapper.
    try:
        from .platform import paths
        paths.open_file(path)
    except ImportError:
        import logging
        logging.getLogger(__name__).warning(f"open_file('{path}'): unsupported platform")

def resolve_asset_path(relative_path: str) -> str:
    if not relative_path or os.path.isabs(relative_path):
        return relative_path

    if is_installed_package():
        files = importlib.resources.files("whisper_key")
        return str(files / relative_path)

    return str(Path(__file__).parent / relative_path)

# Windows only gives stdout the UTF-8 treatment when it is attached to a real
# console. Redirect it to a pipe or a file - CI logs, `wl --doctor > out.txt`, a
# launcher that captures output - and Python falls back to the legacy ANSI
# codepage (cp1252), which cannot represent the status glyphs this app prints
# (the warning sign, arrows, check marks). The first such print then raises
# UnicodeEncodeError and kills the run mid-message, far from the real cause.
#
# Force both streams to UTF-8 and let unrepresentable characters degrade to a
# placeholder rather than terminate the process. Called from the package
# __init__ so it applies to every entry point, not just main().
def ensure_utf8_console():
    for stream in (sys.stdout, sys.stderr):
        # A stream swapped out for StringIO or a GUI shim has no reconfigure().
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding='utf-8', errors='replace')
        except (OSError, ValueError):
            pass  # detached or closed: there is nothing to print to anyway


def setup_portaudio_path():
    # Called first in main.py - platform module imports break WASAPI
    if sys.platform != 'win32':
        return
    assets_dir = Path(resolve_asset_path('platform/windows/assets'))
    if assets_dir.exists():
        os.environ['PATH'] = str(assets_dir) + os.pathsep + os.environ.get('PATH', '')

def restart_or_exit(message_restart, message_exit):
    pyapp_exe = os.environ.get('PYAPP', '')
    if os.path.isfile(pyapp_exe):
        print(message_restart)
        popen_kwargs = {}
        if sys.platform == 'win32':
            popen_kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
        subprocess.Popen([pyapp_exe], **popen_kwargs)
    else:
        print(message_exit)
    sys.exit(0)


# The command that runs one of the app's modules in a new Python process. -P
# keeps the working directory off sys.path: plain `python -m` searches the
# folder the app was started from first, so a file planted there (a json.py,
# say) would stand in for one of the child's imports.
def python_module_command(module: str, *args: str) -> list:
    return [sys.executable, '-P', '-m', module, *args]


# The command that starts another copy of the app with this copy's flags. It runs
# the module, not argv[0]: the Windows launcher reports argv[0] without its .exe,
# so that path does not exist.
def app_relaunch_command() -> list:
    return python_module_command('whisper_key.main', *sys.argv[1:])


def get_version():
    if is_installed_package():
        import importlib.metadata
        return importlib.metadata.version("whisper-local")

    pyproject_path = Path(__file__).parent.parent.parent / "pyproject.toml"
    with open(pyproject_path, 'rb') as f:
        data = tomllib.load(f)
        return f"{data['project']['version']}-dev"