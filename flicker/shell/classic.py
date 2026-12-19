"""Classic Windows context menu (Win10, and Win11 "Show more options") via the registry.

Everything is written under HKEY_CURRENT_USER, so no admin rights are needed.

Layout::

    HKCU\\Software\\Classes\\
      Flicker.Menu.video\\shell\\00play\\command        <- menu defined once per kind
                          \\shell\\01convert (SubCommands="")\\shell\\00to-mp4\\command
      SystemFileAssociations\\.mp4\\shell\\Flicker        <- one small key per extension
          MUIVerb = Flicker
          ExtendedSubCommandsKey = Flicker.Menu.video  (cascades to the menu above)

The extensions we touched are recorded in HKCU\\Software\\Flicker so removal is exact
even if a later version supports different extensions.
"""
from __future__ import annotations

import subprocess
import sys

from flicker.shell.menu import KIND_EXTS, MenuItem, classic_menu, helper_command, icon_path

if sys.platform == "win32":
    import winreg

CLASSES = r"Software\Classes"
STATE_KEY = r"Software\Flicker"
MENU_KEY = "Flicker.Menu.{kind}"
ECF_SEPARATORBEFORE = 0x20


def _delete_tree(root, path: str) -> None:
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    child = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(root, f"{path}\\{child}")
        winreg.DeleteKey(root, path)
    except FileNotFoundError:
        pass


def _delete_if_empty(root, path: str) -> None:
    """Remove a key only if it has no subkeys and no values (never touches others' data)."""
    try:
        with winreg.OpenKey(root, path) as k:
            subkeys, values, _ = winreg.QueryInfoKey(k)
        if subkeys == 0 and values == 0:
            winreg.DeleteKey(root, path)
    except OSError:
        pass


def _write_items(base: str, items: list[MenuItem], command: str) -> None:
    for n, item in enumerate(items):
        path = f"{base}\\shell\\{n:02d}{item.id}"   # numeric prefix keeps menu order
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
            winreg.SetValueEx(k, "MUIVerb", 0, winreg.REG_SZ, item.label)
            if item.separator_before:
                winreg.SetValueEx(k, "CommandFlags", 0, winreg.REG_DWORD, ECF_SEPARATORBEFORE)
            if item.children:
                winreg.SetValueEx(k, "SubCommands", 0, winreg.REG_SZ, "")
        if item.children:
            _write_items(path, item.children, command)
        else:
            args = subprocess.list2cmdline(list(item.args))
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + r"\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'{command} {args} "%1"')


def install() -> None:
    uninstall()  # start clean so removed items/extensions don't linger
    command = subprocess.list2cmdline(helper_command())
    icon = icon_path()
    exts: list[str] = []
    for kind, kind_exts in KIND_EXTS.items():
        sub = classic_menu(kind)
        if not sub:
            continue
        menu_path = f"{CLASSES}\\{MENU_KEY.format(kind=kind)}"
        _write_items(menu_path, sub.children, command)
        for ext in sorted(kind_exts):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                                  f"{CLASSES}\\SystemFileAssociations\\{ext}\\shell\\Flicker") as k:
                winreg.SetValueEx(k, "MUIVerb", 0, winreg.REG_SZ, "Flicker")
                winreg.SetValueEx(k, "ExtendedSubCommandsKey", 0, winreg.REG_SZ,
                                  MENU_KEY.format(kind=kind))
                # "Player" lifts the 15-file limit; the helper merges the launches.
                winreg.SetValueEx(k, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
                if icon:
                    winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icon)
            exts.append(ext)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
        winreg.SetValueEx(k, "ShellExtensions", 0, winreg.REG_MULTI_SZ, exts)
    _notify_shell()


def uninstall() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
            exts = winreg.QueryValueEx(k, "ShellExtensions")[0]
    except OSError:
        exts = []
    for ext in set(exts) | {e for es in KIND_EXTS.values() for e in es}:
        base = f"{CLASSES}\\SystemFileAssociations\\{ext}"
        _delete_tree(winreg.HKEY_CURRENT_USER, base + r"\shell\Flicker")
        _delete_if_empty(winreg.HKEY_CURRENT_USER, base + r"\shell")
        _delete_if_empty(winreg.HKEY_CURRENT_USER, base)
    for kind in (*KIND_EXTS, "image"):  # "image": photos moved to Shutter; clean old installs
        _delete_tree(winreg.HKEY_CURRENT_USER, f"{CLASSES}\\{MENU_KEY.format(kind=kind)}")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STATE_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "ShellExtensions")
    except OSError:
        pass
    _delete_if_empty(winreg.HKEY_CURRENT_USER, STATE_KEY)
    _notify_shell()


def is_installed() -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                       f"{CLASSES}\\{MENU_KEY.format(kind='video')}").Close()
        return True
    except OSError:
        return False


def _notify_shell() -> None:
    """Tell Explorer that associations changed so it drops its cached menus."""
    import ctypes
    SHCNE_ASSOCCHANGED, SHCNF_IDLIST = 0x08000000, 0
    ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
