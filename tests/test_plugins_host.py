"""The plugin host process: loading, events, callbacks, sandbox, watchdog."""
import os

import pytest

from plugin_fixtures import HostProcess, make_plugin

ECHO = '''
def activate(api):
    api.menu.add("hello", "Say hello", lambda: api.ui.osd("hello"))
    api.on("file_loaded", lambda d: api.player.seek(d["duration"] / 2))
    api.settings.page([{"key": "n", "label": "N", "type": "number", "default": 3}])
    api.on("settings_changed", lambda v: api.ui.osd("n=%s" % api.settings.get("n")))
    api.tools.add_preset("Tiny", "mp4", {"quality": "smallest"})
    api.tools.add_action("count", "Count files", lambda files: api.ui.osd(str(len(files))))
    api.storage.set("runs", api.storage.get("runs", 0) + 1)
'''


@pytest.fixture()
def host(tmp_path):
    env = {**os.environ, "APPDATA": str(tmp_path / "appdata"),
           "XDG_CONFIG_HOME": str(tmp_path / "appdata")}
    h = HostProcess(env)
    yield h
    h.close()


def loaded(pid):
    return lambda m: m.get("t") == "loaded" and m.get("plugin") == pid


def cmd(name):
    return lambda m: m.get("t") == "cmd" and m.get("name") == name


def test_load_events_callbacks_and_contributions(host, tmp_path):
    folder = make_plugin(tmp_path / "plugins", "echo", ECHO)
    host.init([("echo", folder, [])], tmp_path / "data")
    menu = host.wait_for(cmd("menu_add"))
    page = host.wait_for(cmd("settings_page"))
    done = host.wait_for(loaded("echo"))
    assert done["ok"] and done["presets"][0]["name"] == "Tiny"
    assert done["actions"][0]["id"] == "count"
    assert page["args"]["fields"][0]["key"] == "n"

    host.send({"t": "callback", "cb": menu["args"]["cb"]})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "hello"

    host.send({"t": "event", "name": "file_loaded", "data": {"path": "x", "duration": 100}})
    seek = host.wait_for(cmd("seek"))
    assert seek["args"] == {"seconds": 50.0, "relative": False}

    host.send({"t": "settings", "plugin": "echo", "values": {"n": 7}})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "n=7"

    host.send({"t": "action", "plugin": "echo", "action": "count", "files": ["a", "b"]})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "2"
    assert host.wait_for(lambda m: m.get("t") == "action_done")["ok"]
    assert (tmp_path / "data" / "echo" / "storage.json").exists()


def test_events_sent_right_after_init_are_not_lost(host, tmp_path):
    """Regression: an event arriving before activate() ran used to be dropped."""
    code = ('import time\n'
            'def activate(api):\n'
            '    time.sleep(0.5)                 # slow-ish startup\n'
            '    api.on("file_loaded", lambda d: api.ui.osd("got " + d["path"]))\n')
    folder = make_plugin(tmp_path / "plugins", "late", code)
    host.init([("late", folder, [])], tmp_path / "data")
    host.send({"t": "event", "name": "file_loaded", "data": {"path": "early.mp4"}})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "got early.mp4"


def test_broken_plugin_reports_error_and_others_still_load(host, tmp_path):
    bad = make_plugin(tmp_path / "plugins", "bad", "def activate(api):\n    1/0\n")
    good = make_plugin(tmp_path / "plugins", "good", "def activate(api):\n    pass\n")
    host.init([("bad", bad, []), ("good", good, [])], tmp_path / "data")
    msgs = [host.wait_for(lambda m: m.get("t") == "loaded") for _ in range(2)]
    by_id = {m["plugin"]: m for m in msgs}
    assert not by_id["bad"]["ok"] and "ZeroDivisionError" in by_id["bad"]["error"]
    assert by_id["good"]["ok"]


