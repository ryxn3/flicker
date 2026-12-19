"""Plugin UI end to end: a real plugin host, the real player window, real Qt widgets."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from plugin_fixtures import make_plugin  # noqa: E402
from flicker.plugins import registry  # noqa: E402

PLUGIN = '''
def activate(api):
    n = {"clicks": 0}
    def say(text):
        panel.update("status", text=text)
    def click():
        n["clicks"] += 1
        say("clicks: %d" % n["clicks"])
    api.controls.add("hello", "Say hello", click, icon="info")
    api.controls.add("tog", "Toggle", lambda checked: say("toggled: %s" % checked),
                     text="T", checkable=True)
    api.controls.add("pick", "Pick", lambda entry: say("picked " + entry), icon="open",
                     menu=[{"id": "a", "label": "A"}, "-", {"id": "b", "label": "B"}])
    api.menu.add("m1", "Menu one", click, menu="video")
    api.menu.add("ctx", "Context one", lambda: say("ctx"), menu="context", radial=True,
                 icon="info")
    api.menu.add("chk", "Check me", lambda checked: say("chk %s" % checked), checkable=True)
    api.shortcuts.add("sc", "Ctrl+Alt+Shift+F9", click, label="Hello shortcut")

    def on_event(ev):
        if ev["id"] == "go":
            say("go %s %s" % (ev["values"]["vol"], ev["values"]["name"]))
        elif ev["id"] == "vol":
            say("vol %s" % ev["value"])
        elif ev["action"] == "closed":
            say("window closed")
    panel = api.ui.panel("main", "UI test", on_event)
    panel.set([{"type": "text", "id": "status", "text": "ready"},
               {"type": "slider", "id": "vol", "min": 0, "max": 10, "value": 3},
               {"type": "input", "id": "name", "value": "Bo"},
               {"type": "button", "id": "go", "label": "Go"},
               {"type": "progress", "id": "p", "value": None}])
    win = api.ui.window("w", "Tool window", on_event)
    win.set([{"type": "heading", "text": "Hi"},
             {"type": "button", "id": "close", "label": "Close"}])
    # Bypass the API's own checks: the player must reject this by itself.
    api._send("cmd", name="panel_set", args={"id": "bad", "title": "Bad",
                                              "items": [{"type": "nope"}], "cb": 0})
'''


@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _spin(qapp, cond, timeout=15):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert cond()


@pytest.fixture()
def window(qapp, tmp_path, monkeypatch):
    from flicker.app.main_window import MainWindow
    from flicker.settings import settings
    user = tmp_path / "user-plugins"
    monkeypatch.setattr(registry, "user_dir", lambda: user)
    monkeypatch.setattr(registry, "bundled_dir", lambda: tmp_path / "none")
    make_plugin(user, "uitest", PLUGIN, name="UI Test")
    settings().set("plugins.enabled", {"uitest": True})
    settings().set("plugins.shortcuts", {})
    # No video engine needed (and starting mpv offscreen makes faulthandler print noise).
    monkeypatch.setattr(MainWindow, "_init_player", lambda self: None)
    win = MainWindow([])
    win.plugins.start(win._plugin_state())     # (normally done once the engine is up)
    yield win
    win.plugins.stop()
    settings().set("plugins.enabled", {})
    settings().set("plugins.shortcuts", {})
    win.deleteLater()
    qapp.processEvents()


def test_plugin_ui_end_to_end(qapp, window):
    from flicker.app.radial_menu import RadialItem
    b = window.plugin_bridge
    _spin(qapp, lambda: b.panel("uitest", "main") is not None
          and b.window("uitest", "w") is not None)
    panel = b.panel("uitest", "main")
    status = lambda: panel.widget("status").text()      # noqa: E731

    # A bad description from the plugin is refused and reported, nothing crashes.
    _spin(qapp, lambda: "unknown widget type" in
          window.plugins.status["uitest"].get("error", ""))
    assert b.panel("uitest", "bad") is None

    # Control bar: buttons exist, sit in the bar, and their clicks reach the plugin.
    assert not window.plugin_controls.isHidden()
    hello = b.control_button("uitest", "hello")
    assert hello.toolTip() == "Say hello (UI Test)" and not hello.icon().isNull()
    hello.click()
    _spin(qapp, lambda: status() == "clicks: 1")
    b.control_button("uitest", "tog").click()
    _spin(qapp, lambda: status() == "toggled: True")
    pick = b.control_button("uitest", "pick")
    [a for a in pick.menu().actions() if a.text() == "B"][0].trigger()
    _spin(qapp, lambda: status() == "picked b")

    # Main menu, right-click menu and circular menu.
    video_menu = window._menus[3]
    [a for a in video_menu.actions() if a.text() == "Menu one"][0].trigger()
    _spin(qapp, lambda: status() == "clicks: 2")
    ctx = b.context_actions()
    assert [a.text() for a in ctx] == ["Context one"]
    slices = b.radial_items(RadialItem)
    assert [s.label for s in slices] == ["Context one"] and slices[0].icon is not None
    slices[0].trigger()
    _spin(qapp, lambda: status() == "ctx")
    chk = b._items[("uitest", "chk")]
    chk.trigger()
    _spin(qapp, lambda: status() == "chk True")

    # Shortcuts: listed for Settings > Shortcuts and Help, and they work.
    assert b.shortcut_list() == [("uitest:sc", "UI Test: Hello shortcut",
                                  ["Ctrl+Alt+Shift+F9"])]
    b.shortcut_actions()[0].trigger()
    _spin(qapp, lambda: status() == "clicks: 3")
    from flicker.settings import settings
    settings().set("plugins.shortcuts", {"uitest:sc": ["Ctrl+Alt+Shift+F8"]})
    b.apply_shortcuts()
    assert b.shortcut_actions()[0].shortcut().toString() == "Ctrl+Alt+Shift+F8"

    # Panel widgets: a slider change and a button click carry the current values.
    panel.widget("vol").setValue(7)
    _spin(qapp, lambda: status() == "vol 7")
    panel.widget("name").setText("Al")
    panel.widget("go").click()
    _spin(qapp, lambda: status() == "go 7 Al")
    assert panel.widget("p").maximum() == 0            # value None = busy bar

    # Windows report being closed by the user.
    w = b.window("uitest", "w")
    assert w.isVisible() and w.windowTitle() == "Tool window - UI Test"
    w.close()
    _spin(qapp, lambda: status() == "window closed")

    # Turning the plugin off removes everything it added.
    window.plugins.set_enabled("uitest", False)
    _spin(qapp, lambda: b.panel("uitest", "main") is None)
    assert b.control_button("uitest", "hello") is None and window.plugin_controls.isHidden()
    assert b.context_actions() == [] and b.radial_items(RadialItem) == []
    assert b.shortcut_list() == [] and b.window("uitest", "w") is None
    assert not [a for a in video_menu.actions() if a.text() == "Menu one"]


def test_view_widget_updates_in_place_and_reports_values(qapp):
    from flicker.app.plugin_bridge import ViewWidget
    events = []
    v = ViewWidget(events.append)
    v.set_items([{"type": "text", "id": "t", "text": "a"},
                 {"type": "row", "items": [{"type": "checkbox", "id": "c", "label": "C"},
                                           {"type": "dropdown", "id": "d",
                                            "options": [["One", 1], ["Two", 2]]}]},
                 {"type": "list", "id": "l", "items": ["x", "y"], "selected": "y"}])
    label = v.widget("t")
    v.update_widget("t", {**v.items[0], "text": "b"})
    assert v.widget("t") is label and label.text() == "b"       # same widget, new text
    assert events == []                                         # building sends nothing
    assert v.values() == {"c": False, "d": 1, "l": "y"}
    v.widget("c").setChecked(True)
    assert events[-1]["id"] == "c" and events[-1]["value"] is True
    v.widget("d").setCurrentIndex(1)
    assert events[-1] == {"id": "d", "action": "change", "value": 2,
                          "values": {"c": True, "d": 2, "l": "y"}}
    row = v.items[1]
    v.update_widget("c", {**row["items"][0], "label": "Renamed", "value": False})
    assert v.widget("c").text() == "Renamed" and v.values()["c"] is False
    with pytest.raises(ValueError):
        v.update_widget("t", {"type": "heading", "text": "x"})


def test_controlbar_places_plugin_buttons():
    from flicker import controlbar as cb
    assert cb.with_plugin_buttons([["seekbar"], ["play", "settings"]]) == \
        [["seekbar"], ["play", "plugins", "settings"]]
    assert cb.with_plugin_buttons([["play", "volume"], ["seekbar"]]) == \
        [["play", "volume", "plugins"], ["seekbar"]]
    assert cb.with_plugin_buttons([["plugins", "play"]]) == [["plugins", "play"]]
    assert "plugins" in cb.clean([["plugins"]])[0]


def test_manager_enforces_the_clipboard_permission(qapp, tmp_path, monkeypatch):
    from flicker.plugins.client import PluginManager
    user = tmp_path / "user-plugins"
    monkeypatch.setattr(registry, "user_dir", lambda: user)
    monkeypatch.setattr(registry, "bundled_dir", lambda: tmp_path / "none")
    make_plugin(user, "nope", "def activate(api): pass\n")

    class Bridge:
        errors, requests = [], []
        def plugin_error(self, pid, name, msg): self.errors.append(msg)
        def request(self, pid, name, args, reply): self.requests.append(name)
        def changed(self): pass

    bridge = Bridge()
    m = PluginManager(bridge)
    m._handle({"t": "req", "id": 1, "plugin": "nope", "name": "paste", "args": {}})
    assert bridge.requests == [] and "clipboard" in bridge.errors[0]
    m._handle({"t": "req", "id": 2, "plugin": "nope", "name": "ask", "args": {}})
    assert bridge.requests == ["ask"]
