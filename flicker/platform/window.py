"""Always-on-top and borderless without recreating the window.

Qt implements these by changing window flags, which destroys and recreates the native
window - and with it the surface mpv renders into. On Windows we instead flip the
window styles in place with the Win32 API; elsewhere we fall back to Qt flags.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

_WIN = sys.platform == "win32"
if _WIN:
    import ctypes
    _u32 = ctypes.windll.user32
    _u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    _u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_uint]

GWL_STYLE = -16
WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00080000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_FRAMECHANGED, SWP_NOACTIVATE = 1, 2, 4, 0x20, 0x10
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2


def set_topmost(w: QWidget, on: bool) -> None:
    if _WIN:
        _u32.SetWindowPos(int(w.winId()), HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0,
                          SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    else:
        w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        w.show()


def set_borderless(w: QWidget, on: bool) -> None:
    if _WIN:
        hwnd = int(w.winId())
        style = _u32.GetWindowLongPtrW(hwnd, GWL_STYLE)
        frame = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
        style = (style & ~frame) if on else (style | frame)
        _u32.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
        _u32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                          SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
    else:
        w.setWindowFlag(Qt.WindowType.FramelessWindowHint, on)
        w.show()
