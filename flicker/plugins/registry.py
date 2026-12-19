"""Where plugins live, which are enabled, and what they contributed (conversion presets
and right-click tools, which must work even when the player isn't running)."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from flicker.paths import app_root, config_dir
from flicker.plugins.manifest import Manifest, ManifestError, load

log = logging.getLogger(__name__)


def user_dir() -> Path:
    d = config_dir() / "plugins"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bundled_dir() -> Path:
    return app_root() / "plugins"


def data_dir(plugin_id: str) -> Path:
    """Each plugin's private folder for settings and data."""
    d = config_dir() / "plugin-data" / plugin_id
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Installed:
    manifest: Manifest | None
    folder: Path
    error: str = ""
    bundled: bool = False

    @property
    def id(self) -> str:
        return self.manifest.id if self.manifest else self.folder.name


def discover(extra: list[Path] | None = None) -> dict[str, Installed]:
    """Bundled example plugins, then the user's plugins folder (same id: user wins)."""
    found: dict[str, Installed] = {}
    for root, bundled in [(bundled_dir(), True), (user_dir(), False),
                          *((p, False) for p in extra or [])]:
        if not root.is_dir():
            continue
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            if not (folder / "plugin.json").exists():
                continue
            try:
                m = load(folder)
                found[m.id] = Installed(m, folder, bundled=bundled)
            except ManifestError as e:
                found[folder.name] = Installed(None, folder, str(e), bundled)
    return found


# --------------------------------------------------------------------------- contributions
_CONTRIB = "plugin-contributions.json"


def _read() -> dict:
    try:
        return json.loads((config_dir() / _CONTRIB).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    p = config_dir() / _CONTRIB
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(tmp, p)


def set_contributions(plugin_id: str, presets: list[dict], actions: list[dict]) -> bool:
    """Store a plugin's conversion presets / right-click tools. Returns True if changed."""
    data = _read()
    new = {"presets": presets, "actions": actions}
    if not presets and not actions:
        changed = plugin_id in data
        data.pop(plugin_id, None)
    else:
        changed = data.get(plugin_id) != new
        data[plugin_id] = new
    if changed:
        _write(data)
    return changed


def clear_contributions(plugin_id: str) -> bool:
    return set_contributions(plugin_id, [], [])


def contributions(enabled: set[str] | None = None) -> dict[str, dict]:
    data = _read()
    return {k: v for k, v in data.items() if enabled is None or k in enabled}
