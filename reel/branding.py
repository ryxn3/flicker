"""The Reel logo (an amber film reel) as window/taskbar/tray icons."""
from __future__ import annotations

from functools import lru_cache

from flicker.paths import app_root

ASSETS = app_root() / "assets" / "reel"
LOGO_SVG = ASSETS / "reel.svg"
ICO = ASSETS / "reel.ico"
APP_ID = "Flicker.Reel"     # own taskbar identity, separate from Flicker's player


@lru_cache(maxsize=1)
def app_icon():
    from PySide6.QtGui import QIcon
    icon = QIcon()
    for png in sorted(ASSETS.glob("reel-*.png")):
        icon.addFile(str(png))
    if icon.isNull() and ICO.is_file():
        icon = QIcon(str(ICO))
    if icon.isNull() and LOGO_SVG.is_file():
        icon = QIcon(str(LOGO_SVG))
    return icon
