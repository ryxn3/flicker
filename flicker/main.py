"""Application entry point."""
from __future__ import annotations

import locale
import sys
from pathlib import Path

from flicker.log import mark, setup_logging  # first import: starts the startup clock


USAGE = """Flicker - a fast, simple media player and media toolbox.

  Flicker [FILES/FOLDERS/URLs...]   play (adds to the running player by default)
      --new-window                  open a separate player
      --enqueue                     add to the playlist instead of playing
      --debug                       detailed log and startup timing
  Flicker convert|compress|tag|...  command line tools (Flicker convert --help)
  Flicker --install-menu | --uninstall-menu    right-click menu in Explorer
  Flicker --register-app | --unregister-app    "Open with" entries (no defaults changed)
  Flicker --reel [PROJECT.reel | FILES...]    the Reel video editor (also Reel.exe)
  Flicker --version
"""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    first = argv[1] if len(argv) > 1 else ""
    # One executable, several roles (so installs ship a single Flicker.exe):
    # Shutter.exe is a copy of Flicker.exe; started under that name (or with --shutter)
    # it is the Shutter photo viewer.
    if Path(argv[0] if argv else "").stem.lower() == "shutter" or first == "--shutter":
        from shutter.main import main as shutter_main
        return shutter_main(argv[2:] if first == "--shutter" else argv[1:])
    # Reel.exe (the timeline video editor) works the same way (or Flicker.exe --reel).
    if Path(argv[0] if argv else "").stem.lower() == "reel" or first == "--reel":
        from reel.main import main as reel_main
        return reel_main(argv[2:] if first == "--reel" else argv[1:])
    if first in ("--version", "-V"):
        from flicker import __version__
        print(f"Flicker {__version__}")
        return 0
    if first == "--selftest":                          # used by the release builds' CI
        return _selftest()
    if first in ("--help", "-h", "/?"):
        print(USAGE)
        return 0
    if first == "--plugin-host":                      # started by the player
        from flicker.plugins.host import main as host_main
        return host_main()
    if first == "--tools" or first in ("--install-menu", "--uninstall-menu", "--menu-status"):
        from flicker.shell.helper import main as helper_main
        return helper_main(argv[2:] if first == "--tools" else argv[1:])
    if first in ("--register-app", "--unregister-app"):
        from flicker.shell import assoc
        (assoc.install if first == "--register-app" else assoc.uninstall)()
        print("Done.")
        return 0

    from flicker.settings import settings
    setup_logging(debug="--debug" in argv or bool(settings().get("advanced.debug_log")))

    # "flicker convert ..." etc. run the command line tools without loading Qt.
    from flicker.tools import COMMANDS
    if len(argv) > 1 and argv[1] in COMMANDS:
        from flicker.tools.cli import run
        return run(argv[1:])
    files = [a for a in argv[1:] if not a.startswith("--")]

    server_lock = None
    if settings().get("general.single_instance", True) and "--new-window" not in argv:
        server_lock = _hand_over_or_lock(files, "--enqueue" in argv)
        if server_lock is None:
            return 0                      # the running player took the files

    # Load libmpv (~100 ms: a 120 MB DLL) on a background thread while Qt builds the
    # window. If it fails, the window reports it properly when it creates the engine.
    import threading
    threading.Thread(target=_preload_engine, daemon=True, name="preload-engine").start()

    from PySide6.QtWidgets import QApplication

    from flicker import APP_NAME, __version__
    from flicker.app.main_window import MainWindow

    from flicker.branding import app_icon, set_app_id
    set_app_id()                          # before any window: taskbar shows Flicker's icon
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    # libmpv requires the C numeric locale ("." as decimal separator); Qt may change it.
    locale.setlocale(locale.LC_NUMERIC, "C")
    mark("qt ready")
    from flicker.themes.manager import apply_from_settings
    apply_from_settings()
    mark("theme applied")

    win = MainWindow(files)
    if server_lock is not None and server_lock is not False:
        win.start_instance_server(server_lock)
    win.show()
    mark("window created")
    return app.exec()


