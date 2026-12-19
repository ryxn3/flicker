"""Theme system: TOML theme files -> Qt palette + generated stylesheet + icon set.

Where themes come from (later sources override earlier ones with the same id):
  1. built-in:   flicker/themes/builtin/*.toml
  2. user:       <config>/themes/<id>.toml  or  <config>/themes/<id>/theme.toml
  3. plugins:    ThemeManager.register(...)   (Phase 8)

A theme may ``extends = "other-id"`` and then only list what differs. Everything is
validated on load; a broken user theme is reported and skipped, never fatal.
See THEMES.md for the format.
"""
from __future__ import annotations

import copy
import logging
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from flicker.paths import config_dir

log = logging.getLogger(__name__)

BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
EXAMPLE_FILE = Path(__file__).resolve().parent / "example" / "theme.toml"
DEFAULT_THEME = "flicker-dark"
DEFAULT_LIGHT = "flicker-light"

COLOR_KEYS = ("window", "surface", "surface_alt", "text", "text_muted", "accent",
              "accent_text", "border", "video", "seek_groove", "seek_played", "seek_handle",
              "focus", "danger")
from flicker.controlbar import ITEM_IDS as CONTROL_IDS  # noqa: E402  (all control bar items)
HANDLES = ("circle", "bar", "none")
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

# The complete set of values every theme ends up with (Flicker Dark).
BASE: dict = {
    "theme": {"name": "Flicker Dark", "author": "Flicker", "description": "", "dark": True},
    "colors": {"window": "#1F1F21", "surface": "#2A2A2D", "surface_alt": "#333337",
               "text": "#ECECEC", "text_muted": "#9A9A9F", "accent": "#F5A623",
               "accent_text": "#1A1A1A", "border": "#3C3C41", "video": "#000000",
               "seek_groove": "#4A4A50", "seek_played": "", "seek_handle": "", "focus": "",
               "danger": "#E5534B"},
    "font": {"family": "", "size": 9.5},
    "shape": {"radius": 6, "border_width": 1},
    "icons": {"set": "rounded", "color": "", "size": 20},
    "controls": {"layout": ["play", "stop", "prev", "next", "time", "spacer", "speed",
                            "playlist", "mute", "volume", "fullscreen", "settings"]},
    "seekbar": {"height": 4, "handle": "circle", "handle_size": 12},
    "stylesheet": {"file": "", "inline": ""},
}


class ThemeError(Exception):
    pass


@dataclass
class Theme:
    id: str
    data: dict                         # fully resolved values (BASE + extends chain + own)
    path: Path | None = None           # file it came from (None for plugin themes)
    builtin: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.data["theme"]["name"]

    @property
    def dark(self) -> bool:
        return bool(self.data["theme"]["dark"])

    def color(self, key: str) -> str:
        c = self.data["colors"]
        v = c.get(key, "")
        if v:
            return v
        # Optional colors fall back to related ones.
        return {"seek_played": c["accent"], "seek_handle": c["accent"],
                "focus": c["accent"]}.get(key, "#FF00FF")

    @property
    def folder(self) -> Path | None:
        return self.path.parent if self.path else None


