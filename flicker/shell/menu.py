"""The right-click menu, defined once and rendered to every integration
(Windows classic registry menu, Windows 11 modern menu, and later macOS/Linux).

Flicker's menu covers videos and audio. Photos get Shutter's menu (shutter/menu.py).

Each leaf runs ``flicker-tools <action> [arg] <files...>``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from flicker.paths import app_root, config_dir
from flicker.tools.formats import (AUDIO, AUDIO_EXTS, IMAGE, IMAGE_EXTS, VIDEO, VIDEO_EXTS,
                                   targets_for)

ALL = frozenset({VIDEO, AUDIO})          # what Flicker's menu is shown for
AV = ALL
KIND_EXTS = {VIDEO: VIDEO_EXTS, AUDIO: AUDIO_EXTS}
ALL_KIND_EXTS = {VIDEO: VIDEO_EXTS, AUDIO: AUDIO_EXTS, IMAGE: IMAGE_EXTS}  # incl. Shutter's


@dataclass
class MenuItem:
    id: str                              # stable key (registry key names, tests)
    label: str
    kinds: frozenset = ALL               # shown only if every selected file is one of these
    args: tuple[str, ...] = ()           # helper arguments; empty for submenus
    children: list["MenuItem"] = field(default_factory=list)
    separator_before: bool = False

    def for_kind(self, kind: str) -> "MenuItem | None":
        """A copy containing only what applies to ``kind`` (None if nothing does)."""
        if kind not in self.kinds:
            return None
        if not self.children:
            return self
        kids = [c for c in (k.for_kind(kind) for k in self.children) if c]
        if not kids:
            return None
        return MenuItem(self.id, self.label, self.kinds, self.args, kids, self.separator_before)


def user_presets() -> list[dict]:
    """Saved "Convert with options" presets: [{"name", "to", "kinds", "options"}]."""
    try:
        return json.loads((config_dir() / "presets.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []


def plugin_contributions() -> dict[str, dict]:
    """Presets and right-click tools from *enabled* plugins: {id: {presets, actions}}."""
    from flicker.plugins import registry
    from flicker.settings import settings
    enabled = {k for k, v in (settings().get("plugins.enabled", {}) or {}).items() if v}
    return registry.contributions(enabled)


def plugin_preset(ref: str) -> dict | None:
    """'plugin-id:3' -> that plugin's 4th preset."""
    pid, _, idx = ref.partition(":")
    presets = plugin_contributions().get(pid, {}).get("presets", [])
    try:
        return presets[int(idx)]
    except (ValueError, IndexError):
        return None


# The classic (registry) menu shows at most 16 entries per cascade tree, so it gets a
# shorter list of the most used formats; "Convert with options..." covers the rest.
CLASSIC_LIMIT = 16
CLASSIC_FAVORITES = {VIDEO: ("mp4", "mov", "mkv", "webm", "gif"),
                     AUDIO: ("mp3", "flac", "wav", "m4a", "ogg", "opus")}


def build_menu(classic: bool = False) -> MenuItem:
    def item(kind: str, t) -> MenuItem:
        return MenuItem(f"to-{t.key}", t.label, frozenset({kind}), ("convert", t.key))

    def pick(kind: str, targets):
        return [t for t in targets if not classic or t.key in CLASSIC_FAVORITES[kind]]

    video_targets = pick(VIDEO, [t for t in targets_for(VIDEO) if t.kind in (VIDEO, "gif")])
    extract = [t for t in targets_for(VIDEO) if t.kind == AUDIO
               and t.key in ("mp3", "m4a", "flac", "wav", "opus")]
    convert_children = [item(VIDEO, t) for t in video_targets]
    if classic:
        convert_children.append(MenuItem("extract-mp3", "Extract audio (MP3)",
                                         frozenset({VIDEO}), ("convert", "mp3")))
    else:
        convert_children.append(MenuItem("extract-audio", "Extract audio", frozenset({VIDEO}),
                                         children=[item(VIDEO, t) for t in extract]))
    convert_children += [item(AUDIO, t) for t in pick(AUDIO, targets_for(AUDIO))]
    for i, p in enumerate(user_presets()):
        convert_children.append(MenuItem(
            f"preset-{i}", p["name"], frozenset(p.get("kinds", [VIDEO])) & ALL or
            frozenset({VIDEO}),
            ("preset", str(i)), separator_before=(i == 0)))
    contrib = plugin_contributions()
    first = True
    for pid, c in contrib.items():
        for i, p in enumerate(c.get("presets", [])):
            convert_children.append(MenuItem(
                f"preset-{pid}-{i}", str(p.get("name", "?")),
                frozenset(p.get("kinds", [VIDEO])) & ALL or frozenset({VIDEO}),
                ("plugin-preset", f"{pid}:{i}"), separator_before=first))
            first = False
    plugin_tools = [MenuItem(f"plugin-{pid}-{a['id']}", str(a.get("label", a["id"])),
                             frozenset(a.get("kinds", [])) & ALL or ALL,
                             ("plugin", f"{pid}:{a['id']}"))
                    for pid, c in contrib.items() for a in c.get("actions", [])]
    if plugin_tools:
        plugin_tools[0].separator_before = True

    V = frozenset({VIDEO})
    rotate = MenuItem("rotate", "Rotate / flip", V, children=[
        MenuItem(f"rot-{op}", label, V, ("rotate", op))
        for op, label in (("rotate-right", "Rotate 90° right"), ("rotate-left", "Rotate 90° left"),
                          ("rotate-180", "Rotate 180°"), ("flip-h", "Flip horizontally"),
                          ("flip-v", "Flip vertically"))])
    if classic:
        # One entry that opens the Flicker Tools window (keeps under the 16-entry cap).
        more = MenuItem("more", "More tools...", ALL, ("hub",))
    else:
        more = MenuItem("more", "More tools", ALL, children=[
            rotate,
            MenuItem("motion-blur", "Motion blur...", frozenset({VIDEO}), ("motion-blur",)),
            MenuItem("normalize", "Normalize volume", AV, ("normalize",)),
            MenuItem("merge", "Merge...", AV, ("merge",)),
            MenuItem("frames", "Extract frames...", frozenset({VIDEO}), ("frames",)),
            MenuItem("thumbs", "Thumbnail sheet", frozenset({VIDEO}), ("thumbs",)),
            MenuItem("rename", "Rename by metadata...", ALL, ("rename",)),
            *plugin_tools,
            MenuItem("hub", "Open Flicker Tools...", ALL, ("hub",), separator_before=True),
        ])
    return MenuItem("flicker", "Flicker", ALL, children=[
        MenuItem("play", "Play with Flicker", AV, ("play",)),
        MenuItem("convert", "Convert to", ALL, children=convert_children,
                 separator_before=True),
        MenuItem("convert-dialog", "Convert with options...", ALL, ("convert-dialog",)),
        MenuItem("compress", "Compress...", AV, ("compress-dialog",)),
        # Classic menu: the editor (which also cuts) replaces Trim for videos, to fit in
        # Windows' 16-entry limit. Audio files keep Trim.
        MenuItem("trim", "Trim / Cut...", AV if not classic else frozenset({AUDIO}), ("trim",)),
        MenuItem("edit", "Edit (cut, color, effects)..." if not classic else "Edit...", V,
                 ("edit",)),
        MenuItem("upscale", "Upscale (AI)...", V, ("upscale",)),
        MenuItem("edit-info", "Edit info...", ALL, ("edit-info",)),
        MenuItem("strip", "Remove metadata", ALL, ("strip",), separator_before=True),
        MenuItem("info", "Media info", ALL, ("info",)),
        more,
    ])


