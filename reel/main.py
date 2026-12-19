"""Reel entry point.

    reel                          open an empty project
    reel PROJECT.reel             open a project
    reel FILES...                 start a project with these media files in the pool
    reel --version

Installed builds run this as Reel.exe (a copy of Flicker.exe; see flicker/main.py), or
``Flicker.exe --reel``. From source: ``python -m reel``.
"""
from __future__ import annotations

import locale
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("--version", "-V"):
        from reel import __version__
        print(f"Reel {__version__}")
        return 0
    if argv and argv[0] in ("--help", "-h", "/?"):
        print(__doc__)
        return 0
    files = [str(Path(a).resolve()) for a in argv if not a.startswith("--")]

    from flicker.log import setup_logging
    setup_logging(debug="--debug" in argv)
    from PySide6.QtWidgets import QApplication

    from flicker.branding import set_app_id
    from reel import APP_NAME, __version__
    from reel.branding import APP_ID, app_icon
    set_app_id(APP_ID)
    app = QApplication.instance() or QApplication([sys.argv[0] if sys.argv else "reel"])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    # libmpv requires the C numeric locale ("." as decimal separator); Qt may change it.
    locale.setlocale(locale.LC_NUMERIC, "C")
    from flicker.themes.manager import apply_from_settings
    apply_from_settings()                 # Flicker's theme, so the family looks alike

    from reel.ui.window import MainWindow
    win = MainWindow(files)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