# =========================================================================== loading
def _merge(into: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            _merge(into[k], v)
        else:
            into[k] = v


def parse(text: str, theme_id: str, path: Path | None = None,
          parents: dict[str, dict] | None = None) -> Theme:
    """Parse TOML theme text. ``parents`` maps theme id -> raw dict (for ``extends``)."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ThemeError(f"{theme_id}: not valid TOML ({e})") from None
    data = copy.deepcopy(BASE)
    chain: list[dict] = []
    seen = {theme_id}
    parent = raw.get("theme", {}).get("extends", "")
    while parent:
        if parent in seen:
            raise ThemeError(f"{theme_id}: 'extends' loops back to {parent}")
        seen.add(parent)
        if not parents or parent not in parents:
            raise ThemeError(f"{theme_id}: extends unknown theme '{parent}'")
        chain.append(parents[parent])
        parent = parents[parent].get("theme", {}).get("extends", "")
    for p in reversed(chain):
        _merge(data, p)
    _merge(data, raw)
    theme = Theme(theme_id, data, path)
    _validate(theme)
    return theme


def _validate(t: Theme) -> None:
    d = t.data
    for key in COLOR_KEYS:
        v = d["colors"].get(key, "")
        if v and not _HEX.match(str(v)):
            raise ThemeError(f"{t.id}: colors.{key} = {v!r} is not a #RRGGBB color")
    unknown = set(d["colors"]) - set(COLOR_KEYS)
    if unknown:
        t.warnings.append(f"unknown colors ignored: {', '.join(sorted(unknown))}")
    layout = d["controls"]["layout"]
    if not isinstance(layout, list):
        raise ThemeError(f"{t.id}: controls.layout must be a list")
    bad = [c for c in layout if c not in CONTROL_IDS]
    if bad:
        t.warnings.append(f"unknown controls ignored: {', '.join(map(str, bad))}")
        d["controls"]["layout"] = [c for c in layout if c in CONTROL_IDS]
    if "play" not in d["controls"]["layout"]:
        d["controls"]["layout"].insert(0, "play")     # never lose the play button
        t.warnings.append("controls.layout had no 'play'; added it")
    rows = d["controls"].get("rows")
    if rows is not None:
        if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
            raise ThemeError(f"{t.id}: controls.rows must be a list of lists")
        from flicker.controlbar import clean
        d["controls"]["rows"] = clean(rows, t.warnings)
    if d["seekbar"]["handle"] not in HANDLES:
        raise ThemeError(f"{t.id}: seekbar.handle must be one of {', '.join(HANDLES)}")
    for section, key, lo, hi in (("shape", "radius", 0, 30), ("shape", "border_width", 0, 6),
                                 ("seekbar", "height", 1, 30), ("seekbar", "handle_size", 0, 40),
                                 ("font", "size", 6, 30), ("icons", "size", 12, 48)):
        v = d[section][key]
        if not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ThemeError(f"{t.id}: {section}.{key} must be a number from {lo} to {hi}")
    ic = d["icons"].get("color", "")
    if ic and not _HEX.match(ic):
        raise ThemeError(f"{t.id}: icons.color = {ic!r} is not a #RRGGBB color")


def _theme_files(folder: Path) -> list[tuple[str, Path]]:
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() == ".toml":
            out.append((p.stem.lower(), p))
        elif p.is_dir() and (p / "theme.toml").is_file():
            out.append((p.name.lower(), p / "theme.toml"))
    return out


def user_dir() -> Path:
    d = config_dir() / "themes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def discover(extra_dirs: list[Path] | None = None,
             registered: dict[str, str] | None = None) -> tuple[dict[str, Theme], list[str]]:
    """Load every theme. Returns (themes by id, human-readable problems)."""
    sources: list[tuple[str, Path | None, str, bool]] = []
    for tid, p in _theme_files(BUILTIN_DIR):
        sources.append((tid, p, p.read_text("utf-8"), True))
    for d in [user_dir(), *(extra_dirs or [])]:
        for tid, p in _theme_files(d):
            try:
                sources.append((tid, p, p.read_text("utf-8"), False))
            except OSError as e:
                log.warning("can't read theme %s: %s", p, e)
    for tid, value in (registered or {}).items():
        text, folder = value if isinstance(value, tuple) else (value, None)
        # A plugin theme's "path" points into its folder so icon packs and QSS resolve.
        sources.append((tid, Path(folder) / "theme.toml" if folder else None, text, False))

    raws: dict[str, dict] = {}
    for tid, _p, text, _b in sources:
        try:
            raws[tid] = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            pass   # reported below by parse()
    themes: dict[str, Theme] = {}
    problems: list[str] = []
    for tid, p, text, builtin in sources:
        try:
            t = parse(text, tid, p, raws)
            t.builtin = builtin
            themes[tid] = t
            problems += [f"{tid}: {w}" for w in t.warnings]
        except ThemeError as e:
            problems.append(str(e))
            log.warning("theme skipped: %s", e)
    return themes, problems


# =========================================================================== rendering
def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")

    def ch(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio (1-21). 4.5 is the minimum for normal text."""
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def stylesheet(t: Theme) -> str:
    """Generate the Qt stylesheet for a theme (plus its custom QSS, if any)."""
    c = t.color
    r = int(t.data["shape"]["radius"])
    bw = int(t.data["shape"]["border_width"])
    sb = t.data["seekbar"]
    h, hs = int(sb["height"]), int(sb["handle_size"])
    handle = sb["handle"]
    if handle == "none":
        handle_qss = "width: 0px; margin: 0px;"
    else:
        hw = hs if handle == "circle" else max(4, hs // 3)
        handle_qss = (f"background: {c('seek_handle')}; width: {hw}px; "
                      f"margin: {-(hs - h) // 2}px 0; "
                      f"border-radius: {hw // 2 if handle == 'circle' else 2}px;")
    font = t.data["font"]
    family = f'font-family: "{font["family"]}";' if font["family"] else ""
    qss = f"""
* {{ {family} font-size: {font['size']}pt; }}
QWidget {{ color: {c('text')}; }}
QMainWindow, QDialog, QWidget#Central, QWidget#ControlBar {{ background: {c('window')}; }}
QMenuBar {{ background: {c('window')}; border: none; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: {r}px; background: transparent; }}
QMenuBar::item:selected {{ background: {c('surface_alt')}; }}
QMenu {{ background: {c('surface')}; border: {bw}px solid {c('border')}; padding: 4px;
        border-radius: {r}px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; border-radius: {max(0, r - 2)}px; }}
QMenu::item:selected {{ background: {c('accent')}; color: {c('accent_text')}; }}
QMenu::item:disabled {{ color: {c('text_muted')}; }}
QMenu::separator {{ height: 1px; background: {c('border')}; margin: 4px 8px; }}
QToolTip {{ background: {c('surface')}; color: {c('text')}; border: 1px solid {c('border')};
           padding: 4px; }}
QToolButton {{ background: transparent; border: none; border-radius: {r}px; padding: 4px; }}
QToolButton:hover {{ background: {c('surface_alt')}; }}
QToolButton:pressed, QToolButton:checked {{ background: {_rgba(c('accent'), 0.25)}; }}
QToolButton:focus {{ border: {max(1, bw)}px solid {c('focus')}; }}
QPushButton {{ background: {c('surface')}; border: {bw}px solid {c('border')};
              border-radius: {r}px; padding: 5px 14px; }}
QPushButton:hover {{ border-color: {c('accent')}; }}
QPushButton:pressed {{ background: {c('surface_alt')}; }}
QPushButton:default {{ border: {max(1, bw)}px solid {c('accent')}; }}
QPushButton:focus {{ border: {max(1, bw)}px solid {c('focus')}; }}
QPushButton:disabled, QToolButton:disabled, QLabel:disabled {{ color: {c('text_muted')}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QKeySequenceEdit,
QFontComboBox {{ background: {c('surface')}; border: {bw}px solid {c('border')};
                 border-radius: {r}px; padding: 3px 6px;
                 selection-background-color: {c('accent')}; selection-color: {c('accent_text')}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus,
QTextEdit:focus {{ border: {max(1, bw)}px solid {c('focus')}; }}
QComboBox QAbstractItemView {{ background: {c('surface')}; border: 1px solid {c('border')};
                               selection-background-color: {c('accent')};
                               selection-color: {c('accent_text')}; }}
QAbstractItemView {{ background: {c('surface')}; alternate-background-color: {c('surface_alt')};
                     border: {bw}px solid {c('border')}; border-radius: {r}px;
                     selection-background-color: {c('accent')};
                     selection-color: {c('accent_text')}; outline: none; }}
QHeaderView::section {{ background: {c('window')}; color: {c('text_muted')}; border: none;
                        border-bottom: 1px solid {c('border')}; padding: 4px 6px; }}
QTableCornerButton::section {{ background: {c('window')}; border: none; }}
QTabWidget::pane {{ border: {bw}px solid {c('border')}; border-radius: {r}px; top: -1px; }}
QTabBar::tab {{ background: transparent; padding: 6px 12px; border: none;
                border-bottom: 2px solid transparent; color: {c('text_muted')}; }}
QTabBar::tab:selected {{ color: {c('text')}; border-bottom: 2px solid {c('accent')}; }}
QTabBar::tab:hover {{ color: {c('text')}; }}
QGroupBox {{ border: {bw}px solid {c('border')}; border-radius: {r}px; margin-top: 12px;
             padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
QProgressBar {{ background: {c('surface')}; border: {bw}px solid {c('border')};
                border-radius: {r}px; text-align: center; min-height: 14px; }}
QProgressBar::chunk {{ background: {c('accent')}; border-radius: {max(0, r - 1)}px; }}
QSlider::groove:horizontal {{ height: 4px; background: {c('seek_groove')}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c('accent')}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c('seek_handle')}; width: 12px; margin: -4px 0;
                              border-radius: 6px; }}
QSlider::groove:vertical {{ width: 4px; background: {c('seek_groove')}; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: {c('accent')}; border-radius: 2px; }}
QSlider::handle:vertical {{ background: {c('seek_handle')}; height: 12px; margin: 0 -4px;
                            border-radius: 6px; }}
QSlider#SeekBar {{ min-height: {max(hs, h) + 6}px; }}
QSlider#SeekBar::groove:horizontal {{ height: {h}px; background: {c('seek_groove')};
                                      border-radius: {h // 2}px; }}
QSlider#SeekBar::sub-page:horizontal {{ background: {c('seek_played')};
                                        border-radius: {h // 2}px; }}
QSlider#SeekBar::handle:horizontal {{ {handle_qss} }}
QSlider#SeekBar::handle:horizontal:disabled, QSlider#SeekBar::sub-page:horizontal:disabled
{{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {c('border')}; border-radius: 4px; min-height: 24px;
                               margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {c('border')}; border-radius: 4px;
                                 min-width: 24px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: {c('border')}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
#EmptyState {{ background: {c('window')}; }}
#EmptyState QLabel {{ color: {c('text_muted')}; }}
#EmptyState QLabel#EmptyHint {{ font-size: {round(font['size'] * 1.6, 1)}pt; }}
#EmptyState QListWidget {{ background: transparent; border: none; color: {c('text')}; }}
#EmptyState QListWidget::item {{ padding: 4px 8px; border-radius: {r}px; }}
#EmptyState QListWidget::item:hover {{ background: {c('surface_alt')}; }}
#FullscreenBar {{ background: {_rgba(c('window'), 0.93)}; border-radius: {r * 2}px; }}
#SeekPreview {{ background: {c('surface')}; border: 1px solid {c('border')};
                border-radius: {r}px; }}
#SeekPreview QLabel {{ color: {c('text')}; background: transparent; border: none; }}
#VideoSurface {{ background: {c('video')}; }}
"""
    extra = []
    ss = t.data["stylesheet"]
    if ss.get("file") and t.folder:
        qss_path = (t.folder / ss["file"]).resolve()
        if qss_path.is_file() and t.folder.resolve() in qss_path.parents:
            extra.append(qss_path.read_text("utf-8"))
        else:
            t.warnings.append(f"stylesheet file not found: {ss['file']}")
    if ss.get("inline"):
        extra.append(ss["inline"])
    return qss + "\n".join(extra)


def palette(t: Theme):
    """QPalette for the Fusion style (covers widgets the stylesheet doesn't)."""
    from PySide6.QtGui import QColor, QPalette
    c = lambda k: QColor(t.color(k))
    p = QPalette()
    R = QPalette.ColorRole
    for role, key in ((R.Window, "window"), (R.WindowText, "text"), (R.Base, "surface"),
                      (R.AlternateBase, "surface_alt"), (R.Text, "text"), (R.Button, "surface"),
                      (R.ButtonText, "text"), (R.Highlight, "accent"),
                      (R.HighlightedText, "accent_text"), (R.ToolTipBase, "surface"),
                      (R.ToolTipText, "text"), (R.PlaceholderText, "text_muted"),
                      (R.Link, "accent"), (R.Mid, "border"), (R.Dark, "border"),
                      (R.Midlight, "surface_alt"), (R.Light, "surface_alt"),
                      (R.Shadow, "video"), (R.BrightText, "danger")):
        p.setColor(role, c(key))
    for role in (R.WindowText, R.Text, R.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, c("text_muted"))
    return p
