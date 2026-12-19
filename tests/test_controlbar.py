"""Control bar catalogue, layout clean-up and the Customize Controls dialog."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from flicker import controlbar as cb  # noqa: E402
from flicker.app import shortcuts  # noqa: E402
from flicker.themes import icons, parse  # noqa: E402


def test_every_button_has_an_icon_and_a_real_action():
    for item in cb.ITEMS:
        if item.icon:
            assert item.icon in icons.ICON_IDS, item.id
            assert icons.svg(item.icon, "#fff").startswith("<svg"), item.id
        if item.action:
            assert item.action in shortcuts.DEFAULTS, item.id
        if item.kind == "button":
            assert item.icon and item.action, item.id


def test_clean_drops_unknown_and_duplicates_but_keeps_repeatable_helpers():
    warnings = []
    rows = cb.clean([["play", "rocket", "play", "spacer", "volume", "spacer"], [], "x",
                     ["seekbar", "volume"]], warnings)
    assert rows == [["play", "spacer", "volume", "spacer"], ["seekbar"]]
    assert "rocket" in warnings[0]


def test_clean_merges_extra_rows_and_survives_garbage():
    rows = cb.clean([["play"], ["stop"], ["next"], ["prev"]])
    assert rows == [["play"], ["stop"], ["next", "prev"]]
    assert cb.clean("nonsense") == [] and cb.clean(None) == []


def test_theme_rows_put_the_seek_bar_on_top_unless_placed():
    assert cb.theme_rows({"layout": ["play", "time"]}) == [["seekbar"], ["play", "time"]]
    assert cb.theme_rows({"layout": ["play", "seekbar"]}) == [["play", "seekbar"]]
    assert cb.theme_rows({"layout": ["play"], "rows": [["elapsed", "seekbar"], ["play"]]}) \
        == [["elapsed", "seekbar"], ["play"]]


def test_user_layout_wins_unless_empty():
    theme = {"layout": ["play"]}
    assert cb.effective_rows(theme, [["stop", "play"]]) == [["stop", "play"]]
    assert cb.effective_rows(theme, [[], ["bogus"]]) == [["seekbar"], ["play"]]
    assert cb.effective_rows(theme, None) == [["seekbar"], ["play"]]


def test_presets_are_valid_and_mini_keeps_essentials():
    for name, rows in cb.PRESETS.items():
        assert cb.clean(rows) == rows, name
    mini = cb.mini_rows(cb.PRESETS["Power user"])
    assert "frame-next" not in sum(mini, []) and "play" in sum(mini, [])


def test_theme_accepts_rows_and_new_ids():
    t = parse('[controls]\nlayout = ["play", "loop", "shuffle"]\n'
              'rows = [["elapsed", "seekbar", "remaining"], ["play", "rocket"]]', "r")
    assert t.data["controls"]["layout"] == ["play", "loop", "shuffle"]
    assert t.data["controls"]["rows"] == [["elapsed", "seekbar", "remaining"], ["play"]]
    assert any("rocket" in w for w in t.warnings)


# ------------------------------------------------------------------ dialog
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class _Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value):
        self[key] = value


class _FakeMain:
    """Just what the dialog uses from MainWindow."""

    def __init__(self, user=None):
        from flicker.themes.manager import manager
        self.themes = manager()
        self.cfg = _Cfg({"ui.controls": user})

    def _theme_controls(self):
        return {"layout": ["play", "stop", "time", "spacer", "volume"]}

    def theme_icon_size(self):
        return 20

    def control_layout(self):
        return cb.effective_rows(self._theme_controls(), self.cfg.get("ui.controls"))


def _dialog(qapp, user=None):
    from PySide6.QtWidgets import QWidget
    from flicker.app.customize_controls import CustomizeControlsDialog
    main = _FakeMain(user)
    parent = QWidget()                  # the dialog's parent must be a real widget
    parent.themes, parent.cfg = main.themes, main.cfg
    for name in ("_theme_controls", "theme_icon_size", "control_layout"):
        setattr(parent, name, getattr(main, name))
    d = CustomizeControlsDialog(parent)
    seen = []
    d.changed.connect(lambda rows, size: seen.append((rows, size)))
    return d, seen, parent


def test_dialog_starts_from_theme_and_edits_emit_custom_rows(qapp):
    d, seen, _p = _dialog(qapp)
    assert d.layout_rows()[:2] == [["seekbar"], ["play", "stop", "time", "spacer", "volume"]]
    assert d.result_rows() is None                       # untouched = follow the theme
    d.active_row = d.rows[1]
    d.drop({"id": "loop", "source": "palette"}, d.rows[1], 1)
    assert seen[-1][0] == [["seekbar"], ["play", "loop", "stop", "time", "spacer", "volume"]]
    # single-use items can't be added twice; helpers can
    d.drop({"id": "loop", "source": "palette"}, d.rows[1], 0)
    d.drop({"id": "spacer", "source": "palette"}, d.rows[1], 0)
    assert d.layout_rows()[1].count("loop") == 1 and d.layout_rows()[1].count("spacer") == 2


def test_dialog_moves_between_rows_and_removes(qapp):
    d, seen, _p = _dialog(qapp, [["seekbar"], ["play", "stop", "volume"]])
    d.drop({"id": "play", "source": "row2", "index": 0}, d.rows[0], 0)   # row 2 -> row 1
    assert d.layout_rows()[:2] == [["play", "seekbar"], ["stop", "volume"]]
    d.drop({"id": "volume", "source": "row2", "index": 1}, d.rows[1], 0)  # reorder in row
    assert d.layout_rows()[1] == ["volume", "stop"]
    d.remove_item(d.rows[1], 1)
    assert seen[-1][0] == [["play", "seekbar"], ["volume"]]


def test_dialog_presets_reset_and_icon_size(qapp):
    d, seen, _p = _dialog(qapp, [["play"]])
    d.preset.setCurrentIndex(d.preset.findData("Minimal"))
    d._preset_chosen(0)
    assert seen[-1][0] == cb.PRESETS["Minimal"]
    d.size_box.setCurrentIndex(d.size_box.findData(32))
    assert seen[-1][1] == 32
    d.reset()
    assert seen[-1] == (None, 0)
