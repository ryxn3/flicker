"""Manifests, discovery, contributions, the example plugins and crash recovery."""
import json
import os
import time
from pathlib import Path

import pytest

from flicker.plugins import manifest as mf
from flicker.plugins import registry
from plugin_fixtures import HostProcess, make_plugin

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "plugins"


# =========================================================================== manifests
def _m(tmp_path, **fields):
    folder = tmp_path / fields.get("id", "demo")
    folder.mkdir(exist_ok=True)
    (folder / "main.py").write_text("def activate(api): pass\n", "utf-8")
    data = {"id": "demo", "name": "Demo", "version": "1.0", **fields}
    return mf.parse(json.dumps(data), folder)


def test_valid_manifest_defaults(tmp_path):
    m = _m(tmp_path, permissions=["network"])
    assert m.entry == "main.py" and m.permissions == ["network"] and m.sensitive == ["network"]
    assert m.compatible()


@pytest.mark.parametrize("fields,msg", [
    ({"id": "Bad Id"}, "lowercase"),
    ({"name": ""}, "\"name\""),
    ({"version": "one"}, "version"),
    ({"permissions": ["root"]}, "unknown permissions"),
    ({"permissions": "network"}, "must be a list"),
    ({"entry": "../evil.py"}, "inside the plugin folder"),
    ({"entry": "missing.py"}, "not found"),
    ({"entry": "main.txt"}, ".py"),
])
def test_invalid_manifests(tmp_path, fields, msg):
    with pytest.raises(mf.ManifestError, match=msg):
        _m(tmp_path, **fields)


def test_not_json(tmp_path):
    with pytest.raises(mf.ManifestError, match="JSON"):
        mf.parse("{nope", tmp_path)


def test_version_compatibility(tmp_path):
    assert not _m(tmp_path, min_flicker_version="99.0").compatible("0.1.0")
    assert _m(tmp_path, min_flicker_version="0.1").compatible("0.1.0")
    assert mf.version_tuple("1.2.3-beta") == (1, 2, 3, 0)


def test_example_plugins_have_valid_manifests():
    found = {}
    for folder in EXAMPLES.iterdir():
        m = mf.load(folder)
        found[m.id] = m
        assert m.warnings == []
    assert set(found) == {"sleep-timer", "auto-skip-intro", "now-playing-exporter",
                          "bookmarks"}
    assert found["now-playing-exporter"].permissions == ["files"]
    assert found["sleep-timer"].permissions == []


def test_discovery_user_overrides_bundled_and_reports_invalid(tmp_path, monkeypatch):
    user = tmp_path / "user"
    monkeypatch.setattr(registry, "user_dir", lambda: user)
    make_plugin(user, "sleep-timer", "def activate(api): pass\n", name="My Timer")
    (user / "broken").mkdir(parents=True)
    (user / "broken" / "plugin.json").write_text("{", "utf-8")
    found = registry.discover()
    assert found["sleep-timer"].manifest.name == "My Timer"
    assert not found["sleep-timer"].bundled and found["auto-skip-intro"].bundled
    assert "JSON" in found["broken"].error


def test_contributions_reach_the_right_click_menu_only_when_enabled(tmp_path):
    from flicker.settings import settings
    from flicker.shell import menu
    registry.set_contributions("demo", [{"name": "Tiny", "to": "mp4", "options": {},
                                         "kinds": ["video"]}],
                               [{"id": "count", "label": "Count frames", "kinds": ["video"]}])

    def labels(item):
        return [item.label] + [x for c in item.children for x in labels(c)]
    settings().set("plugins.enabled", {"demo": False})
    assert "Tiny" not in labels(menu.build_menu())
    settings().set("plugins.enabled", {"demo": True})
    full = labels(menu.build_menu().for_kind("video"))
    assert "Tiny" in full and "Count frames" in full
    assert menu.plugin_preset("demo:0")["to"] == "mp4"
    assert menu.count(menu.classic_menu("video")) <= menu.CLASSIC_LIMIT
    assert not registry.set_contributions("demo", [{"name": "Tiny", "to": "mp4",
                                                    "options": {}, "kinds": ["video"]}],
                                          [{"id": "count", "label": "Count frames",
                                            "kinds": ["video"]}])        # unchanged
    assert registry.clear_contributions("demo")
    assert "demo" not in registry.contributions()
    settings().set("plugins.enabled", {})


# =========================================================================== examples
@pytest.fixture()
def host(tmp_path):
    env = {**os.environ, "APPDATA": str(tmp_path / "appdata"),
           "XDG_CONFIG_HOME": str(tmp_path / "appdata")}
    h = HostProcess(env)
    yield h
    h.close()