def _preload_engine() -> None:
    """Map libmpv into memory early. Only the DLL itself: importing Python/Qt modules
    here would race with the main thread's PySide6 import (shiboken isn't thread-safe
    while it initialises - that crashes). When python-mpv loads the same file later,
    Windows hands back the already-loaded module instantly."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from flicker.paths import vendor_dir
        dll = vendor_dir() / "mpv" / "libmpv-2.dll"
        if dll.is_file():
            # Same flags as python-mpv, so it's the same loaded module.
            ctypes.CDLL(str(dll), 0x00001000 | 0x00000100)
    except OSError:
        pass   # missing/broken libmpv: MainWindow shows a friendly error later


def _hand_over_or_lock(files: list[str], enqueue: bool):
    """Single-instance mode. Returns the server lock if we are the first instance,
    None if a running player accepted our files (so we should exit), or False if
    something went wrong and we should just run as a separate instance."""
    import os
    from flicker.shell import ipc
    lock = ipc.ServerLock("player")
    if lock.try_acquire():
        return lock
    paths = [f if "://" in f else os.path.abspath(f) for f in files]
    if sys.platform == "win32":
        # We are the process the user just started, so we may grant the running
        # player permission to bring its window to the front.
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)   # ASFW_ANY
    if ipc.send({"action": "open", "files": paths, "enqueue": enqueue}, timeout=3,
                pipe=ipc.PLAYER_PIPE):
        return None
    return False




def _selftest() -> int:
    """Check the parts a build can lose: libmpv loads and plays, FFmpeg runs, the Qt
    and photo libraries import. Prints one line per check; exit code 1 if any failed."""
    import subprocess
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            print(f"ok    {name}: {fn()}")
        except Exception as e:                         # noqa: BLE001
            ok = False
            print(f"FAIL  {name}: {type(e).__name__}: {e}")

    def mpv_check():
        from flicker.paths import add_native_paths
        add_native_paths()
        import mpv
        m = mpv.MPV(vo="null", ao="null")
        try:
            return m.mpv_version
        finally:
            m.terminate()

    def ff_check():
        from flicker.tools.ffbin import ffmpeg
        out = subprocess.run([ffmpeg(), "-hide_banner", "-version"], capture_output=True,
                             text=True, stdin=subprocess.DEVNULL, check=True).stdout
        return out.split("\n")[0]

    def qt_check():
        from PySide6 import __version__ as v
        from PySide6.QtWidgets import QApplication  # noqa: F401
        return f"PySide6 {v}"

    def photo_check():
        import pillow_heif
        from PIL import Image
        return f"Pillow {Image.__version__}, pillow-heif {pillow_heif.__version__}"

    def ai_check():
        import cv2
        import numpy
        import onnxruntime
        assert hasattr(cv2, "FaceDetectorYN"), "OpenCV without the face detector"
        providers = onnxruntime.get_available_providers()
        if sys.platform == "win32":
            assert "DmlExecutionProvider" in providers, f"no DirectML: {providers}"
        return (f"numpy {numpy.__version__}, OpenCV {cv2.__version__}, "
                f"onnxruntime {onnxruntime.__version__} {providers}")

    def cast_check():
        import pychromecast
        import zeroconf
        return f"pychromecast loaded, zeroconf {zeroconf.__version__}"

    def whisper_check():
        from flicker.tools import subtitles
        if sys.platform != "win32":
            return "not bundled on this platform"
        exe = subtitles.whisper_exe()
        assert exe and Path(exe).is_file(), "whisper-cli missing"
        return str(exe)

    check("libmpv", mpv_check)
    check("ffmpeg", ff_check)
    check("qt", qt_check)
    check("photos", photo_check)
    check("photo AI", ai_check)
    check("cast", cast_check)
    check("whisper", whisper_check)
    print("SELFTEST OK" if ok else "SELFTEST FAILED")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
