# permissions.py (Windows)
# Mirrored no-op: Windows needs no accessibility permission prompt to inject
# the paste chord.


def check_accessibility_permission() -> bool:
    return True


def request_accessibility_permission():
    pass


def handle_missing_permission(config_manager) -> bool:
    return True
