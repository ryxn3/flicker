"""Theme loading, inheritance, validation, accessibility and icons."""
import os
import tomllib

import pytest

from flicker import themes
from flicker.themes import icons

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

BUILTINS = ("flicker-dark", "flicker-light", "midnight", "classic", "high-contrast")


@pytest.fixture()
def catalogue():
    ts, problems = themes.discover()
    return ts, problems


def test_all_builtins_load_without_problems(catalogue):
    ts, problems = catalogue
    assert set(BUILTINS) <= set(ts)
    assert problems == []
    assert ts["flicker-dark"].color("accent").upper() == "#F5A623"      # amber default
    assert ts["midnight"].color("window") == "#050507"                    # near black
    assert not ts["flicker-light"].dark and ts["high-contrast"].dark


@pytest.mark.parametrize("tid", BUILTINS)
def test_text_is_readable(catalogue, tid):
    """WCAG: 4.5:1 for text everywhere; 7:1 for High Contrast."""
    t = catalogue[0][tid]
    minimum = 7 if tid == "high-contrast" else 4.5
    for fg, bg in (("text", "window"), ("text", "surface"), ("text_muted", "window"),
                   ("accent_text", "accent")):
        assert themes.contrast(t.color(fg), t.color(bg)) >= minimum, (tid, fg, bg)
    # Progress/handle graphics: 3:1 against the window (WCAG non-text contrast).
    assert themes.contrast(t.color("seek_played"), t.color("window")) >= 3, tid


def test_stylesheet_and_palette_build(catalogue):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    for t in catalogue[0].values():
        qss = themes.stylesheet(t)
        assert t.color("accent") in qss and "#SeekBar" in qss
        assert themes.palette(t).highlight().color().name().upper() == t.color("accent").upper()


def test_example_theme_is_valid_and_fully_commented(catalogue):
    text = themes.EXAMPLE_FILE.read_text("utf-8")
    raws = {k: tomllib.loads(v.path.read_text("utf-8")) for k, v in catalogue[0].items()}
    t = themes.parse(text, "example", themes.EXAMPLE_FILE, raws)
    assert t.name == "Sunset" and t.warnings == []
    assert t.data["controls"]["layout"][:3] == ["prev", "play", "next"]
    # Every documented section is present in the example.
    for section in ("[theme]", "[colors]", "[font]", "[shape]", "[icons]", "[controls]",
                    "[seekbar]", "[stylesheet]"):
        assert section in text
    assert text.count("#") > 60          # it really is commented


def test_extends_inherits_and_overrides():
    parent = {"theme": {"name": "P"}, "colors": {"accent": "#112233", "text": "#FFFFFF"}}
    t = themes.parse('[theme]\nname = "Child"\nextends = "p"\n[colors]\naccent = "#445566"\n',
                     "child", parents={"p": parent})
    assert t.color("accent") == "#445566" and t.color("text") == "#FFFFFF"
    assert t.color("window") == themes.BASE["colors"]["window"]   # from the base theme
    assert t.color("seek_played") == "#445566"                    # optional -> accent


@pytest.mark.parametrize("text,msg", [
    ("[colors\nbad", "not valid TOML"),
    ('[colors]\naccent = "orange"', "#RRGGBB"),
    ('[seekbar]\nhandle = "star"', "seekbar.handle"),
    ('[shape]\nradius = 99', "shape.radius"),
    ('[theme]\nextends = "nope"', "unknown theme"),
    ('[controls]\nlayout = "play"', "must be a list"),
])
def test_invalid_themes_are_rejected(text, msg):
    with pytest.raises(themes.ThemeError, match=msg):
        themes.parse(text, "bad")


def test_extends_loop_detected():
    a = {"theme": {"extends": "b"}}
    b = {"theme": {"extends": "a"}}
    with pytest.raises(themes.ThemeError, match="loops"):
        themes.parse('[theme]\nextends = "a"', "a", parents={"a": a, "b": b})


def test_unknown_controls_are_dropped_with_warning():
    t = themes.parse('[controls]\nlayout = ["volume", "rocket"]', "w")
    assert t.data["controls"]["layout"] == ["play", "volume"]   # play is never lost
    assert any("rocket" in w for w in t.warnings)


def test_user_themes_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(themes, "user_dir", lambda: tmp_path)
    (tmp_path / "mine.toml").write_text('[theme]\nname = "Mine"\nextends = "midnight"\n',
                                        "utf-8")
    pack = tmp_path / "packed"
    (pack / "icons").mkdir(parents=True)
    (pack / "theme.toml").write_text('[theme]\nname = "Packed"\n[icons]\nset = "icons"\n',
                                     "utf-8")
    (pack / "icons" / "play.svg").write_text(
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="currentColor"/></svg>',
        "utf-8")
    (tmp_path / "broken.toml").write_text('[colors]\naccent = "nope"', "utf-8")
    ts, problems = themes.discover()
    assert ts["mine"].color("accent") == ts["midnight"].color("accent")
    assert not ts["mine"].builtin and ts["midnight"].builtin
    assert any("broken" in p for p in problems) and "broken" not in ts
    # Custom icon pack: currentColor replaced; missing icons fall back to built-ins.
    assert 'fill="#ABCDEF"' in icons.svg("play", "#ABCDEF", "icons", ts["packed"].folder)
    assert icons.svg("stop", "#ABCDEF", "icons", ts["packed"].folder) == \
        icons.svg("stop", "#ABCDEF", "rounded")       # not in the pack: built-in fallback


def test_icon_pack_cannot_escape_its_folder(tmp_path):
    svg = icons.svg("play", "#000000", "../../windows", tmp_path)
    assert "<path" in svg                     # fell back to the built-in icon


@pytest.mark.parametrize("icon_set", icons.BUILTIN_SETS)
def test_builtin_icons_render(icon_set):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    for icon_id in icons.ICON_IDS:
        r = QSvgRenderer(QByteArray(icons.svg(icon_id, "#123456", icon_set).encode()))
        assert r.isValid(), (icon_set, icon_id)
        assert not icons.qicon(icon_id, "#123456", "#777777", icon_set).isNull()


def test_contrast_maths():
    assert round(themes.contrast("#000000", "#FFFFFF"), 1) == 21.0
    assert themes.contrast("#777777", "#777777") == 1.0


def test_manager_switches_live_and_window_follows(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from flicker.themes.manager import ThemeManager
    app = QApplication.instance() or QApplication([])
    tm = ThemeManager()
    seen = []
    tm.changed.connect(lambda t: seen.append(t.id))
    tm.apply("classic")
    assert app.palette().window().color().name().upper() == "#D4D0C8"
    assert "#0A246A" in app.styleSheet()
    tm.apply("does-not-exist")                      # unknown -> default, never a crash
    assert seen == ["classic", "flicker-dark"]
    tm.configure("classic", True, "flicker-light", "midnight")
    assert tm.current.id in ("flicker-light", "midnight")   # follows the OS scheme
    tm.register("plugin-theme", '[theme]\nname = "From plugin"\nextends = "midnight"\n')
    assert tm.get("plugin-theme").name == "From plugin"
