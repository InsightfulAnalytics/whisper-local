from global_hotkeys import register_hotkeys, start_checking_hotkeys, stop_checking_hotkeys

# global-hotkeys library expects: 'control + window + shift' format
KEY_MAP = {
    'ctrl': 'control',
    'win': 'window',
    'windows': 'window',
    'cmd': 'window',
    'super': 'window',
    'esc': 'escape',
}

# Right Alt never arrives alone: Windows also reports generic Alt, and on layouts
# where it is AltGr (US-International, most European ones) a Left Ctrl as well.
# The library rejects a hotkey while an unlisted modifier is down, so "right_alt"
# is registered once per form and works whichever layout the active window uses.
RIGHT_ALT_FORMS = ('alt+right_menu', 'ctrl+alt+right_menu')

def _expand_right_alt(hotkey_str: str) -> list:
    keys = [k.strip() for k in hotkey_str.lower().split('+')]
    if 'right_alt' not in keys:
        return [hotkey_str]
    other_keys = [k for k in keys if k != 'right_alt']
    return ['+'.join(other_keys + [form]) for form in RIGHT_ALT_FORMS]

def _normalize_hotkey(hotkey_str: str) -> str:
    keys = hotkey_str.lower().split('+')
    converted = [KEY_MAP.get(k.strip(), k.strip()) for k in keys]
    return ' + '.join(converted)

def register(bindings: list):
    normalized = []
    for binding in bindings:
        for hotkey_str in _expand_right_alt(binding[0]):
            normalized.append([_normalize_hotkey(hotkey_str)] + binding[1:])
    register_hotkeys(normalized)

def start():
    start_checking_hotkeys()

def stop():
    stop_checking_hotkeys()
