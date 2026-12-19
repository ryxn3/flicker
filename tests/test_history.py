"""Recent files and resume positions."""
import json
import os

from flicker import history as h


def test_resume_rules(tmp_path):
    hist = h.History(tmp_path / "history.json")
    hist.update("C:/a.mp4", 5, 600)
    assert hist.resume_position("C:/a.mp4") == 0          # too early to bother
    hist.update("C:/a.mp4", 300, 600)
    assert hist.resume_position("c:/A.mp4") == 300         # Windows paths: case-insensitive
    hist.update("C:/a.mp4", 590, 600)
    assert hist.resume_position("C:/a.mp4") == 0           # basically finished
    hist.update("C:/a.mp4", 300, 600)
    hist.finished("C:/a.mp4")
    assert hist.resume_position("C:/a.mp4") == 0
    assert hist.resume_position("C:/never.mp4") == 0


def test_recent_order_and_persistence(tmp_path, monkeypatch):
    clock = iter(range(1000, 2000))
    monkeypatch.setattr(h.time, "time", lambda: next(clock))
    hist = h.History(tmp_path / "history.json")
    for name in ("a", "b", "c"):
        hist.touch(f"C:/{name}.mp4")
    hist.touch("C:/a.mp4", "Title A")                      # reopened: back to the top
    hist.touch("https://example.com/live.m3u8")
    hist.save()
    again = h.History(tmp_path / "history.json")
    recent = [e["path"] for e in again.recent()]
    assert recent == ["https://example.com/live.m3u8"] + [
        os.path.abspath(f"C:/{n}.mp4") for n in ("a", "c", "b")]
    assert again.recent()[1]["title"] == "Title A"
    assert len(again.recent(2)) == 2


def test_relative_paths_are_stored_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    hist = h.History(tmp_path / "history.json")
    hist.touch("clip.mp4")
    hist.update("clip.mp4", 50, 100)
    assert hist.recent()[0]["path"] == str(tmp_path / "clip.mp4")
    assert hist.resume_position(str(tmp_path / "clip.mp4")) == 50


def test_trim_and_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(h, "MAX_ENTRIES", 3)
    hist = h.History(tmp_path / "history.json")
    for i in range(5):
        hist.entries[f"k{i}"] = {"path": f"C:/{i}.mp4", "time": i}
    hist.touch("C:/new.mp4")
    assert len(hist.entries) == 3 and "k0" not in hist.entries
    hist.clear_recent()
    assert hist.recent() == []


def test_damaged_file_starts_fresh(tmp_path):
    (tmp_path / "history.json").write_text("{oops", "utf-8")
    assert h.History(tmp_path / "history.json").recent() == []
    (tmp_path / "history.json").write_text(json.dumps({"entries": {"x": {"no": "path"}}}),
                                           "utf-8")
    assert h.History(tmp_path / "history.json").recent() == []
