"""The "Copy debug info" report (Help > About). Plain text, ready to paste into a bug
report. Paths under the user's home folder are shortened to "~" for privacy."""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from flicker import __version__
from flicker.paths import config_dir


def _private(text: str) -> str:
    home = str(Path.home())
    for variant in {home, home.replace("\\", "/"), home.lower()}:
        text = text.replace(variant, "~")
    return text


def ffmpeg_version() -> str:
    try:
        from flicker.tools import ffbin
        r = subprocess.run([ffbin.ffmpeg(), "-hide_banner", "-version"],
                           stdin=subprocess.DEVNULL,
                           capture_output=True,
                           timeout=5, creationflags=ffbin.NO_WINDOW)
        first = r.stdout.decode("utf-8", "replace").splitlines()[0]
        return first.replace("ffmpeg version ", "")
    except (OSError, IndexError, subprocess.TimeoutExpired, FileNotFoundError):
        return "not found"


def recent_log_problems(limit: int = 15) -> list[str]:
    log = config_dir() / "flicker.log"
    try:
        lines = log.read_text("utf-8", errors="replace").splitlines()[-2000:]
    except OSError:
        return []
    bad = [ln for ln in lines if " WARNING " in ln or " ERROR " in ln]
    return bad[-limit:]


def collect(player_versions: dict | None = None, hwdec: str = "", theme: str = "",
            plugins: dict[str, str] | None = None, ffmpeg: str | None = None) -> str:
    """Build the report. Everything slow (ffmpeg) can be passed in pre-computed."""
    try:
        from PySide6 import __version__ as pyside
        from PySide6.QtCore import qVersion
        qt = f"Qt {qVersion()}, PySide6 {pyside}"
    except ImportError:
        qt = "not loaded"
    frozen = getattr(sys, "frozen", False) or "__compiled__" in globals()
    lines = [
        f"Flicker {__version__} ({'installed build' if frozen else 'running from source'})",
        f"OS: {platform.platform()} ({platform.machine()})",
        f"Python: {platform.python_version()} ({platform.python_implementation()})",
        f"UI: {qt}",
    ]
    for k, v in (player_versions or {}).items():
        lines.append(f"{k}: {v}")
    lines.append(f"FFmpeg (tools): {ffmpeg if ffmpeg is not None else ffmpeg_version()}")
    if hwdec:
        lines.append(f"Video decoding now: {hwdec}")
    try:
        enc = json.loads((config_dir() / "encoders.json").read_text("utf-8")).get("hw", {})
        lines.append("GPU encoders: " + (", ".join(f"{k}={v}" for k, v in enc.items())
                                          or "none found"))
    except (OSError, ValueError):
        lines.append("GPU encoders: not tested yet")
    try:
        from PySide6.QtGui import QGuiApplication
        s = QGuiApplication.primaryScreen()
        if s:
            g = s.geometry()
            lines.append(f"Screen: {g.width()}x{g.height()} at {s.devicePixelRatio():g}x")
    except ImportError:
        pass
    if theme:
        lines.append(f"Theme: {theme}")
    if plugins is not None:
        lines.append("Plugins: " + (", ".join(f"{k} ({v})" for k, v in sorted(plugins.items()))
                                    or "none"))
    lines.append(f"Settings folder: {config_dir()}")
    problems = recent_log_problems()
    if problems:
        lines += ["", f"Recent warnings ({len(problems)}):"] + [f"  {p}" for p in problems]
    return _private("\n".join(lines))