# --------------------------------------------------------------------------- helper exe
def count(item: MenuItem) -> int:
    """Number of entries below ``item`` (what the classic menu limit counts)."""
    return sum(1 + count(c) for c in item.children)


def classic_menu(kind: str) -> MenuItem | None:
    """The menu for one file kind, trimmed to fit the classic menu's 16-entry limit
    (user presets are dropped from the end first; they always appear in Windows 11's menu)."""
    menu = build_menu(classic=True).for_kind(kind)
    if not menu:
        return None
    convert = next((c for c in menu.children if c.id == "convert"), None)
    while convert and count(menu) > CLASSIC_LIMIT and any(c.id.startswith("preset-")
                                                          for c in convert.children):
        convert.children.pop()     # plugin presets go first (they're last), then user ones
    return menu


def helper_command() -> list[str]:
    """How to launch the helper: ``Flicker.exe --tools`` in an installed build, else the
    venv's flicker-tools GUI launcher (running from source)."""
    root = app_root()
    if (root / "Flicker.exe").is_file():
        return [str(root / "Flicker.exe"), "--tools"]
    for exe in (Path(sys.executable).with_name("flicker-tools.exe"),
                Path(sys.prefix) / "Scripts" / "flicker-tools.exe"):
        if exe.is_file():
            return [str(exe)]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.is_file() else sys.executable), "-m", "flicker.shell.helper"]


def icon_path() -> str:
    """Icon for the "Flicker" entry in Explorer's right-click menu."""
    p = app_root() / "assets" / "icons" / "flicker.ico"
    return str(p) if p.is_file() else ""


# --------------------------------------------------------------------------- modern menu file
KIND_CODE = {VIDEO: "v", AUDIO: "a", IMAGE: "i"}


def write_menu_file(path: Path | None = None) -> Path:
    """Write the menu for the native Windows 11 extension (FlickerShell.dll).

    Tab-separated UTF-8, one record per line; the DLL re-reads it each time the
    menu opens, so presets show up without restarting Explorer:
        exe   <full command line prefix>
        icon  <path>
        ext   <v|a|i> <.ext .ext ...>
        item  <depth> <kinds> <s?> <label> <args>
    """
    path = path or (config_dir() / "shellmenu.txt")
    lines = ["exe\t" + subprocess.list2cmdline(helper_command()), "icon\t" + icon_path()]
    for kind, exts in KIND_EXTS.items():
        lines.append(f"ext\t{KIND_CODE[kind]}\t" + " ".join(sorted(exts)))

    def emit(item: MenuItem, depth: int) -> None:
        kinds = "".join(KIND_CODE[k] for k in (VIDEO, AUDIO, IMAGE) if k in item.kinds)
        lines.append("\t".join(["item", str(depth), kinds, "s" if item.separator_before else "-",
                                item.label, " ".join(item.args)]))
        for c in item.children:
            emit(c, depth + 1)

    emit(build_menu(), 0)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", "utf-8")
    tmp.replace(path)  # atomic: Explorer may be reading it right now
    return path
