"""Shutter's right-click menu for photos, rendered to the classic (registry) menu and to
the Windows 11 menu (FlickerShell.dll's second handler reads ``shuttermenu.txt``).

Each leaf runs ``shutter <action> [arg] <files...>``.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from flicker.paths import app_root
from flicker.shell.menu import CLASSIC_LIMIT, MenuItem, count
from flicker.tools.exif import OP_LABELS
from flicker.tools.formats import IMAGE, IMAGE_EXTS, targets_for
from shutter.branding import icon_path

IMG = frozenset({IMAGE})
CLASSIC_FAVORITES = ("png", "jpg", "webp", "avif", "ico")

if sys.platform == "win32":
    import winreg

CLASSES = r"Software\Classes"
STATE_KEY = r"Software\Shutter"
MENU_KEY = "Shutter.Menu"


def build_menu(classic: bool = False) -> MenuItem:
    targets = [t for t in targets_for(IMAGE) if not classic or t.key in CLASSIC_FAVORITES]
    convert = [MenuItem(f"to-{t.key}", t.label, IMG, ("convert", t.key)) for t in targets]
    if classic:
        # Windows caps classic cascades at 16 entries: one rotate entry instead of five.
        rotate = MenuItem("rot-rotate-right", "Rotate 90° right", IMG, ("rotate", "rotate-right"))
    else:
        rotate = MenuItem("rotate", "Rotate / flip", IMG, children=[
            MenuItem(f"rot-{op}", label, IMG, ("rotate", op)) for op, label in OP_LABELS.items()])
    return MenuItem("shutter", "Shutter", IMG, children=[
        MenuItem("view", "Open with Shutter", IMG, ("view",)),
        MenuItem("edit", "Edit photo...", IMG, ("edit",)),
        MenuItem("convert", "Convert to", IMG, children=convert, separator_before=True),
        MenuItem("resize", "Resize...", IMG, ("resize",)),
        rotate,
        MenuItem("upscale", "Upscale (AI)...", IMG, ("upscale",)),
        *([] if classic else [
            MenuItem("remove-background", "Remove background (AI)", IMG, ("remove-background",)),
            MenuItem("restore", "Restore old / blurry photo (AI)...", IMG, ("restore",)),
            MenuItem("duplicates", "Find duplicates in this folder...", IMG, ("duplicates",)),
        ]),
        MenuItem("edit-info", "Edit photo info...", IMG, ("edit-info",), separator_before=True),
        MenuItem("remove-location", "Remove location", IMG, ("remove-location",)),
        MenuItem("privacy-clean", "Privacy clean (location + camera)", IMG, ("privacy-clean",)),
        MenuItem("strip", "Remove all metadata", IMG, ("strip",)),
        MenuItem("slideshow", "Make slideshow video...", IMG, ("slideshow",),
                 separator_before=True),
    ])


def classic_menu() -> MenuItem:
    menu = build_menu(classic=True)
    assert count(menu) <= CLASSIC_LIMIT, "Shutter's classic menu is over Windows' limit"
    return menu


def shutter_command() -> list[str]:
    """How to launch Shutter: ``Shutter.exe`` in an installed build, else the venv's
    ``shutter`` GUI launcher, else ``pythonw -m shutter`` (running from source)."""
    root = app_root()
    if (root / "Shutter.exe").is_file():
        return [str(root / "Shutter.exe")]
    for exe in (Path(sys.executable).with_name("shutter.exe"),
                Path(sys.prefix) / "Scripts" / "shutter.exe"):
        if exe.is_file():
            return [str(exe)]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.is_file() else sys.executable), "-m", "shutter"]


# --------------------------------------------------------------------------- Windows 11
def write_menu_file(path: Path | None = None) -> Path:
    """Menu for FlickerShell.dll's Shutter handler (same format as Flicker's shellmenu.txt).
    Lives in Flicker's config folder, next to Flicker's, so one DLL finds both."""
    from flicker.paths import config_dir as flicker_config
    path = path or (flicker_config() / "shuttermenu.txt")
    lines = ["exe\t" + subprocess.list2cmdline(shutter_command()), "icon\t" + icon_path(),
             "ext\ti\t" + " ".join(sorted(IMAGE_EXTS))]

    def emit(item: MenuItem, depth: int) -> None:
        lines.append("\t".join(["item", str(depth), "i", "s" if item.separator_before else "-",
                                item.label, " ".join(item.args)]))
        for c in item.children:
            emit(c, depth + 1)

    emit(build_menu(), 0)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", "utf-8")
    tmp.replace(path)  # atomic: Explorer may be reading it right now
    return path


# --------------------------------------------------------------------------- classic menu
def install() -> None:
    """Classic menu (Windows 10, Windows 11 "Show more options"), per user, no admin."""
    from flicker.shell.classic import _notify_shell, _write_items
    uninstall()
    command = subprocess.list2cmdline(shutter_command())
    _write_items(f"{CLASSES}\\{MENU_KEY}", classic_menu().children, command)
    icon = icon_path()
    exts = sorted(IMAGE_EXTS)
    for ext in exts:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              f"{CLASSES}\\SystemFileAssociations\\{ext}\\shell\\Shutter") as k:
            winreg.SetValueEx(k, "MUIVerb", 0, winreg.REG_SZ, "Shutter")
            winreg.SetValueEx(k, "ExtendedSubCommandsKey", 0, winreg.REG_SZ, MENU_KEY)
            winreg.SetValueEx(k, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
            if icon:
                winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icon)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
        winreg.SetValueEx(k, "ShellExtensions", 0, winreg.REG_MULTI_SZ, exts)
    write_menu_file()
    _notify_shell()


def uninstall() -> None:
    from flicker.shell.classic import _delete_if_empty, _delete_tree, _notify_shell
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STATE_KEY) as k:
            exts = winreg.QueryValueEx(k, "ShellExtensions")[0]
    except OSError:
        exts = []
    H = winreg.HKEY_CURRENT_USER
    for ext in set(exts) | set(IMAGE_EXTS):
        base = f"{CLASSES}\\SystemFileAssociations\\{ext}"
        _delete_tree(H, base + r"\shell\Shutter")
        _delete_if_empty(H, base + r"\shell")
        _delete_if_empty(H, base)
    _delete_tree(H, f"{CLASSES}\\{MENU_KEY}")
    try:
        with winreg.OpenKey(H, STATE_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "ShellExtensions")
    except OSError:
        pass
    _delete_if_empty(H, STATE_KEY)
    _notify_shell()


def is_installed() -> bool:
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{CLASSES}\\{MENU_KEY}").Close()
        return True
    except OSError:
        return False
