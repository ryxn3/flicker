"""The Flicker logo in its various forms (window/taskbar icon, tray icon, big logo)."""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from flicker.paths import app_root

ASSETS = app_root() / "assets"
LOGO_SVG = ASSETS / "logo" / "flicker.svg"
ICO = ASSETS / "icons" / "flicker.ico"
PNG_DIR = ASSETS / "icons" / "png"
TRAY_DIR = ASSETS / "icons" / "tray"
APP_ID = "Flicker.Player"        # Windows taskbar identity (groups our windows, not Python's)


def set_app_id(app_id: str = APP_ID) -> None:
    """Give the process its own taskbar identity, so it shows the Flicker icon rather
    than being grouped under python.exe (matters when running from source)."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except (AttributeError, OSError):
            pass


@lru_cache(maxsize=1)
def app_icon():
    """Multi-size application icon (window title bar, taskbar, Alt+Tab)."""
    from PySide6.QtGui import QIcon
    icon = QIcon()
    for png in sorted(PNG_DIR.glob("flicker-*.png")):
        icon.addFile(str(png))
    if icon.isNull() and ICO.is_file():
        icon = QIcon(str(ICO))
    return icon


def taskbar_is_light() -> bool:
    """Windows 10/11 can have a light taskbar; tray icons must contrast with it."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def tray_icon():
    """Monochrome tray icon: black on a light taskbar, white on a dark one."""
    from PySide6.QtGui import QIcon
    colour = "black" if taskbar_is_light() else "white"
    icon = QIcon()
    for png in sorted(TRAY_DIR.glob(f"tray-{colour}-*.png")):
        icon.addFile(str(png))
    return icon if not icon.isNull() else app_icon()


def logo_pixmap(size: int, device_ratio: float = 1.0):
    """The full-colour logo rendered crisply at ``size`` logical pixels."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    px = max(1, round(size * device_ratio))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(str(LOGO_SVG))
    if renderer.isValid():
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p, QRectF(0, 0, px, px))
        p.end()
    pm.setDevicePixelRatio(device_ratio)
    return pm
