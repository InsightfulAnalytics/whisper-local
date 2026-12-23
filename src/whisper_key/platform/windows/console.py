# console.py (Windows)
# Manages the optional PyApp console window (alloc, font, icon, hide/show,
# minimize polling). Declares explicit 64-bit ctypes handle prototypes so
# HWND/HANDLE/HICON values are never truncated.

import ctypes
import ctypes.wintypes as wintypes
import os
import sys
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

SW_HIDE = 0
SW_RESTORE = 9
STD_OUTPUT_HANDLE = -11
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
ENABLE_PROCESSED_OUTPUT = 0x0001
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

LF_FACESIZE = 32
FF_MODERN = 0x30
FIXED_PITCH = 0x01
TMPF_TRUETYPE = 0x04

_hwnd = None
_active = False


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class CONSOLE_FONT_INFOEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("nFont", wintypes.DWORD),
        ("dwFontSize", COORD),
        ("FontFamily", ctypes.c_uint),
        ("FontWeight", ctypes.c_uint),
        ("FaceName", ctypes.c_wchar * LF_FACESIZE),
    ]


# Explicit 64-bit Win32 prototypes to prevent pointer/handle truncation.
kernel32.GetConsoleWindow.argtypes = []
kernel32.GetConsoleWindow.restype = wintypes.HWND
kernel32.SetConsoleTitleW.argtypes = [wintypes.LPCWSTR]
kernel32.SetConsoleTitleW.restype = wintypes.BOOL
kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetConsoleMode.restype = wintypes.BOOL
kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.SetConsoleMode.restype = wintypes.BOOL
kernel32.SetCurrentConsoleFontEx.argtypes = [
    wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(CONSOLE_FONT_INFOEX)
]
kernel32.SetCurrentConsoleFontEx.restype = wintypes.BOOL
kernel32.AllocConsole.argtypes = []
kernel32.AllocConsole.restype = wintypes.BOOL

user32.SendMessageW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

shell32.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
shell32.ExtractIconW.restype = wintypes.HICON


def _get_hwnd():
    global _hwnd
    if _hwnd is None:
        _hwnd = kernel32.GetConsoleWindow()
    return _hwnd


WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1


def _set_icon():
    hwnd = _get_hwnd()
    exe_path = os.environ.get("PYAPP", "")
    if not hwnd or not exe_path:
        return
    icon_handle = shell32.ExtractIconW(None, exe_path, 0)
    if icon_handle and icon_handle != 1:
        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, icon_handle)
        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, icon_handle)


def _configure_console():
    kernel32.SetConsoleTitleW("Whisper Local")
    _set_icon()

    handle = kernel32.GetStdHandle(STD_OUTPUT_HANDLE & 0xFFFFFFFF)
    if not handle or handle == INVALID_HANDLE_VALUE:
        return

    mode = wintypes.DWORD()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        mode.value |= ENABLE_VIRTUAL_TERMINAL_PROCESSING | ENABLE_PROCESSED_OUTPUT
        kernel32.SetConsoleMode(handle, mode)

    font = CONSOLE_FONT_INFOEX()
    font.cbSize = ctypes.sizeof(CONSOLE_FONT_INFOEX)
    font.dwFontSize.X = 0
    font.dwFontSize.Y = 22
    font.FontFamily = FF_MODERN | FIXED_PITCH | TMPF_TRUETYPE
    font.FontWeight = 400
    font.FaceName = "Cascadia Mono"
    kernel32.SetCurrentConsoleFontEx(handle, False, ctypes.byref(font))


def setup():
    global _hwnd, _active
    if not os.environ.get("PYAPP"):
        return
    if not kernel32.AllocConsole():
        return
    _hwnd = None
    _get_hwnd()
    sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
    sys.stdin = open("CONIN$", "r")
    _configure_console()
    _active = True


def owns_console():
    return _active


def hide():
    hwnd = _get_hwnd()
    if hwnd:
        user32.ShowWindow(hwnd, SW_HIDE)


def show():
    hwnd = _get_hwnd()
    if hwnd:
        # Just restore + foreground. (A stray SW_HIDE here — copy-pasted from
        # hide() — made the console flicker hidden-then-visible every time.)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)


def is_minimized():
    hwnd = _get_hwnd()
    if not hwnd:
        return False
    return bool(user32.IsIconic(hwnd))


def start_minimize_monitor(on_minimize):
    def _poll():
        was_minimized = False
        while True:
            if is_minimized():
                if not was_minimized:
                    on_minimize()
                    was_minimized = True
            else:
                was_minimized = False
            time.sleep(0.2)

    thread = threading.Thread(target=_poll, daemon=True)
    thread.start()


def run_in_terminal(command, title="Whisper Local") -> bool:
    return False
