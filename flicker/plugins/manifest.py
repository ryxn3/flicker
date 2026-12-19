"""plugin.json parsing and validation (pure, unit tested)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from flicker import __version__

PERMISSIONS = {
    "network": "Connect to the internet or local network",
    "files": "Read and write files anywhere you can (not just its own data folder)",
    "programs": "Run other programs and use native code",
    "clipboard": "Read what you copied to the clipboard",
}
# Permissions that need the user's OK before the plugin is enabled (all of them).
SENSITIVE = {"network", "files", "programs", "clipboard"}
ICON_SUFFIXES = (".svg", ".png", ".ico")
KNOWN_FIELDS = {"id", "name", "version", "author", "description", "homepage",
                "min_flicker_version", "permissions", "entry", "icon"}
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_VERSION = re.compile(r"^\d+(\.\d+){0,3}([-+][0-9A-Za-z.-]+)?$")


class ManifestError(Exception):
    pass


@dataclass
class Manifest:
    id: str
    name: str
    version: str
    author: str
    description: str
    min_flicker_version: str
    permissions: list[str]
    entry: str
    folder: Path
    homepage: str = ""
    icon: str = ""            # image inside the folder, shown in Settings > Plugins
    warnings: list[str] = field(default_factory=list)

    @property
    def entry_path(self) -> Path:
        return self.folder / self.entry

    @property
    def sensitive(self) -> list[str]:
        return [p for p in self.permissions if p in SENSITIVE]

    def compatible(self, app_version: str = __version__) -> bool:
        return version_tuple(app_version) >= version_tuple(self.min_flicker_version)


def version_tuple(v: str) -> tuple[int, ...]:
    core = re.split(r"[-+]", v.strip(), maxsplit=1)[0]
    parts = [int(p) for p in core.split(".") if p.isdigit()]
    return tuple(parts + [0] * (4 - len(parts)))


def parse(text: str, folder: Path) -> Manifest:
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ManifestError(f"plugin.json is not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise ManifestError("plugin.json must contain a JSON object")

    def need(key: str) -> str:
        v = data.get(key)
        if not isinstance(v, str) or not v.strip():
            raise ManifestError(f"plugin.json needs a \"{key}\" text field")
        return v.strip()

    pid = need("id")
    if not _ID.match(pid):
        raise ManifestError(f"id \"{pid}\" must be 2-64 lowercase letters, digits, '.', '-' "
                            "or '_'")
    version = need("version")
    if not _VERSION.match(version):
        raise ManifestError(f"version \"{version}\" should look like 1.0 or 1.2.3")
    min_v = str(data.get("min_flicker_version", "0.1"))
    if not _VERSION.match(min_v):
        raise ManifestError(f"min_flicker_version \"{min_v}\" should look like 0.1")
    perms = data.get("permissions", [])
    if not isinstance(perms, list) or not all(isinstance(p, str) for p in perms):
        raise ManifestError("permissions must be a list of names")
    unknown = sorted(set(perms) - set(PERMISSIONS))
    if unknown:
        raise ManifestError(f"unknown permissions: {', '.join(unknown)} "
                            f"(known: {', '.join(PERMISSIONS)})")
    entry = str(data.get("entry", "main.py"))
    entry_path = (folder / entry).resolve()
    if folder.resolve() not in entry_path.parents:
        raise ManifestError(f"entry \"{entry}\" must be inside the plugin folder")
    if entry_path.suffix != ".py":
        raise ManifestError("entry must be a .py file")
    m = Manifest(id=pid, name=need("name"), version=version,
                 author=str(data.get("author", "")).strip(),
                 description=str(data.get("description", "")).strip(),
                 min_flicker_version=min_v, permissions=sorted(set(perms)), entry=entry,
                 folder=folder, homepage=str(data.get("homepage", "")))
    icon = data.get("icon", "")
    if icon:
        if not isinstance(icon, str):
            raise ManifestError("icon must be a file name like \"icon.svg\"")
        icon_path = (folder / icon).resolve()
        if folder.resolve() not in icon_path.parents:
            raise ManifestError(f"icon \"{icon}\" must be inside the plugin folder")
        if icon_path.suffix.lower() not in ICON_SUFFIXES:
            raise ManifestError("icon must be a .svg, .png or .ico file")
        if icon_path.is_file():
            m.icon = icon
        else:
            m.warnings.append(f"icon file \"{icon}\" not found")
    extra = sorted(set(data) - KNOWN_FIELDS)
    if extra:
        m.warnings.append(f"unknown fields ignored: {', '.join(extra)}")
    if not entry_path.is_file():
        raise ManifestError(f"entry file \"{entry}\" not found")
    if folder.name != pid:
        m.warnings.append(f"folder name \"{folder.name}\" differs from id \"{pid}\"")
    return m


def load(folder: Path) -> Manifest:
    path = folder / "plugin.json"
    try:
        text = path.read_text("utf-8")
    except OSError as e:
        raise ManifestError(f"can't read plugin.json ({e})") from None
    return parse(text, folder)