def _load_example(host, tmp_path, pid, settings=None, perms=None):
    host.init([(pid, EXAMPLES / pid, perms or [])], tmp_path / "data",
              settings={pid: settings or {}})
    menus = {}
    host.during_load = []            # every command sent while activate() ran
    while True:
        m = host.wait_for(lambda m: m.get("t") in ("cmd", "loaded"))
        if m["t"] == "loaded":
            assert m["ok"], m
            return menus
        host.during_load.append(m)
        if m["name"] == "menu_add":
            menus[m["args"]["id"]] = m["args"]["cb"]


@pytest.mark.parametrize("pid", ["sleep-timer", "auto-skip-intro", "now-playing-exporter",
                                 "bookmarks"])
def test_every_example_loads_cleanly(host, tmp_path, pid):
    """Their UI descriptions are valid, and nothing errors while they start."""
    _load_example(host, tmp_path, pid, perms=EXAMPLES_PERMS.get(pid))
    assert not [m for m in host.during_load if m.get("t") == "error"]
    host.send({"t": "event", "name": "file_loaded",
               "data": {"path": str(tmp_path / "x.mkv"), "position": 0, "duration": 60}})
    host.send({"t": "event", "name": "position", "data": {"position": 5, "duration": 60}})
    with pytest.raises(AssertionError):                 # no errors from the events either
        host.wait_for(lambda m: m.get("t") == "error", timeout=1.0)


EXAMPLES_PERMS = {"now-playing-exporter": ["files"]}


def test_bookmarks(host, tmp_path):
    _load_example(host, tmp_path, "bookmarks")
    controls = {m["args"]["id"]: m["args"] for m in host.during_load
                if m["name"] == "control_add"}
    assert controls["add"]["icon"] == "icons/bookmark.svg" and controls["jump"]["menu"]
    radial = [m["args"] for m in host.during_load if m["name"] == "menu_add"
              and m["args"]["radial"]]
    assert radial and radial[0]["menu"] == "context"
    path = str(tmp_path / "song.mp3")
    host.send({"t": "state", "data": {"path": path, "title": "Song", "position": 61.0,
                                      "duration": 200}})
    host.send({"t": "callback", "cb": controls["add"]["cb"]})       # the bookmark button
    panel = host.wait_for(lambda m: m.get("name") == "panel_set")
    rows = next(w for w in panel["args"]["items"] if w.get("id") == "list")["items"]
    assert rows[0]["text"].startswith("1:01") and rows[0]["button"] == "Go"
    menu = host.wait_for(lambda m: m.get("name") == "control_update")["args"]["menu"]
    assert menu[0]["id"] == "0"
    host.send({"t": "callback", "cb": controls["jump"]["cb"], "data": "0"})
    assert host.wait_for(lambda m: m.get("name") == "seek")["args"]["seconds"] == 59.0
    # The list's Go button does the same through a panel event.
    host.send({"t": "callback", "cb": panel["args"]["cb"],
               "data": {"id": "list", "action": "button", "item": "0", "values": {}}})
    assert host.wait_for(lambda m: m.get("name") == "seek")["args"]["seconds"] == 59.0
    stored = json.loads((tmp_path / "data" / "bookmarks" / "storage.json").read_text("utf-8"))
    assert list(stored["files"].values())[0][0]["t"] == 61.0


def test_sleep_timer_pauses(host, tmp_path):
    menus = _load_example(host, tmp_path, "sleep-timer",
                          {"minutes": 0.02, "action": "pause", "warn": False})
    assert {"start", "m30", "custom", "cancel"} <= set(menus)
    host.send({"t": "callback", "cb": menus["start"]})
    assert "will pause" in host.wait_for(lambda m: m.get("name") == "osd")["args"]["text"]
    host.wait_for(lambda m: m.get("name") == "pause", timeout=6)


def test_sleep_timer_cancel(host, tmp_path):
    menus = _load_example(host, tmp_path, "sleep-timer",
                          {"minutes": 0.03, "action": "stop", "warn": False})
    host.send({"t": "callback", "cb": menus["start"]})
    host.send({"t": "callback", "cb": menus["cancel"]})
    assert host.wait_for(lambda m: m.get("name") == "osd" and "cancelled" in
                         m["args"]["text"])
    with pytest.raises(AssertionError):
        host.wait_for(lambda m: m.get("name") == "stop", timeout=3)


