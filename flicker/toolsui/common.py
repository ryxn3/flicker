"""Small Qt helpers shared by the tools windows."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from flicker.branding import app_icon, tray_icon  # noqa: F401  (re-exported)


class _Bridge(QObject):
    done = Signal(object, object)  # (callback, result-or-exception)


_bridge: _Bridge | None = None


def run_in_thread(fn: Callable[[], object], callback: Callable[[object], None]) -> None:
    """Run ``fn`` off the UI thread; ``callback(result)`` runs on the UI thread.
    If ``fn`` raises, the exception object is passed to the callback instead."""
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()
        _bridge.done.connect(lambda cb, res: cb(res))

    def work() -> None:
        try:
            res = fn()
        except Exception as e:  # handed to the UI to display
            res = e
        _bridge.done.emit(callback, res)
    threading.Thread(target=work, daemon=True).start()


def show_in_explorer(path: str) -> None:
    p = Path(path)
    if sys.platform == "win32":
        if p.exists() and not p.is_dir():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            os.startfile(str(p if p.is_dir() else p.parent))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent if p.is_file() else p)])


