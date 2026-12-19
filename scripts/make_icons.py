"""Regenerate every icon file from the hand-written logo SVGs.

    python scripts/make_icons.py

Inputs  (assets/logo/):
    flicker.svg        full logo (40 px and up)
    flicker-small.svg  tuned for 16-32 px
    flicker-mono.svg   one colour (white), for the system tray

Outputs (assets/icons/):
    flicker.ico                     Windows: 16, 20, 24, 32, 40, 48, 64, 128, 256 px
    flicker.icns                    macOS: 16 ... 1024 px
    png/flicker-<size>.png          Linux / general: 16 32 48 64 128 256 512
    tray/tray-white-<size>.png      tray icon for dark taskbars (16 20 24 32 48)
    tray/tray-black-<size>.png      tray icon for light taskbars
    logo/flicker-512.png            (in assets/logo) used by the Windows 11 menu package

Only needs PySide6 (renders the SVG) and Pillow (writes .ico/.icns), which Flicker
already depends on. The outputs are committed, so builds don't need to run this.
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "assets" / "logo"
OUT = ROOT / "assets" / "icons"
SMALL_MAX = 32               # sizes up to this use flicker-small.svg
PNG_SIZES = (16, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
TRAY_SIZES = (16, 20, 24, 32, 48)


def render(svg_text: str, size: int):
    """SVG text -> Pillow RGBA image of size x size."""
    from PIL import Image
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("invalid SVG")
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def logo_for(size: int, full: str, small: str):
    return render(small if size <= SMALL_MAX else full, size)


def main() -> int:
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841
    full = (LOGO / "flicker.svg").read_text("utf-8")
    small = (LOGO / "flicker-small.svg").read_text("utf-8")
    mono = (LOGO / "flicker-mono.svg").read_text("utf-8")
    (OUT / "png").mkdir(parents=True, exist_ok=True)
    (OUT / "tray").mkdir(parents=True, exist_ok=True)

    for s in PNG_SIZES:
        logo_for(s, full, small).save(OUT / "png" / f"flicker-{s}.png", optimize=True)
    render(full, 512).save(LOGO / "flicker-512.png", optimize=True)

    # .ico: every size drawn separately (Pillow would otherwise just downscale one).
    ico_images = [logo_for(s, full, small) for s in ICO_SIZES]
    ico_images[-1].save(OUT / "flicker.ico", format="ICO",
                        sizes=[(s, s) for s in ICO_SIZES], append_images=ico_images[:-1])

    # .icns: Pillow builds the standard sizes from the largest image we give it.
    render(full, 1024).save(OUT / "flicker.icns", format="ICNS",
                            append_images=[logo_for(s, full, small)
                                           for s in (16, 32, 64, 128, 256, 512)])

    black = mono.replace("#FFFFFF", "#000000")
    for s in TRAY_SIZES:
        render(mono, s).save(OUT / "tray" / f"tray-white-{s}.png", optimize=True)
        render(black, s).save(OUT / "tray" / f"tray-black-{s}.png", optimize=True)

    for f in sorted(OUT.rglob("*")):
        if f.is_file():
            print(f"{f.relative_to(ROOT)}  ({f.stat().st_size // 1024 or 1} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
