"""Themeable icons: small SVGs coloured at runtime.

Built-in sets: "rounded" (filled, soft corners), "outline" (line icons) and "square"
(sharp corners, for retro themes). A theme can instead point ``icons.set`` at a folder
of SVG files named like the ids below; ``currentColor`` in them becomes the icon colour.
"""
from __future__ import annotations

from pathlib import Path

ICON_IDS = ("play", "pause", "stop", "prev", "next", "volume", "muted", "playlist",
            "fullscreen", "fullscreen_exit", "settings",
            # Optional control bar buttons (View -> Customize Controls)
            "seek_back", "seek_fwd", "frame_prev", "frame_next", "restart", "chapter_prev",
            "chapter_next", "loop", "loop_one", "shuffle", "ab_loop", "slower", "faster",
            "audio_track", "subtitles", "mini", "on_top", "effects", "screenshot", "rotate",
            "aspect", "open", "info")
BUILTIN_SETS = ("rounded", "outline", "square")

# Each icon: list of (kind, svg-element-without-paint). kind "fill" shapes become
# outlines in the "outline" set; "line" shapes are always strokes.
_SHAPES: dict[str, list[tuple[str, str]]] = {
    "play": [("fill", '<path d="M8 5.6v12.8a1 1 0 0 0 1.5.86l10.3-6.4a1 1 0 0 0 0-1.72'
                      'L9.5 4.74A1 1 0 0 0 8 5.6z"/>')],
    "pause": [("fill", '<rect x="6" y="5" width="4" height="14" rx="1.2"/>'),
              ("fill", '<rect x="14" y="5" width="4" height="14" rx="1.2"/>')],
    "stop": [("fill", '<rect x="6" y="6" width="12" height="12" rx="2"/>')],
    "prev": [("fill", '<rect x="5" y="5.5" width="2.6" height="13" rx="1"/>'),
             ("fill", '<path d="M19 6.3v11.4a1 1 0 0 1-1.55.84L9.3 12.84a1 1 0 0 1 0-1.68'
                      'l8.15-5.7A1 1 0 0 1 19 6.3z"/>')],
    "next": [("fill", '<rect x="16.4" y="5.5" width="2.6" height="13" rx="1"/>'),
             ("fill", '<path d="M5 6.3v11.4a1 1 0 0 0 1.55.84l8.15-5.7a1 1 0 0 0 0-1.68'
                      'L6.55 5.46A1 1 0 0 0 5 6.3z"/>')],
    "volume": [("fill", '<path d="M3.5 9.6v4.8a1 1 0 0 0 1 1h2.9l4.4 3.7a1 1 0 0 0 1.7-.77'
                        'V5.67a1 1 0 0 0-1.7-.77L7.4 8.6H4.5a1 1 0 0 0-1 1z"/>'),
               ("line", '<path d="M16.3 8.8a4.6 4.6 0 0 1 0 6.4M18.9 6.3a8.2 8.2 0 0 1 0 11.4"/>')],
    "muted": [("fill", '<path d="M3.5 9.6v4.8a1 1 0 0 0 1 1h2.9l4.4 3.7a1 1 0 0 0 1.7-.77'
                       'V5.67a1 1 0 0 0-1.7-.77L7.4 8.6H4.5a1 1 0 0 0-1 1z"/>'),
              ("line", '<path d="M16 9.5l5 5M21 9.5l-5 5"/>')],
    "playlist": [("line", '<path d="M4 6.5h12M4 11.5h12M4 16.5h7"/>'),
                 ("fill", '<path d="M15 14v6.2a.6.6 0 0 0 .9.5l5-3.1a.6.6 0 0 0 0-1L15.9 13.5'
                          'a.6.6 0 0 0-.9.5z"/>')],
    "fullscreen": [("line", '<path d="M4 9V5.5A1.5 1.5 0 0 1 5.5 4H9M15 4h3.5A1.5 1.5 0 0 1 '
                            '20 5.5V9M20 15v3.5a1.5 1.5 0 0 1-1.5 1.5H15M9 20H5.5A1.5 1.5 0 0 1 '
                            '4 18.5V15"/>')],
    "fullscreen_exit": [("line", '<path d="M9 4v3.5A1.5 1.5 0 0 1 7.5 9H4M20 9h-3.5A1.5 1.5 0 '
                                 '0 1 15 7.5V4M15 20v-3.5a1.5 1.5 0 0 1 1.5-1.5H20M4 15h3.5A1.5 '
                                 '1.5 0 0 1 9 16.5V20"/>')],
    "settings": [("line", '<path d="M4 7h8M16 7h4M4 17h3M11 17h9"/>'),
                 ("line", '<circle cx="14" cy="7" r="2.2"/>'),
                 ("line", '<circle cx="9" cy="17" r="2.2"/>')],
    "seek_back": [("fill", '<path d="M11 6.5v11a.8.8 0 0 1-1.3.6L3.4 12.6a.8.8 0 0 1 0-1.2'
                           'l6.3-5.5A.8.8 0 0 1 11 6.5z"/>'),
                  ("fill", '<path d="M20 6.5v11a.8.8 0 0 1-1.3.6l-6.3-5.5a.8.8 0 0 1 0-1.2'
                           'l6.3-5.5A.8.8 0 0 1 20 6.5z"/>')],
    "seek_fwd": [("fill", '<path d="M4 6.5v11a.8.8 0 0 0 1.3.6l6.3-5.5a.8.8 0 0 0 0-1.2'
                          'L5.3 5.9A.8.8 0 0 0 4 6.5z"/>'),
                 ("fill", '<path d="M13 6.5v11a.8.8 0 0 0 1.3.6l6.3-5.5a.8.8 0 0 0 0-1.2'
                          'l-6.3-5.5A.8.8 0 0 0 13 6.5z"/>')],
    "frame_prev": [("line", '<rect x="11.5" y="6" width="9" height="12" rx="1"/>'),
                   ("line", '<path d="M8 8.5L4.5 12 8 15.5"/>')],
    "frame_next": [("line", '<rect x="3.5" y="6" width="9" height="12" rx="1"/>'),
                   ("line", '<path d="M16 8.5l3.5 3.5-3.5 3.5"/>')],
    "restart": [("line", '<path d="M5 12a7 7 0 1 0 2.05-4.95M5.5 4v4h4"/>'),
                ("fill", '<path d="M10.5 9.6v4.8a.5.5 0 0 0 .77.42l3.6-2.4a.5.5 0 0 0 0-.84'
                         'l-3.6-2.4a.5.5 0 0 0-.77.42z"/>')],
    "chapter_prev": [("line", '<path d="M19.5 5v14M4.5 5v14"/>'),
                     ("fill", '<path d="M15.5 7.3v9.4a.8.8 0 0 1-1.25.66l-6.7-4.7a.8.8 0 0 1 '
                              '0-1.32l6.7-4.7a.8.8 0 0 1 1.25.66z"/>')],
    "chapter_next": [("line", '<path d="M4.5 5v14M19.5 5v14"/>'),
                     ("fill", '<path d="M8.5 7.3v9.4a.8.8 0 0 0 1.25.66l6.7-4.7a.8.8 0 0 0 '
                              '0-1.32l-6.7-4.7a.8.8 0 0 0-1.25.66z"/>')],
    "loop": [("line", '<path d="M4 11V9.5A2.5 2.5 0 0 1 6.5 7H19M16 4l3 3-3 3M20 13v1.5'
                      'A2.5 2.5 0 0 1 17.5 17H5M8 20l-3-3 3-3"/>')],
    "loop_one": [("line", '<path d="M4 11V9.5A2.5 2.5 0 0 1 6.5 7H19M16 4l3 3-3 3M20 13v1.5'
                          'A2.5 2.5 0 0 1 17.5 17H5M8 20l-3-3 3-3"/>'),
                 ("line", '<path d="M11 11l1.5-1v4.5"/>')],
    "shuffle": [("line", '<path d="M4 7h3.5c2 0 3 1 4.2 3l1.6 3c1.2 2 2.2 3 4.2 3H20M4 17h3.5'
                         'c1.4 0 2.3-.5 3.1-1.5M13.4 8.5c.8-1 1.7-1.5 3.1-1.5H20M17.5 4.5L20 7'
                         'l-2.5 2.5M17.5 14.5L20 17l-2.5 2.5"/>')],
    "ab_loop": [("line", '<path d="M3.5 18L7 6l3.5 12M4.8 14h4.4"/>'),
                ("line", '<path d="M14 6h3a3 3 0 0 1 0 6h-3zM14 12h3.5a3 3 0 0 1 0 6H14z"/>')],
    "slower": [("line", '<path d="M4.5 16.5a8 8 0 1 1 15 0M12 14.5L8 10.5"/>'),
               ("fill", '<circle cx="12" cy="14.5" r="1.8"/>')],
    "faster": [("line", '<path d="M4.5 16.5a8 8 0 1 1 15 0M12 14.5l4-4"/>'),
               ("fill", '<circle cx="12" cy="14.5" r="1.8"/>')],
    "audio_track": [("line", '<path d="M10 17V6.5l10-2V15"/>'),
                    ("fill", '<circle cx="7.5" cy="17" r="2.5"/>'),
                    ("fill", '<circle cx="17.5" cy="15" r="2.5"/>')],
    "subtitles": [("line", '<rect x="3" y="5" width="18" height="14" rx="2"/>'),
                  ("line", '<path d="M6.5 12.5h4M13 12.5h4.5M6.5 15.5h7M16 15.5h1.5"/>')],
    "mini": [("line", '<rect x="3" y="5" width="18" height="14" rx="2"/>'),
             ("fill", '<rect x="12" y="11.5" width="6.5" height="5" rx="1"/>')],
    "on_top": [("line", '<path d="M9 4h6M10 4v6l-3 4h10l-3-4V4M12 14v6"/>')],
    "effects": [("line", '<path d="M6 4v4M6 12v8M12 4v10M12 18v2M18 4v2M18 10v10"/>'),
                ("line", '<circle cx="6" cy="10" r="2"/>'),
                ("line", '<circle cx="12" cy="16" r="2"/>'),
                ("line", '<circle cx="18" cy="8" r="2"/>')],
    "screenshot": [("line", '<path d="M4 8.5A1.5 1.5 0 0 1 5.5 7h2.3l1.4-2h5.6l1.4 2h2.3'
                            'A1.5 1.5 0 0 1 20 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 '
                            '4 17.5z"/>'),
                   ("line", '<circle cx="12" cy="13" r="3.2"/>')],
    "rotate": [("line", '<path d="M19 12a7 7 0 1 1-2.05-4.95M18.5 4v4h-4"/>')],
    "aspect": [("line", '<rect x="3" y="6" width="18" height="12" rx="2"/>'),
               ("line", '<path d="M7 11.5V9.5h2.5M17 12.5v2h-2.5"/>')],
    "open": [("line", '<path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l2 2h8a1.5 1.5 0 0 1 1.5 1.5v8'
                      'A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z"/>')],
    "info": [("line", '<circle cx="12" cy="12" r="8.5"/>'),
             ("line", '<path d="M12 11v5.5"/>'),
             ("fill", '<circle cx="12" cy="7.8" r="1.2"/>')],
}


