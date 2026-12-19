"""Circular right-click menu: geometry, clicking, keyboard, and the opt-in setting."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from flicker.app import radial_menu as rm  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    for w in app.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.processEvents()


def test_slice_geometry():
    assert rm.slice_at(0, 0, 8) == -1                      # centre button
    assert rm.slice_at(0, -100, 8) == 0                    # straight up = first slice
    assert rm.slice_at(100, 0, 8) == 2                     # right
    assert rm.slice_at(0, 100, 8) == 4                     # down
    assert rm.slice_at(-100, 0, 8) == 6                    # left
    assert rm.slice_at(70, -70, 8) == 1                    # up-right
    assert rm.slice_at(0, -(rm.OUTER + 5), 8) == -2        # outside the ring


def _menu(calls):
    items = [rm.RadialItem(str(i), None, lambda i=i: calls.append(i)) for i in range(8)]
    center = rm.RadialItem("Play", None, lambda: calls.append("center"))
    colors = {"surface": "#222", "surface_alt": "#333", "text": "#eee", "text_muted": "#999",
              "accent": "#f5a623", "accent_text": "#111", "border": "#444"}
    return rm.RadialMenu(center, items, colors)


def _click(menu, dx, dy, button=Qt.MouseButton.LeftButton, kind=QMouseEvent.Type.MouseButtonPress):
    c = QPointF(menu.width() / 2 + dx, menu.height() / 2 + dy)
    ev = QMouseEvent(kind, c, menu.mapToGlobal(c), button, button,
                     Qt.KeyboardModifier.NoModifier)
    (menu.mousePressEvent if kind == QMouseEvent.Type.MouseButtonPress
     else menu.mouseReleaseEvent)(ev)


def test_click_slice_and_centre(qapp):
    calls = []
    m = _menu(calls)
    m.show()
    _click(m, 100, 0)                                    # right slice
    assert calls == [2] and not m.isVisible()
    m = _menu(calls)
    m.show()
    _click(m, 0, 0)                                      # centre = play/pause
    assert calls[-1] == "center"


def test_hold_right_button_and_release_on_a_slice(qapp):
    calls = []
    m = _menu(calls)
    m.show()
    m._moved = True                                      # the mouse moved after opening
    _click(m, -100, 0, Qt.MouseButton.RightButton, QMouseEvent.Type.MouseButtonRelease)
    assert calls == [6]


def test_keyboard_and_escape(qapp):
    from PySide6.QtGui import QKeyEvent
    calls = []
    m = _menu(calls)
    m.show()
    key = lambda k: m.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, k,  # noqa: E731
                                              Qt.KeyboardModifier.NoModifier))
    key(Qt.Key.Key_Right)
    key(Qt.Key.Key_Right)
    key(Qt.Key.Key_Return)
    assert calls == [1]
    m = _menu(calls)
    m.show()
    key = lambda k: m.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, k,  # noqa: E731
                                              Qt.KeyboardModifier.NoModifier))
    key(Qt.Key.Key_Escape)
    assert not m.isVisible() and calls == [1]


def test_setting_is_off_by_default():
    from flicker.settings import DEFAULTS
    assert DEFAULTS["ui"]["radial_menu"] is False


def test_video_surface_turns_clicks_into_player_signals(qapp):
    """mpv's embedded window is disabled for input, so clicks on the video reach the Qt
    surface; it must forward them (this is what made the right-click menu never open)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent
    from flicker.app.main_window import VideoSurface
    v = VideoSurface()
    got = []
    v.right_clicked.connect(lambda: got.append("right"))
    v.double_clicked.connect(lambda: got.append("double"))
    v.wheel.connect(lambda d: got.append(("wheel", d)))
    p = QPointF(10, 10)

    def mouse(kind, button):
        return QMouseEvent(kind, p, p, button, button, Qt.KeyboardModifier.NoModifier)
    v.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, Qt.MouseButton.RightButton))
    v.mouseDoubleClickEvent(mouse(QMouseEvent.Type.MouseButtonDblClick, Qt.MouseButton.LeftButton))
    v.wheelEvent(QWheelEvent(p, p, QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                             Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert got == ["right", "double", ("wheel", -1)]
