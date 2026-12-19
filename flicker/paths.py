"""Locations of bundled native binaries and per-user data folders."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from flicker import APP_NAME


def app_root() -> Path:
    """Folder holding the app: the exe folder when frozen, else the repo root."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def vendor_dir() -> Path:
    return app_root() / "vendor"


def ffmpeg_bin_dir() -> Path:
    return vendor_dir() / "ffmpeg" / "bin"


def add_native_paths() -> None:
    """Make bundled libmpv discoverable before ``import mpv``.

    python-mpv locates the DLL via ``ctypes.util.find_library``, which searches %PATH%,
    so the vendor folder is prepended there (absolute path, as python-mpv requires).
    """
    mpv_dir = vendor_dir() / "mpv"
    if mpv_dir.is_dir():
        os.environ["PATH"] = str(mpv_dir) + os.pathsep + os.environ.get("PATH", "")
    if sys.platform.startswith("linux"):
        # The AppImage carries its own libmpv; find_library only looks in the system's
        # library folders, so point it at the bundled one.
        bundled = sorted(mpv_dir.glob("libmpv.so*")) if mpv_dir.is_dir() else []
        if bundled:
            import ctypes.util
            original = ctypes.util.find_library

            def find_library(name: str, _orig=original, _lib=str(bundled[0])):
                return _lib if name == "mpv" else _orig(name)
            ctypes.util.find_library = find_library


def config_dir() -> Path:
    """Per-user config folder: %APPDATA%/Flicker, ~/Library/Application Support/Flicker,
    or $XDG_CONFIG_HOME/flicker."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        path = base / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        path = base / APP_NAME.lower()
    path.mkdir(parents=True, exist_ok=True)
    return path
