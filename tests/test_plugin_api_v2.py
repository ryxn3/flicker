"""Plugin API v2 in a real host process: controls, menus, views, forms, file grants."""
import os

import pytest

from plugin_fixtures import HostProcess, make_plugin
from flicker.plugins.host import fit_args


@pytest.fixture()
def host(tmp_path):
    env = {**os.environ, "APPDATA": str(tmp_path / "appdata"),
           "XDG_CONFIG_HOME": str(tmp_path / "appdata")}
    h = HostProcess(env)
    yield h
    h.close()


def cmd(name):
    return lambda m: m.get("t") == "cmd" and m.get("name") == name


def loaded(m):
    return m.get("t") == "loaded"


def _start(host, tmp_path, code, perms=None, pid="ui"):
    folder = make_plugin(tmp_path / "plugins", pid, code, perms)
    host.init([(pid, folder, perms or [])], tmp_path / "data")
    return folder


UI_CODE = '''
def activate(api):
    assert api.api_version >= 2
    seen = []
    def toggled(checked):
        api.ui.osd("checked=%s" % checked)
    api.controls.add("tog", "Toggle it", toggled, icon="info", checkable=True)
    api.controls.add("pick", "Pick", lambda entry: api.ui.osd("entry=" + entry),
                     text="P", menu=[{"id": "a", "label": "A"}, "-", {"id": "b"}])
    api.menu.add("ctx", "Context", lambda: api.ui.osd("ctx"), menu="context", radial=True,
                 icon="info")
    def on_event(ev):
        api.ui.osd("%s:%s:%s" % (ev["id"], ev["action"], ev["values"].get("vol")))
    panel = api.ui.panel("main", "Main", on_event)
    panel.set([{"type": "slider", "id": "vol", "min": 0, "max": 10, "value": 3},
               {"type": "progress", "id": "p", "value": 0},
               {"type": "button", "id": "go", "label": "Go"}])
    panel.update("p", value=40, text="40%")
    api.settings.page([{"key": "level", "label": "Level", "type": "slider", "default": 5}])
    api.settings.set("level", 7)
    try:
        panel.set([{"type": "slider", "id": "x", "min": 3, "max": 1}])
    except ValueError as e:
        api.ui.osd("rejected: " + str(e))
'''


def test_controls_menus_views_and_events(host, tmp_path):
    _start(host, tmp_path, UI_CODE)
    tog = host.wait_for(cmd("control_add"))
    assert tog["args"]["checkable"] and tog["args"]["icon"] == "info"
    pick = host.wait_for(cmd("control_add"))
    assert pick["args"]["menu"][1] == {"separator": True}
    ctx = host.wait_for(cmd("menu_add"))
    assert ctx["args"]["menu"] == "context" and ctx["args"]["radial"]
    pset = host.wait_for(cmd("panel_set"))
    assert pset["args"]["items"][0]["step"] == 1               # cleaned, defaults filled
    upd = host.wait_for(cmd("panel_update"))
    assert upd["args"]["widget"] == "p" and upd["args"]["spec"]["value"] == 40
    assert host.wait_for(cmd("settings_set"))["args"]["values"] == {"level": 7}
    rejected = host.wait_for(cmd("osd"))["args"]["text"]
    assert rejected.startswith("rejected:") and "max must be greater" in rejected
    assert host.wait_for(loaded)["ok"]

    # The player sends values; callbacks get them if they take an argument.
    host.send({"t": "callback", "cb": tog["args"]["cb"], "data": True})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "checked=True"
    host.send({"t": "callback", "cb": pick["args"]["cb"], "data": "b"})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "entry=b"
    host.send({"t": "callback", "cb": ctx["args"]["cb"], "data": False})   # lambda: ...
    assert host.wait_for(cmd("osd"))["args"]["text"] == "ctx"
    host.send({"t": "callback", "cb": pset["args"]["cb"],
               "data": {"id": "go", "action": "click", "values": {"vol": 8}}})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "go:click:8"


def test_mistakes_fail_activate_with_a_clear_message(host, tmp_path):
    _start(host, tmp_path, 'def activate(api):\n'
                           '    api.ui.panel("p", "P").set([{"type": "buton", "id": "x"}])\n')
    m = host.wait_for(loaded)
    assert not m["ok"] and "UIError" in m["error"] and "unknown widget type" in m["error"]


@pytest.mark.parametrize("line, msg", [
    ('api.controls.add("b", "B", print)', "needs an icon or a text"),
    ('api.menu.add("m", "M", print, menu="nowhere")', "menu must be one of"),
    ('api.controls.update("nope", text="x")', "no button"),
    ('api.ui.paste()', "clipboard"),
    ('api.ui.open_url("file:///C:/x")', "http"),
    ('api.ui.form("F", [{"type": "button", "id": "b", "label": "B"}])', "buttons"),
    ('[api.controls.add("b%d" % i, "B", print, text="x") for i in range(9)]', "at most 8"),
])
def test_api_rejects_bad_calls(host, tmp_path, line, msg):
    _start(host, tmp_path, f"def activate(api):\n    {line}\n")
    m = host.wait_for(loaded)
    assert not m["ok"] and msg in m["error"], m["error"]


def test_form_round_trip(host, tmp_path):
    _start(host, tmp_path, '''
def activate(api):
    api.menu.add("f", "Form", ask)
    global API
    API = api

def ask():
    v = API.ui.form("Edit", [{"type": "input", "id": "name", "value": "x"}])
    API.ui.osd("got %r" % (v,))
''')
    menu = host.wait_for(cmd("menu_add"))
    host.wait_for(loaded)
    host.send({"t": "callback", "cb": menu["args"]["cb"]})
    req = host.wait_for(lambda m: m.get("t") == "req")
    assert req["name"] == "form" and req["args"]["items"][0]["placeholder"] == ""
    host.send({"t": "resp", "id": req["id"], "value": {"name": "Ann"}})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "got {'name': 'Ann'}"


def test_chosen_files_are_usable_without_the_files_permission(host, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "in.txt").write_text("hello", "utf-8")
    _start(host, tmp_path, '''
from pathlib import Path
def activate(api):
    def run():
        p = api.ui.choose_file("Pick")
        api.ui.osd("read " + Path(p).read_text("utf-8"))
        try:
            Path(p).write_text("no")
        except PermissionError:
            api.ui.osd("write denied")
        d = api.ui.choose_folder()
        (Path(d) / "out.txt").write_text("saved")
        api.ui.osd("folder ok")
    api.menu.add("go", "Go", run)
''')
    menu = host.wait_for(cmd("menu_add"))
    host.wait_for(loaded)
    host.send({"t": "callback", "cb": menu["args"]["cb"]})
    req = host.wait_for(lambda m: m.get("t") == "req")
    host.send({"t": "resp", "id": req["id"], "value": str(outside / "in.txt")})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "read hello"
    assert host.wait_for(cmd("osd"))["args"]["text"] == "write denied"
    req = host.wait_for(lambda m: m.get("t") == "req" and m["name"] == "choose_folder")
    host.send({"t": "resp", "id": req["id"], "value": str(outside)})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "folder ok"
    assert (outside / "out.txt").read_text("utf-8") == "saved"


def test_fit_args():
    assert fit_args(lambda: 0, (True,)) == ()
    assert fit_args(lambda checked: 0, (True,)) == (True,)
    assert fit_args(lambda m=3: 0, (True,)) == ()          # closure idiom is left alone
    assert fit_args(lambda *a: 0, (1,)) == (1,)
    assert fit_args(print, (1,)) == (1,)
