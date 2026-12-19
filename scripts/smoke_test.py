"""Open Flicker with a file, check it plays and seeks, then quit. Prints startup timing.

Usage: python scripts/smoke_test.py path/to/video
"""
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from flicker.log import _T0
from flicker.app.main_window import MainWindow

results: dict = {}


def main() -> int:
    app = QApplication(sys.argv)
    win = MainWindow([sys.argv[1]])
    win.show()
    results["window_ms"] = (time.perf_counter() - _T0) * 1000

    def hook():
        p = win.player
        p.file_loaded.connect(lambda _: results.setdefault(
            "loaded_ms", (time.perf_counter() - _T0) * 1000))
        p.position_changed.connect(lambda s: results.__setitem__("pos", s))
        p.error.connect(lambda m: results.__setitem__("error", m))

    QTimer.singleShot(50, hook)
    QTimer.singleShot(2000, lambda: win.player.seek(7))
    QTimer.singleShot(3000, win.close)
    app.exec()
    print(results)
    ok = "loaded_ms" in results and results.get("pos", 0) >= 7 and "error" not in results
    print("SMOKE OK" if ok else "SMOKE FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
