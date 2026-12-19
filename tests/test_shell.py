"""Right-click menu model, helper argument parsing, IPC merging and the native DLL."""
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from flicker.shell import menu as m
from flicker.shell.helper import parse
from flicker.tools.formats import AUDIO, IMAGE, VIDEO

ROOT = Path(__file__).resolve().parent.parent


def labels(item):
    return [c.label for c in item.children]


def find(item, item_id):
    if item.id == item_id:
        return item
    for c in item.children:
        if (hit := find(c, item_id)):
            return hit
    return None


def test_menu_per_kind():
    video = m.build_menu().for_kind(VIDEO)
    audio = m.build_menu().for_kind(AUDIO)
    assert "Play with Flicker" in labels(video) and "Play with Flicker" in labels(audio)
    assert find(video, "extract-audio") and not find(audio, "extract-audio")
    assert m.build_menu().for_kind(IMAGE) is None          # photos have Shutter's menu


def test_shutter_menu_has_the_photo_tools():
    from shutter import menu as sm
    menu = sm.build_menu()
    assert menu.label == "Shutter"
    ids = {c.id for c in menu.children}
    assert {"view", "edit", "resize", "upscale", "remove-location", "privacy-clean",
            "slideshow", "edit-info"} <= ids
    conv = find(menu, "convert")
    assert "ICO (multi-size icon)" in labels(conv) and "MP4" not in labels(conv)
    assert m.count(sm.classic_menu()) <= m.CLASSIC_LIMIT
    flicker_ids = {i.id for i in _walk(m.build_menu())}
    assert not {"resize", "remove-location", "privacy-clean", "slideshow"} & flicker_ids


def _walk(item):
    yield item
    for c in item.children:
        yield from _walk(c)


@pytest.mark.parametrize("kind", [VIDEO, AUDIO])
def test_classic_menu_fits_windows_limit(kind):
    assert m.count(m.classic_menu(kind)) <= m.CLASSIC_LIMIT


def test_presets_appear_and_are_trimmed_for_classic(monkeypatch):
    presets = [{"name": f"Preset {i}", "to": "mp4", "kinds": [VIDEO], "options": {}}
               for i in range(10)]
    monkeypatch.setattr(m, "user_presets", lambda: presets)
    full = find(m.build_menu().for_kind(VIDEO), "convert")
    assert "Preset 9" in labels(full)                      # modern menu: all presets
    classic = m.classic_menu(VIDEO)
    assert m.count(classic) <= m.CLASSIC_LIMIT             # classic: as many as fit


def test_menu_file_format(tmp_path):
    path = m.write_menu_file(tmp_path / "shellmenu.txt")
    lines = path.read_text("utf-8").splitlines()
    assert lines[0].startswith("exe\t")
    items = [ln.split("\t") for ln in lines if ln.startswith("item\t")]
    assert items[0][1:5] == ["0", "va", "-", "Flicker"]
    assert all(len(f) == 6 for f in items)
    assert any(f[4] == "MP4" and f[5] == "convert mp4" for f in items)


def test_parse_args_and_list_file(tmp_path):
    lst = tmp_path / "sel.txt"
    lst.write_text("C:/a.mp4\nC:/b c.mkv\n", "utf-8")
    req = parse(["convert", "mov", "x.mp4", f"@{lst}"])
    assert req["action"] == "convert" and req["param"] == "mov"
    assert [Path(f).name for f in req["files"]] == ["x.mp4", "a.mp4", "b c.mkv"]
    assert not lst.exists()                                # temp list is cleaned up
    with pytest.raises(SystemExit):
        parse(["explode", "x.mp4"])


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_ipc_server_receives_requests(monkeypatch):
    from flicker.shell import ipc
    monkeypatch.setattr(ipc, "PIPE", rf"\\.\pipe\flicker-test-{os.getpid()}")
    got, done = [], threading.Event()
    server = ipc.Server()
    server.start(lambda r: (got.append(r), len(got) == 3 and done.set()))
    for i in range(3):
        assert ipc.send({"action": "strip", "files": [f"f{i}"]}, timeout=2)
    assert done.wait(3)
    server.stop()
    assert sorted(r["files"][0] for r in got) == ["f0", "f1", "f2"]


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_player_channel_is_separate(monkeypatch):
    """The player's single-instance pipe doesn't collide with the tools helper's."""
    from flicker.shell import ipc
    assert ipc.PLAYER_PIPE != ipc.PIPE and "player" in ipc.PLAYER_PIPE
    pipe = rf"\\.\pipe\flicker-test-player-{os.getpid()}"
    got, done = [], threading.Event()
    server = ipc.Server(pipe)
    server.start(lambda r: (got.append(r), done.set()))
    assert ipc.send({"action": "open", "files": ["C:/x.mp4"]}, timeout=2, pipe=pipe)
    assert done.wait(3)
    server.stop()
    assert got == [{"action": "open", "files": ["C:/x.mp4"]}]
    lock_a, lock_b = ipc.ServerLock(f"t{os.getpid()}"), ipc.ServerLock(f"t{os.getpid()}")
    assert lock_a.try_acquire()
    t = threading.Thread(target=lambda: got.append(lock_b.try_acquire()))
    t.start()
    t.join()
    assert got[-1] is False                # a second instance can't become the server
    lock_a.release()


# --------------------------------------------------------------------------- native DLL
DLL = ROOT / "build" / "shell" / "FlickerShell.dll"
TOOL = ROOT / "build" / "shell" / "menutest.exe"


@pytest.mark.skipif(not (DLL.exists() and TOOL.exists()),
                    reason="native shell extension not built (native\\shell\\build.cmd)")
def test_native_menu_matches_file_types(tmp_path, monkeypatch):
    appdata = tmp_path / "appdata"
    (appdata / "Flicker").mkdir(parents=True)
    m.write_menu_file(appdata / "Flicker" / "shellmenu.txt")
    from shutter.menu import write_menu_file as write_shutter
    write_shutter(appdata / "Flicker" / "shuttermenu.txt")
    for name in ("a.mp4", "b.flac", "c.png", "d.txt"):
        (tmp_path / name).write_bytes(b"x")
    env = {**os.environ, "APPDATA": str(appdata)}

    def show(*files):
        r = subprocess.run([str(TOOL), str(DLL), *[str(tmp_path / f) for f in files]],
                           capture_output=True, text=True, env=env)
        return r.stdout

    video = show("a.mp4")
    assert "Extract audio >" in video and "Play with Flicker" in video
    audio = show("b.flac")
    assert "ALAC (Apple Lossless)" in audio and "MP4" not in audio
    photo = show("c.png")
    assert photo.startswith("Shutter >") and "Flicker" not in photo   # photos: Shutter only
    assert "Resize..." in photo and "Open with Shutter" in photo
    assert "Shutter" not in video
    assert show("a.mp4", "c.png").strip() == ""                 # mixed: neither app fits
    assert show("d.txt").strip() == ""                          # not media: no menu
