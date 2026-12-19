"""Tag reading/writing (lossless), cover art, chapters and undo, on real files."""
import subprocess

import pytest

from flicker.tools import tags
from flicker.tools.errors import ToolError

FORMATS = {  # name -> ffmpeg args creating a 1 s file
    "a.mp3": ["-f", "lavfi", "-i", "sine=d=1"],
    "a.flac": ["-f", "lavfi", "-i", "sine=d=1"],
    "a.m4a": ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac"],
    "a.ogg": ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "libvorbis"],
    "a.opus": ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "libopus"],
    "a.wav": ["-f", "lavfi", "-i", "sine=d=1"],
    "a.aiff": ["-f", "lavfi", "-i", "sine=d=1"],
    "a.wma": ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "wmav2"],
    "v.mp4": ["-f", "lavfi", "-i", "testsrc2=s=160x120:d=1", "-c:v", "libx264"],
    "v.mkv": ["-f", "lavfi", "-i", "testsrc2=s=160x120:d=1", "-c:v", "libx264"],
    "v.webm": ["-f", "lavfi", "-i", "testsrc2=s=160x120:d=1", "-c:v", "libvpx-vp9"],
}


@pytest.fixture()
def files(tmp_path, media_dir):
    from flicker.tools import ffbin
    for name, args in FORMATS.items():
        subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", *args, str(tmp_path / name)],
                       check=True)
    from PIL import Image
    Image.new("RGB", (32, 32), (250, 160, 30)).save(tmp_path / "cover.jpg")
    return tmp_path


@pytest.mark.parametrize("name", sorted(FORMATS))
def test_round_trip_and_undo(files, name):
    path = str(files / name)
    cover = (files / "cover.jpg").read_bytes()
    before = tags.read(path)
    supports_cover = before.supports_cover
    changes = {"title": "Ünïcode = title; #1", "artist": "Artist", "comment": "Line"}
    if name.startswith("a."):
        changes["track"] = "3/12"
    tags.write(path, changes, cover=cover if supports_cover else tags._KEEP)
    after = tags.read(path)
    assert after.fields["title"] == "Ünïcode = title; #1"
    assert after.fields["artist"] == "Artist"
    if "track" in changes and after.backend != "asf":
        assert after.fields["track"] in ("3/12", "3")
    if supports_cover:
        assert after.cover == cover
    assert tags.can_undo(path)
    tags.undo(path)
    restored = tags.read(path)
    assert restored.fields.get("title", "") == before.fields.get("title", "")
    assert (restored.cover is None) == (before.cover is None)
    assert not tags.can_undo(path)


def test_only_changed_fields_are_touched(files):
    path = str(files / "a.flac")
    tags.write(path, {"album": "Keep me", "title": "Old"})
    tags.write(path, {"title": "New"})
    t = tags.read(path)
    assert t.fields["title"] == "New" and t.fields["album"] == "Keep me"
    tags.write(path, {"album": ""})          # empty value deletes the field
    assert "album" not in tags.read(path).fields


@pytest.mark.parametrize("name", ["v.mp4", "v.mkv"])
def test_chapters(files, name):
    path = str(files / name)
    tags.write(path, {}, chapters=[tags.Chapter(0, 0.4, "Intro"), tags.Chapter(0.4, 1, "A=B")])
    chapters = tags.read(path).chapters
    assert [c.title for c in chapters] == ["Intro", "A=B"]
    assert abs(chapters[1].start - 0.4) < 0.01


def test_cover_unsupported_and_bad_track(files):
    with pytest.raises(ToolError):
        tags.write(str(files / "a.wma"), {}, cover=b"\xff\xd8x")
    with pytest.raises(ToolError):
        tags.write(str(files / "a.m4a"), {"track": "three"})


def test_backup_copy(files, tmp_path):
    from flicker.paths import config_dir
    tags.write(str(files / "a.mp3"), {"title": "x"}, backup=True)
    assert list((config_dir() / "backups").glob("* a.mp3"))
