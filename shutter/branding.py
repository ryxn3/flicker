"""The Shutter logo (an amber camera aperture) as window/taskbar/tray icons."""
from __future__ import annotations

from functools import lru_cache

from flicker.paths import app_root

ASSETS = app_root() / "assets" / "shutter"
LOGO_SVG = ASSETS / "shutter.svg"
ICO = ASSETS / "shutter.ico"
APP_ID = "Shutter.Photos"   # own taskbar identity, separate from Flicker's


@lru_cache(maxsize=1)
def app_icon():
    from PySide6.QtGui import QIcon
    icon = QIcon()
    for png in sorted(ASSETS.glob("shutter-*.png")):
        icon.addFile(str(png))
    if icon.isNull() and ICO.is_file():
        icon = QIcon(str(ICO))
    if icon.isNull() and LOGO_SVG.is_file():
        icon = QIcon(str(LOGO_SVG))
    return icon


def icon_path() -> str:
    """Icon for the "Shutter" entry in Explorer's right-click menu."""
    return str(ICO) if ICO.is_file() else ""
