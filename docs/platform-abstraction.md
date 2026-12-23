## Structure

```
platform/
├── __init__.py        # sets `IS_MACOS` / `IS_WINDOWS` / `IS_LINUX`; resolves backends lazily
└── {macos,windows,linux}/
    ├── assets/        # platform-specific assets
    └── *.py           # modules (mirrored API)
```

Module Contract:
- Mirrored with identical API (no-ops OK; e.g. `console.run_in_terminal`, `permissions.request_accessibility_permission`)
- Listed in `BACKEND_MODULES` in `__init__.py` - resolved on first use, not at package import
- No-op stubs are valid when a platform doesn't need the functionality
- Private helpers (not part of the mirrored API): `macos/keycodes.py` (virtual key code table shared by `hotkeys.py` and `keyboard.py`), `linux/hyprland.py` (IPC), `linux/glow_shape.py` and `linux/glow_helper.py` (the edge glow's maths and its GTK 4 drawing process)
- Linux (Hyprland): `hotkeys` is a no-op because the compositor owns the keys and drives the app through `control_socket.py`

## Usage

```python
from .platform import keyboard, hotkeys, app, paths, icons  # prefer
from .platform import IS_MACOS, IS_WINDOWS, IS_LINUX  # sparingly
```