def test_auto_skip_intro(host, tmp_path):
    show = tmp_path / "Show S01"
    show.mkdir()
    data = tmp_path / "data" / "auto-skip-intro"
    data.mkdir(parents=True)
    (data / "storage.json").write_text(json.dumps({"folders": {
        os.path.normcase(str(show)): {"path": str(show), "seconds": 85.0}}}), "utf-8")
    _load_example(host, tmp_path, "auto-skip-intro")
    panel = next(m for m in host.during_load if m["name"] == "panel_set")
    assert "Show S01" in json.dumps(panel["args"]["items"])
    ep = str(show / "ep2.mkv")
    host.send({"t": "event", "name": "file_loaded",
               "data": {"path": ep, "position": 0, "duration": 1500}})
    assert host.wait_for(lambda m: m.get("name") == "seek")["args"]["seconds"] == 85.0
    # Resuming past the intro: no skip.
    host.send({"t": "event", "name": "file_loaded",
               "data": {"path": ep, "position": 600, "duration": 1500}})
    with pytest.raises(AssertionError):
        host.wait_for(lambda m: m.get("name") == "seek", timeout=1.5)


def test_now_playing_exporter(host, tmp_path):
    out = tmp_path / "obs" / "now.txt"
    _load_example(host, tmp_path, "now-playing-exporter", {"file": str(out)}, ["files"])
    state = {"path": "C:/m/song.mp3", "title": "Song", "artist": "Band", "paused": False,
             "duration": 200}
    host.send({"t": "state", "data": state})
    host.send({"t": "event", "name": "file_loaded", "data": state})
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not (out.exists() and out.read_text("utf-8")):
        time.sleep(0.05)
    assert out.read_text("utf-8") == "Band - Song"
    host.send({"t": "state", "data": {"artist": "", "paused": True}})
    host.send({"t": "event", "name": "paused", "data": {}})
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and out.read_text("utf-8") != "Song (paused)":
        time.sleep(0.05)
    assert out.read_text("utf-8") == "Song (paused)"     # empty artist: no dangling " - "
    host.send({"t": "event", "name": "stopped", "data": {}})
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and out.read_text("utf-8"):
        time.sleep(0.05)
    assert out.read_text("utf-8") == ""


def test_now_playing_without_permission_fails_safely(host, tmp_path):
    out = tmp_path / "obs" / "now.txt"
    _load_example(host, tmp_path, "now-playing-exporter", {"file": str(out)}, [])
    host.send({"t": "state", "data": {"path": "C:/x.mp3", "title": "T"}})
    host.send({"t": "event", "name": "file_loaded", "data": {}})
    err = host.wait_for(lambda m: m.get("t") == "error" or (
        m.get("name") == "osd" and "can't write" in m["args"]["text"]))
    assert "files" in json.dumps(err)
    assert not out.exists()


# =========================================================================== manager
class FakeBridge:
    def __init__(self):
        self.commands, self.failed, self.loaded = [], [], []

    def player_state(self): return {"path": "", "title": ""}
    def clear_plugin(self, pid): pass
    def contributions_changed(self): pass
    def plugin_loaded(self, pid): self.loaded.append(pid)
    def plugin_failed(self, pid, name, error): self.failed.append((pid, error))
    def plugin_error(self, pid, name, msg): pass
    def command(self, pid, name, args): self.commands.append((pid, name, args))
    def request(self, pid, name, args, reply): reply(None)
    def action_done(self, pid, action, ok): pass


@pytest.fixture()
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _spin(qapp, cond, timeout=15):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.02)
    assert cond()


@pytest.mark.parametrize("kind", ["slow", "crash"])
def test_manager_disables_bad_plugin_and_keeps_others(qapp, tmp_path, monkeypatch, kind):
    from flicker.plugins.client import PluginManager
    from flicker.settings import settings
    user = tmp_path / "user-plugins"
    monkeypatch.setattr(registry, "user_dir", lambda: user)
    monkeypatch.setattr(registry, "bundled_dir", lambda: tmp_path / "none")
    bad = ("import time, os\ndef activate(api):\n"
           "    api.on('paused', lambda d: " +
           ("time.sleep(60))\n" if kind == "slow" else "os._exit(3))\n"))
    make_plugin(user, "bad", bad)
    make_plugin(user, "good", "def activate(api):\n"
                              "    api.on('resumed', lambda d: api.ui.osd('alive'))\n")
    settings().set("plugins.enabled", {"bad": True, "good": True})
    bridge = FakeBridge()
    m = PluginManager(bridge)
    try:
        m.start()
        _spin(qapp, lambda: set(bridge.loaded) == {"bad", "good"})
        m.emit_event("paused")
        _spin(qapp, lambda: any(p == "bad" for p, _ in bridge.failed), timeout=20)
        assert not m.is_enabled("bad") and m.is_enabled("good")
        assert m.status["bad"]["state"] == ("disabled" if kind == "slow" else "crashed")
        # The host comes back with only the good plugin, which still works.
        _spin(qapp, lambda: m.running and bridge.loaded.count("good") >= 2, timeout=20)
        m.emit_event("resumed")
        _spin(qapp, lambda: ("good", "osd", {"text": "alive", "ms": 2000}) in bridge.commands)
    finally:
        m.stop()
        settings().set("plugins.enabled", {})
