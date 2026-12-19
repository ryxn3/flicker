"""Shutter: settings, command line, viewer window, settings dialog, photo jobs, and
Flicker handing photos over. Plus the Copilot menu switch (on a scratch registry key)."""
import os
import sys
from pathlib import Path

import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_settings(monkeypatch):
    import shutter.settings as ss
    monkeypatch.setattr(ss, "_settings", None)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    for w in app.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, 0)


def _wait(qapp, cond, ms=5000):
    import time
    end = time.monotonic() + ms / 1000
    while not cond() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert cond()


def _photos(folder: Path, names=("b10.jpg", "b2.png", "a.webp")) -> list[Path]:
    out = []
    for i, n in enumerate(names):
        p = folder / n
        Image.new("RGB", (40 + i * 10, 30), (i * 60, 90, 120)).save(p)
        out.append(p)
    (folder / "notes.txt").write_text("not a photo")
    return out


def test_settings_defaults_roundtrip(tmp_path):
    from shutter.settings import Settings
    s = Settings(tmp_path / "s.json")
    assert s.get("view.fit") == "fit" and s.get("slideshow.seconds") == 4.0
    s.set("view.background", "checker")
    s.save()
    again = Settings(tmp_path / "s.json")
    assert again.get("view.background") == "checker"
    assert again.get("editor.quality") == 92                 # missing keys fall back
    (tmp_path / "bad.json").write_text("{nope")
    assert Settings(tmp_path / "bad.json").get("view.fit") == "fit"


def test_parse_command_line(tmp_path):
    from shutter.main import parse
    lst = tmp_path / "sel.txt"
    lst.write_text("C:/a.jpg\nC:/b c.png\n", "utf-8")
    req = parse(["convert", "webp", "x.jpg", f"@{lst}"])
    assert req["action"] == "convert" and req["param"] == "webp"
    assert [Path(f).name for f in req["files"]] == ["x.jpg", "a.jpg", "b c.png"]
    assert not lst.exists()
    assert parse(["photo.jpg"])["action"] == "view"
    with pytest.raises(SystemExit):
        parse(["rotate"])


def test_sorting_and_folder_listing(tmp_path):
    from shutter.viewer import folder_photos, sort_photos
    _photos(tmp_path)
    files = folder_photos(tmp_path)
    assert {f.name for f in files} == {"a.webp", "b2.png", "b10.jpg"}
    assert [f.name for f in sort_photos(files, "name", False)] == ["a.webp", "b2.png", "b10.jpg"]
    assert [f.name for f in sort_photos(files, "type", False)][0] == "b10.jpg"


def test_viewer_browses_the_folder(qapp, tmp_path):
    from shutter.viewer import Viewer
    pics = _photos(tmp_path)
    calls = []
    v = Viewer(lambda a, p, f: calls.append((a, p, f)), lambda: None)
    v.resize(800, 600)
    v.show()
    v.open_paths([str(pics[1])])                    # b2.png: opens its whole folder
    assert [f.name for f in v.files] == ["a.webp", "b2.png", "b10.jpg"]
    assert v.current().name == "b2.png"
    _wait(qapp, lambda: v.canvas.pix is not None)
    assert v.canvas.pix.width() == 50
    v.step(1)
    assert v.current().name == "b10.jpg"
    v.step(1)                                       # wraps around by default
    assert v.current().name == "a.webp"
    v.canvas.actual()
    assert v.canvas.zoom == 1.0
    v.canvas.zoom_by(2)
    assert v.canvas.zoom == 2.0
    v.canvas.fit()
    v._tool("resize")
    assert calls[-1] == ("resize", "", [str(v.current())])
    assert "Shutter" in v.windowTitle()
    v.close()


def test_settings_dialog_applies(qapp):
    from shutter.settings import settings
    from shutter.settings_dialog import SettingsDialog
    d = SettingsDialog()
    d._set("view.background", "white")
    d._set("slideshow.seconds", 7.5)
    d.apply()
    assert settings().get("view.background") == "white"
    assert settings().get("slideshow.seconds") == 7.5
    d.close()


