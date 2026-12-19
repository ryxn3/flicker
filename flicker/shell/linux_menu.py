"""Right-click menus and app entries on Linux, per user (no root needed).

Built from the same menu trees as Windows (``flicker.shell.menu`` and ``shutter.menu``):

* GNOME Files (Nautilus): ~/.local/share/nautilus/scripts/Flicker/... (folders become
  submenus; shown under "Scripts").
* KDE Dolphin: ~/.local/share/kio/servicemenus/{flicker,shutter}.desktop (a "Flicker" /
  "Shutter" submenu, only for video+audio / photos).
* Cinnamon Nemo: ~/.local/share/nemo/actions/flicker-*.nemo_action.
* App menu entries (~/.local/share/applications) when running as an AppImage; the .deb
  installs its own system-wide.
"""
from __future__ import annotations

import os
import shlex
import shutil
import sys
from pathlib import Path

from flicker.paths import app_root
from flicker.shell.menu import MenuItem

MARK = "# Created by Flicker. Removed by: flicker --uninstall-menu"
VIDEO_MIME = "video/*;audio/*;application/ogg;application/x-matroska"
PHOTO_MIME = "image/*"


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def launcher() -> list[str]:
    """How to start the app: the AppImage, the installed binary, or from source."""
    if os.environ.get("APPIMAGE"):
        return [os.environ["APPIMAGE"]]
    for name in ("flicker", "Flicker"):
        exe = app_root() / name
        if exe.is_file() and os.access(exe, os.X_OK):
            return [str(exe)]
    found = shutil.which("flicker")
    if found:
        return [found]
    return [sys.executable, "-m", "flicker"]


def _cmd(prefix: list[str], args: tuple[str, ...]) -> str:
    """For shell scripts."""
    return " ".join(shlex.quote(a) for a in [*launcher(), *prefix, *args])


def exec_quote(arg: str) -> str:
    """Quote one argument for a .desktop Exec= line (the spec allows only double quotes)."""
    if arg and not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    return '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'


def _exec(prefix: list[str], args: tuple[str, ...]) -> str:
    """For .desktop / .nemo_action files."""
    return " ".join(exec_quote(a) for a in [*launcher(), *prefix, *args])


def _leaves(item: MenuItem, path: tuple[str, ...] = ()):
    for c in item.children:
        if c.children:
            yield from _leaves(c, (*path, c.label))
        elif c.args:
            yield (*path, c.label), c


def _safe(name: str) -> str:
    return name.replace("/", "∕").replace("...", "…").strip()


def _menus() -> list[tuple[str, MenuItem, list[str], str]]:
    from flicker.shell.menu import build_menu
    out = [("flicker", build_menu(), ["--tools"], VIDEO_MIME)]
    try:
        from shutter import menu as shutter_menu
        out.append(("shutter", shutter_menu.build_menu(), ["--shutter"], PHOTO_MIME))
    except ImportError:
        pass
    return out


# --------------------------------------------------------------------------- writers
def _nautilus(root: Path) -> None:
    base = root / "nautilus" / "scripts"
    for key, menu, prefix, _ in _menus():
        top = base / menu.label
        for path, leaf in _leaves(menu):
            f = top.joinpath(*map(_safe, path))
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"#!/bin/sh\n{MARK}\nexec {_cmd(prefix, leaf.args)} \"$@\"\n",
                         encoding="utf-8")
            f.chmod(0o755)
        (top / ".flicker").write_text(MARK + "\n", encoding="utf-8")


def _dolphin(root: Path) -> None:
    d = root / "kio" / "servicemenus"
    d.mkdir(parents=True, exist_ok=True)
    for key, menu, prefix, mime in _menus():
        leaves = list(_leaves(menu))
        ids = [f"{key}{i}" for i in range(len(leaves))]
        lines = [MARK, "[Desktop Entry]", "Type=Service",
                 "MimeType=" + mime.rstrip(";") + ";",
                 "X-KDE-ServiceTypes=KonqPopupMenu/Plugin",
                 f"X-KDE-Submenu={menu.label}", f"Icon={key}",
                 "Actions=" + ";".join(ids) + ";", ""]
        for i, (path, leaf) in zip(ids, leaves):
            lines += [f"[Desktop Action {i}]", "Name=" + " › ".join(path), f"Icon={key}",
                      f"Exec={_exec(prefix, leaf.args)} %F", ""]
        f = d / f"{key}.desktop"
        f.write_text("\n".join(lines), encoding="utf-8")
        f.chmod(0o755)                    # KDE 6 only runs service menus marked executable


