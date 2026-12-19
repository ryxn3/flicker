"""``flicker-tools``: the lightweight helper behind the right-click menu.

    flicker-tools convert mp4 a.mkv b.mkv    one-click preset
    flicker-tools convert-dialog FILES       "Convert with options..."
    flicker-tools compress-dialog FILES
    flicker-tools strip | info | play | frames | slideshow FILES
    flicker-tools preset N FILES             a saved user preset
    flicker-tools @list.txt ...              read more paths from a file (long selections)
    flicker-tools --install-menu | --uninstall-menu | --menu-status

Only the first process loads Qt; later ones forward their request and exit.
"""
from __future__ import annotations

import sys
from pathlib import Path

ACTIONS_WITH_PARAM = {"convert", "preset", "rotate", "plugin", "plugin-preset"}
ACTIONS = ACTIONS_WITH_PARAM | {"convert-dialog", "compress-dialog", "strip", "info", "play",
                                "frames", "slideshow", "jobs", "trim", "edit-info", "normalize",
                                "merge", "thumbs", "resize", "remove-location", "privacy-clean",
                                "rename", "hub", "edit", "upscale", "motion-blur"}


def parse(argv: list[str]) -> dict:
    if not argv or argv[0] not in ACTIONS:
        raise SystemExit(f"usage: flicker-tools <{'|'.join(sorted(ACTIONS))}> FILES...")
    action, rest = argv[0], argv[1:]
    param = ""
    if action in ACTIONS_WITH_PARAM:
        if not rest:
            raise SystemExit(f"{action} needs a parameter")
        param, rest = rest[0], rest[1:]
    files: list[str] = []
    for a in rest:
        if a.startswith("@") and Path(a[1:]).is_file():
            # The modern menu passes long selections in a temp file (one path per line).
            lst = Path(a[1:])
            files += [ln for ln in lst.read_text("utf-8").splitlines() if ln.strip()]
            lst.unlink(missing_ok=True)
        else:
            files.append(a)
    return {"action": action, "param": param, "files": [str(Path(f).resolve()) for f in files]}


def _manage(flag: str) -> int:
    if sys.platform.startswith("linux"):
        from flicker.shell import linux_menu
        if flag == "--install-menu":
            for line in linux_menu.install():
                print(line)
        elif flag == "--uninstall-menu":
            linux_menu.uninstall()
            print("Flicker and Shutter menus removed.")
        else:
            print("installed" if linux_menu.is_installed() else "not installed")
        return 0
    from flicker.shell import classic
    from flicker.shell.menu import write_menu_file
    try:                      # photos have Shutter's menu; it comes and goes with Flicker's
        from shutter import menu as shutter_menu
    except ImportError:
        shutter_menu = None
    if flag == "--install-menu":
        classic.install()
        write_menu_file()
        if shutter_menu:
            shutter_menu.install()
        print("Flicker (videos, audio) and Shutter (photos) context menus installed.")
    elif flag == "--uninstall-menu":
        classic.uninstall()
        if shutter_menu:
            shutter_menu.uninstall()
        print("Flicker and Shutter context menus removed.")
    else:
        print("installed" if classic.is_installed() else "not installed")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("--install-menu", "--uninstall-menu", "--menu-status"):
        return _manage(argv[0])
    request = parse(argv)

    from flicker.shell import ipc
    lock = ipc.ServerLock()
    while not lock.try_acquire():
        if ipc.send(request, timeout=0.5):
            return 0
        # Server is shutting down (or crashed): loop and try to take over.

    from flicker.log import setup_logging
    setup_logging()
    try:
        server = ipc.Server()
    except OSError:  # pipe still owned by an exiting server
        if ipc.send(request):
            return 0
        raise
    from flicker.toolsui.app import ToolsApp
    return ToolsApp(request, server, lock).run()


if __name__ == "__main__":
    sys.exit(main())
