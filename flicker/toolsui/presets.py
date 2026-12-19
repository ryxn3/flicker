"""User conversion presets (shown in the right-click "Convert to" menu)."""
from __future__ import annotations

import json
import logging

from flicker.paths import config_dir
from flicker.shell.menu import user_presets

log = logging.getLogger(__name__)


def add_preset(name: str, to: str, kinds: list[str], options: dict) -> None:
    presets = [p for p in user_presets() if p.get("name") != name]
    presets.append({"name": name, "to": to, "kinds": kinds, "options": options})
    (config_dir() / "presets.json").write_text(json.dumps(presets, indent=2), "utf-8")
    refresh_menus()


def refresh_menus() -> None:
    """Re-render installed menus so a new preset appears without reinstalling."""
    import sys
    from flicker.shell.menu import write_menu_file
    try:
        write_menu_file()
        if sys.platform == "win32":
            from flicker.shell import classic
            if classic.is_installed():
                classic.install()
    except OSError:
        log.exception("couldn't refresh the context menu")