def _nemo(root: Path) -> None:
    d = root / "nemo" / "actions"
    d.mkdir(parents=True, exist_ok=True)
    for key, menu, prefix, mime in _menus():
        for n, (path, leaf) in enumerate(_leaves(menu)):
            (d / f"{key}-{n:02d}.nemo_action").write_text("\n".join([
                MARK, "[Nemo Action]", "Name=" + " › ".join((menu.label, *path)),
                f"Exec={_exec(prefix, leaf.args)} %F", f"Icon-Name={key}",
                "Selection=notnone", "Extensions=any;",
                "Mimetypes=" + mime.rstrip(";") + ";", ""]), encoding="utf-8")


APPS = [("flicker", "Flicker", "Media player and converter", [],
         "AudioVideo;Player;Video;Audio;", VIDEO_MIME),
        ("shutter", "Shutter", "Photo viewer and editor", ["--shutter"],
         "Graphics;Viewer;Photography;", PHOTO_MIME),
        ("reel", "Reel", "Timeline video editor", ["--reel"], "AudioVideo;Video;AudioVideoEditing;",
         "")]


ICONS = {"flicker": "assets/icons/png/flicker-256.png",       # relative to the app folder
         "shutter": "assets/shutter/shutter-256.png",
         "reel": "assets/reel/reel-256.png"}


def desktop_entry(key: str, name: str, comment: str, args: list[str], cats: str, mime: str,
                  exec_cmd: str, icon: str) -> str:
    lines = ["[Desktop Entry]", "Type=Application", f"Name={name}", f"Comment={comment}",
             f"Exec={exec_cmd}{' ' + ' '.join(args) if args else ''} %F", f"Icon={icon}",
             "Terminal=false", f"Categories={cats}", f"StartupWMClass={name}"]
    if mime:
        lines.append(f"MimeType={mime.rstrip(';')};")
    return "\n".join(lines) + "\n"


def _apps(root: Path) -> None:
    if not os.environ.get("APPIMAGE"):
        return
    apps = root / "applications"
    icons = root / "icons" / "hicolor" / "256x256" / "apps"
    apps.mkdir(parents=True, exist_ok=True)
    icons.mkdir(parents=True, exist_ok=True)
    for key, name, comment, args, cats, mime in APPS:
        png = app_root() / ICONS[key]
        if png.is_file():
            shutil.copyfile(png, icons / f"{key}.png")
        (apps / f"{key}-appimage.desktop").write_text(
            desktop_entry(key, name, comment, args, cats, mime,
                          exec_quote(os.environ["APPIMAGE"]), key)
            + MARK + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- public
def install() -> list[str]:
    uninstall()
    root = data_home()
    _nautilus(root)
    _dolphin(root)
    _nemo(root)
    _apps(root)
    return ["Files (Nautilus): right-click > Scripts > Flicker / Shutter",
            "Dolphin: right-click > Flicker / Shutter", "Nemo: right-click > Flicker / Shutter"]


def _ours(f: Path) -> bool:
    try:
        return MARK in f.read_text("utf-8", errors="replace")[:400]
    except OSError:
        return False


def uninstall() -> None:
    root = data_home()
    for key, label in (("flicker", "Flicker"), ("shutter", "Shutter"), ("reel", "")):
        if label:
            top = root / "nautilus" / "scripts" / label
            if (top / ".flicker").is_file():
                shutil.rmtree(top, ignore_errors=True)
            f = root / "kio" / "servicemenus" / f"{key}.desktop"
            if f.is_file() and _ours(f):
                f.unlink()
            for f in (root / "nemo" / "actions").glob(f"{key}-*.nemo_action"):
                if _ours(f):
                    f.unlink()
        f = root / "applications" / f"{key}-appimage.desktop"
        if f.is_file() and _ours(f):
            f.unlink()                     # and the icon that came with it
            (root / "icons" / "hicolor" / "256x256" / "apps" / f"{key}.png").unlink(
                missing_ok=True)


def is_installed() -> bool:
    return (data_home() / "kio" / "servicemenus" / "flicker.desktop").is_file() or \
        (data_home() / "nautilus" / "scripts" / "Flicker" / ".flicker").is_file()