def test_exception_in_callback_is_reported_not_fatal(host, tmp_path):
    code = ('def activate(api):\n'
            '    api.on("paused", lambda d: [][1])\n'
            '    api.on("resumed", lambda d: api.ui.osd("still alive"))\n')
    folder = make_plugin(tmp_path / "plugins", "oops", code)
    host.init([("oops", folder, [])], tmp_path / "data")
    host.wait_for(loaded("oops"))
    host.send({"t": "event", "name": "paused", "data": {}})
    err = host.wait_for(lambda m: m.get("t") == "error")
    assert "IndexError" in err["message"] and "Traceback" in err["details"]
    host.send({"t": "event", "name": "resumed", "data": {}})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "still alive"


def test_watchdog_flags_slow_plugin(host, tmp_path):
    code = ('import time\n'
            'def activate(api):\n'
            '    api.on("paused", lambda d: time.sleep(60))\n')
    folder = make_plugin(tmp_path / "plugins", "slowpoke", code)
    host.init([("slowpoke", folder, [])], tmp_path / "data")
    host.wait_for(loaded("slowpoke"))
    host.send({"t": "event", "name": "paused", "data": {}})
    slow = host.wait_for(lambda m: m.get("t") == "slow", timeout=15)
    assert slow["plugin"] == "slowpoke" and slow["seconds"] >= 5


SANDBOX = '''
import socket
def activate(api):
    def probe(_d):
        results = {}
        try:
            socket.create_connection(("127.0.0.1", 9), timeout=0.2)
            results["net"] = "allowed"
        except PermissionError:
            results["net"] = "denied"
        except OSError:
            results["net"] = "allowed"          # got past the check; port just closed
        try:
            open(OUTSIDE, "w").write("x")
            results["write_outside"] = "allowed"
        except PermissionError:
            results["write_outside"] = "denied"
        (api.data_dir / "mine.txt").write_text("ok")
        results["write_data"] = "allowed"
        import json
        results["read_stdlib"] = "allowed" if json.dumps(1) == "1" else "?"
        try:
            import os, subprocess
            subprocess.run(["cmd", "/c", "exit"] if os.name == "nt" else ["true"],
                           capture_output=True)
            results["programs"] = "allowed"
        except PermissionError:
            results["programs"] = "denied"
        api.ui.osd(repr(sorted(results.items())))
    api.on("paused", probe)
'''


@pytest.mark.parametrize("perms,expect", [
    ([], {"net": "denied", "write_outside": "denied", "programs": "denied"}),
    (["network", "files", "programs"],
     {"net": "allowed", "write_outside": "allowed", "programs": "allowed"}),
])
def test_sandbox_permissions(host, tmp_path, perms, expect):
    outside = tmp_path / "outside.txt"
    code = SANDBOX.replace("OUTSIDE", repr(str(outside)))
    folder = make_plugin(tmp_path / "plugins", "probe", code, perms)
    host.init([("probe", folder, perms)], tmp_path / "data")
    host.wait_for(loaded("probe"))
    host.send({"t": "event", "name": "paused", "data": {}})
    results = dict(eval(host.wait_for(cmd("osd"))["args"]["text"]))
    for k, v in expect.items():
        assert results[k] == v, (k, results)
    assert results["write_data"] == "allowed" and results["read_stdlib"] == "allowed"


def test_dialog_request_round_trip(host, tmp_path):
    code = ('def activate(api):\n'
            '    api.on("paused", lambda d: api.ui.osd("answer=" + str(api.ui.ask("Q", "?"))))\n')
    folder = make_plugin(tmp_path / "plugins", "asker", code)
    host.init([("asker", folder, [])], tmp_path / "data")
    host.wait_for(loaded("asker"))
    host.send({"t": "event", "name": "paused", "data": {}})
    req = host.wait_for(lambda m: m.get("t") == "req")
    assert req["name"] == "ask" and req["args"]["buttons"] == ["Yes", "No"]
    host.send({"t": "resp", "id": req["id"], "value": "No"})
    assert host.wait_for(cmd("osd"))["args"]["text"] == "answer=No"