def test_photo_jobs(tmp_path):
    from flicker.tools.jobs import JobQueue, State
    from shutter import tasks
    big = tmp_path / "big.jpg"
    Image.new("RGB", (4000, 2000), (9, 9, 9)).save(big)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    video = tasks.upscale([str(clip)], 2)[0]              # videos stay with Flicker
    assert video.state == State.FAILED and "Flicker" in video.message
    jobs = tasks.resize([str(big)], percent=25)
    q = JobQueue(1)
    [q.add(j) for j in jobs]
    q.wait()
    assert jobs[0].state == State.DONE and Image.open(jobs[0].output).size == (1000, 500)


def test_flicker_hands_photos_to_shutter(monkeypatch, tmp_path):
    from flicker.toolsui import app as tools_app
    launched = []
    monkeypatch.setattr(tools_app.subprocess, "Popen", lambda cmd, *a, **k: launched.append(cmd))
    photo, video = str(tmp_path / "p.jpg"), str(tmp_path / "v.mp4")
    rest = tools_app.ToolsApp._hand_photos_to_shutter(tools_app.ToolsApp, "edit", "",
                                                      [photo, video])
    assert rest == [video]
    assert launched[-1][-2:] == ["edit", photo]
    rest = tools_app.ToolsApp._hand_photos_to_shutter(tools_app.ToolsApp, "rotate",
                                                      "flip-h", [photo])
    assert rest == [] and launched[-1][-3:] == ["rotate", "flip-h", photo]
    assert tools_app.ToolsApp._hand_photos_to_shutter(tools_app.ToolsApp, "trim", "",
                                                      [video]) == [video]


def test_flicker_upscale_is_video_only(tmp_path):
    from flicker.tools import tasks
    p = tmp_path / "p.png"
    Image.new("RGB", (8, 8)).save(p)
    job = tasks.upscale([str(p)], 2)[0]
    assert "Shutter" in job.message


def test_shutter_cli_resize_and_tag(tmp_path, capsys):
    from shutter.cli import main
    p = tmp_path / "x.jpg"
    Image.new("RGB", (400, 200)).save(p)
    assert main(["resize", str(p), "--max", "100"]) == 0
    assert any(f.name.startswith("x (resized)") for f in tmp_path.iterdir())
    assert main(["tag", str(p), "--title", "Beach"]) == 0
    assert main(["tag", str(p)]) == 0
    assert "Beach" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_copilot_switch_only_touches_its_own_entries(monkeypatch):
    import winreg
    from flicker.shell import copilot
    base = r"Software\FlickerTest-Copilot"
    monkeypatch.setattr(copilot, "BLOCKED_KEY", base + r"\Blocked")
    monkeypatch.setattr(copilot, "STATE_KEY", base + r"\State")
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, copilot.BLOCKED_KEY) as k:
            winreg.SetValueEx(k, "{11111111-2222-3333-4444-555555555555}", 0,
                              winreg.REG_SZ, "someone else's")
        handlers = {"{AAAAAAAA-0000-0000-0000-000000000001}": "Ask Copilot",
                    "{11111111-2222-3333-4444-555555555555}": "already blocked"}
        assert copilot.hide(handlers) == ["{AAAAAAAA-0000-0000-0000-000000000001}"]
        assert copilot.is_hidden()
        assert copilot.show() == ["{AAAAAAAA-0000-0000-0000-000000000001}"]
        assert copilot._blocked() == {"{11111111-2222-3333-4444-555555555555}"}
        assert not copilot._recorded()
    finally:
        from flicker.shell.classic import _delete_tree
        _delete_tree(winreg.HKEY_CURRENT_USER, base)


def test_app_opens_editor_with_settings_defaults(qapp, tmp_path):
    from shutter.app import ShutterApp
    from shutter.settings import settings
    pic = _photos(tmp_path)[0]
    settings().set("editor.quality", 77)
    settings().set("editor.format", "png")
    app = ShutterApp({"action": "view", "files": [str(pic)]})
    app._flush()
    app.run_action("edit", "", [str(pic)])
    ed = app.windows[-1]
    _wait(qapp, lambda: hasattr(ed, "fmt"))
    assert ed.fmt.currentData() == "png" and ed.quality.value() == 77
    assert app.viewers and app.viewers[0].current() == pic
    for w in app.viewers + app.windows:
        w._saved = True
        w.close()
    app.jobs.tray.hide()
