"""Logo, generated icons, About dialog and debug info."""
import os
import sys
from pathlib import Path

import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "assets" / "icons"
LOGO = ROOT / "assets" / "logo"
AMBER, CREAM = (0xF5, 0xA6, 0x23), (0xFF, 0xF3, 0xDA)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_generated_icon_files_exist_with_all_sizes():
    ico = Image.open(ICONS / "flicker.ico")
    assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(ico.info["sizes"])
    assert Image.open(ICONS / "flicker.icns").format == "ICNS"
    for s in (16, 32, 48, 64, 128, 256, 512):
        assert Image.open(ICONS / "png" / f"flicker-{s}.png").size == (s, s)
    for colour in ("white", "black"):
        for s in (16, 24, 32):
            assert (ICONS / "tray" / f"tray-{colour}-{s}.png").exists()
    assert (LOGO / "flicker-512.png").exists()


def _colours(img):
    px = list(img.convert("RGBA").get_flattened_data())
    near = lambda c, t: all(abs(a - b) < 24 for a, b in zip(c[:3], t)) and c[3] > 200
    return (sum(near(p, AMBER) for p in px), sum(near(p, CREAM) for p in px),
            sum(p[3] == 0 for p in px))


@pytest.mark.parametrize("size", [16, 32, 256])
def test_logo_keeps_both_shapes_at_every_size(size):
    """The flame must still be visible inside the triangle, even at 16 px."""
    amber, cream, clear = _colours(Image.open(ICONS / "png" / f"flicker-{size}.png"))
    total = size * size
    assert amber > total * 0.20          # the triangle is the main shape (edges are AA)
    assert cream > total * 0.04          # the flame survives
    assert clear > total * 0.15          # transparent background around the triangle


def test_tray_icon_has_the_flame_cut_out():
    img = Image.open(ICONS / "tray" / "tray-white-32.png").convert("RGBA")
    centre = img.getpixel((11, 16))      # inside the flame
    edge = img.getpixel((7, 16))         # inside the triangle body, left of the flame
    assert centre[3] < 60 and edge[3] > 200 and edge[:3] == (255, 255, 255)


def test_svgs_are_valid_and_self_contained(qapp):
    from PySide6.QtSvg import QSvgRenderer
    for name in ("flicker.svg", "flicker-small.svg", "flicker-mono.svg"):
        text = (LOGO / name).read_text("utf-8")
        assert "http" not in text.replace("http://www.w3.org/2000/svg", "")   # no links
        assert QSvgRenderer(str(LOGO / name)).isValid()


def test_branding_icons_load(qapp):
    from flicker import branding
    assert not branding.app_icon().isNull()
    assert not branding.tray_icon().isNull()
    pm = branding.logo_pixmap(96, 2.0)
    assert pm.width() == 192 and pm.devicePixelRatio() == 2.0


def test_debug_info_is_useful_and_private(qapp, monkeypatch):
    from flicker import debuginfo
    from flicker.paths import config_dir
    log = config_dir() / "flicker.log"
    home = str(Path.home())
    log.write_text(f"2026 WARNING x: something odd with {home}\\Videos\\secret.mkv\n"
                   "2026 INFO x: fine\n", "utf-8")
    report = debuginfo.collect(player_versions={"libmpv": "mpv v0.40"}, hwdec="d3d11va",
                               theme="midnight", plugins={"sleep-timer": "running"},
                               ffmpeg="7.1-test")
    for expected in ("Flicker 0.", "Python:", "UI: Qt", "libmpv: mpv v0.40",
                     "FFmpeg (tools): 7.1-test", "d3d11va", "Theme: midnight",
                     "sleep-timer (running)", "Recent warnings (1)", "something odd"):
        assert expected in report, expected
    assert home not in report and "~\\Videos" in report       # user folder hidden
    assert "INFO" not in report


def test_about_dialog_copies_report(qapp):
    from PySide6.QtGui import QGuiApplication
    from flicker.app.about import AboutDialog
    import time
    d = AboutDialog(gather=lambda: {"ffmpeg": "x", "theme": "classic"})
    d._copy()
    end = time.monotonic() + 10
    while not hasattr(d, "last_report") and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.02)
    assert "Theme: classic" in d.last_report
    if sys.platform == "win32":
        assert "Theme: classic" in QGuiApplication.clipboard().text()
    d.close()
