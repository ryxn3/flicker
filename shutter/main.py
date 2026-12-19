"""Shutter entry point.

    shutter [photo|folder ...]            open the viewer
    shutter <action> [param] FILES        what the right-click menu runs:
        view | edit | edit-info | resize | upscale | convert FMT | convert-dialog |
        rotate OP | remove-location | privacy-clean | strip | info | slideshow | settings
    shutter --install-menu | --uninstall-menu | --menu-status
    shutter cli <command> ...             command line photo tools (see ``shutter cli -h``)
"""
from __future__ import annotations

import sys
from pathlib import Path

ACTIONS_WITH_PARAM = {"convert", "rotate"}
ACTIONS = ACTIONS_WITH_PARAM | {"view", "edit", "edit-info", "resize", "upscale",
                                "remove-background", "restore", "duplicates",
                                "convert-dialog", "remove-location", "privacy-clean", "strip",
                                "info", "slideshow", "settings", "jobs"}


def parse(argv: list[str]) -> dict:
    """Turn a command line into a request: {"action", "param", "files"}."""
    action, param, rest = "view", "", list(argv)
    if rest and rest[0] in ACTIONS:
        action, rest = rest[0], rest[1:]
        if action in ACTIONS_WITH_PARAM:
            if not rest:
                raise SystemExit(f"{action} needs a parameter")
            param, rest = rest[0], rest[1:]
    files: list[str] = []
    for a in rest:
        if a.startswith("--"):
            continue
        if a.startswith("@") and Path(a[1:]).is_file():
            # The Windows 11 menu passes long selections in a temp file (one path per line).
            lst = Path(a[1:])
            files += [ln for ln in lst.read_text("utf-8").splitlines() if ln.strip()]
            lst.unlink(missing_ok=True)
        else:
            files.append(a)
    return {"action": action, "param": param, "files": [str(Path(f).resolve()) for f in files]}


def _manage(flag: str) -> int:
    from shutter import menu
    if flag == "--install-menu":
        menu.install()
        print("Shutter context menu installed.")
    elif flag == "--uninstall-menu":
        menu.uninstall()
        print("Shutter context menu removed.")
    else:
        print("installed" if menu.is_installed() else "not installed")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("--install-menu", "--uninstall-menu", "--menu-status"):
        return _manage(argv[0])
    if argv and argv[0] == "cli":
        from shutter.cli import main as cli_main
        return cli_main(argv[1:])
    request = parse(argv)

    from flicker.shell import ipc
    from shutter.app import CHANNEL
    pipe = ipc.pipe_name(CHANNEL)
    lock = ipc.ServerLock(CHANNEL)
    while not lock.try_acquire():
        if ipc.send(request, timeout=0.5, pipe=pipe):
            return 0
        # The running Shutter is closing (or crashed): loop and take over.

    from flicker.log import setup_logging
    setup_logging()
    try:
        server = ipc.Server(pipe)
    except OSError:  # pipe still owned by an exiting instance
        if ipc.send(request, pipe=pipe):
            return 0
        raise
    from shutter.app import ShutterApp
    return ShutterApp(request, server, lock).run()


if __name__ == "__main__":
    sys.exit(main())
