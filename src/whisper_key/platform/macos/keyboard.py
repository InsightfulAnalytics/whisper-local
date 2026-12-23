# keyboard.py (macOS)
# Synthesises keys, hotkeys, and media play/pause events through Quartz
# CGEvent / AppKit NSSystemDefined events.

import logging
import time

from .keycodes import KEY_CODES

logger = logging.getLogger(__name__)

_delay = 0.0
MODIFIER_FLAGS = {}

# NX media key type constants from IOKit hidsystem/ev_keymap.h.
_NX_SYSDEFINED = 14
_NX_SUBTYPE_AUX_CONTROL_BUTTONS = 8
_MEDIA_KEY_TYPES = {
    'media_play_pause': 16,
    'media_next': 17,
    'media_prev': 18,
}

try:
    from Quartz import (
        CGEventCreateKeyboardEvent,
        CGEventPost,
        CGEventSetFlags,
        kCGHIDEventTap,
        kCGEventFlagMaskCommand,
        kCGEventFlagMaskControl,
        kCGEventFlagMaskShift,
        kCGEventFlagMaskAlternate,
    )
    _quartz_available = True
    MODIFIER_FLAGS = {
        'cmd': kCGEventFlagMaskCommand,
        'command': kCGEventFlagMaskCommand,
        'ctrl': kCGEventFlagMaskControl,
        'control': kCGEventFlagMaskControl,
        'lctrl': kCGEventFlagMaskControl,
        'rctrl': kCGEventFlagMaskControl,
        'shift': kCGEventFlagMaskShift,
        'lshift': kCGEventFlagMaskShift,
        'rshift': kCGEventFlagMaskShift,
        'option': kCGEventFlagMaskAlternate,
        'alt': kCGEventFlagMaskAlternate,
        'lalt': kCGEventFlagMaskAlternate,
        'ralt': kCGEventFlagMaskAlternate,
    }
except ImportError:
    _quartz_available = False
    logger.warning("Quartz not available - keyboard simulation disabled")


def validate_delivery_method(method: str) -> str:
    if method == "type":
        print("   ✗ delivery_method 'type' is not supported on macOS, using 'paste'")
        return "paste"
    return method


def set_delay(delay: float):
    global _delay
    _delay = delay
    logger.debug(f"Keyboard delay set to {delay}s")


# Posts a macOS hardware media key press and release via NSSystemDefined.
def _send_media_key(key_type: int):
    try:
        from AppKit import NSEvent
    except ImportError:
        logger.warning("AppKit not available - media key simulation disabled")
        return

    for is_down in (True, False):
        flags = 0xA00 if is_down else 0xB00
        data1 = (key_type << 16) | flags
        ns_event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            _NX_SYSDEFINED,
            (0, 0),
            flags,
            0,
            0,
            0,
            _NX_SUBTYPE_AUX_CONTROL_BUTTONS,
            data1,
            -1,
        )
        if ns_event is not None:
            CGEventPost(kCGHIDEventTap, ns_event.CGEvent())
        if is_down and _delay > 0:
            time.sleep(_delay)


def send_key(key: str):
    if not _quartz_available:
        logger.warning("Cannot send key - Quartz not available")
        return

    key_lower = key.lower()
    if key_lower in _MEDIA_KEY_TYPES:
        logger.debug(f"Sending media key: {key}")
        _send_media_key(_MEDIA_KEY_TYPES[key_lower])
        return

    key_code = KEY_CODES.get(key_lower)
    if key_code is None:
        logger.error(f"Unknown key: {key}")
        return

    logger.debug(f"Sending key: {key} (code: {hex(key_code)})")

    event = CGEventCreateKeyboardEvent(None, key_code, True)
    CGEventSetFlags(event, 0)
    CGEventPost(kCGHIDEventTap, event)

    if _delay > 0:
        time.sleep(_delay)

    event = CGEventCreateKeyboardEvent(None, key_code, False)
    CGEventSetFlags(event, 0)
    CGEventPost(kCGHIDEventTap, event)


def send_hotkey(*keys: str):
    if not _quartz_available:
        logger.warning("Cannot send hotkey - Quartz not available")
        return

    modifiers = [k for k in keys if k.lower() in MODIFIER_FLAGS]
    regular_keys = [k for k in keys if k.lower() not in MODIFIER_FLAGS]

    flags = 0
    for mod in modifiers:
        flags |= MODIFIER_FLAGS[mod.lower()]

    logger.debug(f"Sending hotkey: {'+'.join(keys)} (modifiers: {modifiers}, keys: {regular_keys})")

    for key in regular_keys:
        key_code = KEY_CODES.get(key.lower())
        if key_code is None:
            logger.error(f"Unknown key in hotkey: {key}")
            continue

        event = CGEventCreateKeyboardEvent(None, key_code, True)
        CGEventSetFlags(event, flags)
        CGEventPost(kCGHIDEventTap, event)

        if _delay > 0:
            time.sleep(_delay)

        event = CGEventCreateKeyboardEvent(None, key_code, False)
        CGEventSetFlags(event, flags)
        CGEventPost(kCGHIDEventTap, event)


def type_text(text: str):
    pass  # SendInput method not used in macOS
