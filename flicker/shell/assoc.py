"""Windows "Open with" integration, per user (HKCU, no admin).

Flicker *offers* itself for media files; it never takes over your default player:
  * Applications\\<exe>             with SupportedTypes -> listed in "Open with"
  * Flicker.Media ProgID + <ext>\\OpenWithProgids     -> listed for each extension
  * RegisteredApplications + Capabilities           -> shows in Settings > Default apps,
                                                       where *you* can choose Flicker

Everything written is recorded under HKCU\\Software\\Flicker so removal is exact.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from flicker.shell.classic import _delete_if_empty, _delete_tree, _notify_shell
from flicker.tools.formats import AUDIO_EXTS, VIDEO_EXTS

if sys.platform == "win32":
    import winreg

PROGID = "Flicker.Media"
CAPS = r"Software\Flicker\Capabilities"
PLAYLIST_EXTS = {".m3u", ".m3u8", ".pls", ".xspf"}


def player_exe() -> list[str]:
    """Command that starts the player (frozen: Flicker.exe; source: the venv's
    flicker-player.exe GUI launcher)."""
    exe = Path(sys.executable)
    for p in (exe.with_name("Flicker.exe"), exe.with_name("flicker-player.exe")):
        if p.is_file():
            return [str(p)]
    pyw = exe.with_name("pythonw.exe")
    return [str(pyw if pyw.is_file() else exe), "-m", "flicker"]


def extensions() -> list[str]:
    return sorted(VIDEO_EXTS | AUDIO_EXTS | PLAYLIST_EXTS)


def install(classes: str = r"Software\Classes", root: str = r"Software") -> None:
    from flicker.branding import ICO
    cmd = player_exe()
    command = subprocess.list2cmdline(cmd) + ' "%1"'
    icon = str(ICO) if ICO.is_file() else cmd[0]
    app_key = f"{classes}\\Applications\\{Path(cmd[0]).name}"
    H = winreg.HKEY_CURRENT_USER

    def put(path: str, values: dict[str, str]) -> None:
        with winreg.CreateKey(H, path) as k:
            for name, value in values.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    put(f"{classes}\\{PROGID}", {"": "Media file (Flicker)", "FriendlyTypeName": "Media file"})
    put(f"{classes}\\{PROGID}\\DefaultIcon", {"": icon})
    put(f"{classes}\\{PROGID}\\shell\\open", {"FriendlyAppName": "Flicker"})
    put(f"{classes}\\{PROGID}\\shell\\open\\command", {"": command})
    put(app_key, {"FriendlyAppName": "Flicker"})
    put(f"{app_key}\\shell\\open\\command", {"": command})
    put(f"{app_key}\\SupportedTypes", {ext: "" for ext in extensions()})
    for ext in extensions():
        put(f"{classes}\\{ext}\\OpenWithProgids", {PROGID: ""})
    caps = f"{root}\\Flicker\\Capabilities"
    put(caps, {"ApplicationName": "Flicker",
               "ApplicationDescription": "A fast, simple media player and media toolbox.",
               "ApplicationIcon": icon})
    put(f"{caps}\\FileAssociations", {ext: PROGID for ext in extensions()})
    put(f"{root}\\RegisteredApplications", {"Flicker": caps})
    put(f"{root}\\Flicker", {"OpenWithApp": app_key})
    _notify_shell()


def uninstall(classes: str = r"Software\Classes", root: str = r"Software") -> None:
    H = winreg.HKEY_CURRENT_USER
    app_key = None
    try:
        with winreg.OpenKey(H, f"{root}\\Flicker") as k:
            app_key = winreg.QueryValueEx(k, "OpenWithApp")[0]
    except OSError:
        pass
    for ext in extensions():
        try:
            with winreg.OpenKey(H, f"{classes}\\{ext}\\OpenWithProgids", 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, PROGID)
        except OSError:
            pass
        _delete_if_empty(H, f"{classes}\\{ext}\\OpenWithProgids")
        _delete_if_empty(H, f"{classes}\\{ext}")
    _delete_tree(H, f"{classes}\\{PROGID}")
    for key in {app_key, f"{classes}\\Applications\\{Path(player_exe()[0]).name}"}:
        if key:
            _delete_tree(H, key)
    _delete_tree(H, f"{root}\\Flicker\\Capabilities")
    try:
        with winreg.OpenKey(H, f"{root}\\RegisteredApplications", 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "Flicker")
    except OSError:
        pass
    try:
        with winreg.OpenKey(H, f"{root}\\Flicker", 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "OpenWithApp")
    except OSError:
        pass
    _delete_if_empty(H, f"{root}\\Flicker")
    _notify_shell()


def is_installed(classes: str = r"Software\Classes") -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{classes}\\{PROGID}").Close()
        return True
    except OSError:
        return False