def svg(icon_id: str, color: str, icon_set: str = "rounded", theme_dir: Path | None = None) -> str:
    """SVG text for an icon in the given colour and set."""
    if icon_set not in BUILTIN_SETS and theme_dir is not None:
        custom = (theme_dir / icon_set / f"{icon_id}.svg").resolve()
        if custom.is_file() and theme_dir.resolve() in custom.parents:
            return custom.read_text("utf-8").replace("currentColor", color)
        icon_set = "rounded"          # missing file in the pack: fall back per icon
    parts = []
    for kind, element in _SHAPES[icon_id]:
        if icon_set == "square":
            element = (element.replace('rx="1.2"', 'rx="0"').replace('rx="2"', 'rx="0"')
                       .replace('rx="1"', 'rx="0"'))
        if kind == "line" or icon_set == "outline":
            paint = (f'fill="none" stroke="{color}" stroke-width="{1.8 if kind == "fill" else 2}" '
                     f'stroke-linecap="{"square" if icon_set == "square" else "round"}" '
                     f'stroke-linejoin="{"miter" if icon_set == "square" else "round"}"')
        else:
            paint = f'fill="{color}"'
        parts.append(element.replace("/>", f" {paint}/>", 1))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            + "".join(parts) + "</svg>")


def qicon(icon_id: str, color: str, disabled_color: str, icon_set: str = "rounded",
          theme_dir: Path | None = None, size: int = 20):
    """QIcon with normal + disabled pixmaps at 1x and 2x (sharp on HiDPI screens)."""
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    icon = QIcon()
    for mode, col in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, disabled_color)):
        renderer = QSvgRenderer(QByteArray(svg(icon_id, col, icon_set, theme_dir).encode()))
        for scale in (1, 2):
            pm = QPixmap(size * scale, size * scale)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(p, QRectF(0, 0, size * scale, size * scale))
            p.end()
            pm.setDevicePixelRatio(scale)
            icon.addPixmap(pm, mode)
    return icon
