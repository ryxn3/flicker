"""Trim, rotate, normalize, merge, thumbnails, resize and rename on real files."""
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from flicker.tools import rename, tasks
from flicker.tools.errors import ToolError
from flicker.tools.jobs import JobQueue, State
from flicker.tools.probe import probe
from flicker.util import parse_time


def run(jobs):
    q = JobQueue(workers=3)
    for j in jobs:
        q.add(j)
    q.wait()
    for j in jobs:
        assert j.state == State.DONE, (j.title, j.message, j.details[-600:])
    return jobs


@pytest.fixture(scope="module")
def clips(tmp_path_factory, media_dir):
    from flicker.tools import ffbin
    d = tmp_path_factory.mktemp("clips")
    ff = lambda *a: subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", *a], check=True)
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6", "-f", "lavfi", "-i", "sine=d=6",
       "-c:v", "libx264", "-g", "30", "-c:a", "aac", str(d / "a.mp4"))
    ff("-i", str(d / "a.mp4"), "-c", "copy", str(d / "b.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=256x144:r=25:d=3", "-f", "lavfi",
       "-i", "sine=d=3:f=880", "-c:v", "libx264", "-c:a", "libopus", str(d / "c.mkv"))
    ff("-f", "lavfi", "-i", "sine=d=5", "-af", "volume=0.05", str(d / "quiet.mp3"))
    return d


def test_trim_lossless_and_precise(clips):
    lossless, precise = run(tasks.trim([str(clips / "a.mp4")], 2.0, 4.0)
                            + tasks.trim([str(clips / "a.mp4")], 2.5, 4.0, precise=True))
    # Keyframes every 1 s: the lossless cut starts at the keyframe at 2 s.
    assert abs(probe(lossless.output).duration - 2.0) < 0.15
    assert abs(probe(precise.output).duration - 1.5) < 0.1
    with pytest.raises(ToolError):
        from flicker.tools.encoders import EncoderCaps
        from flicker.tools.plan import build_trim
        build_trim(probe(str(clips / "a.mp4")), 3, 3, False, EncoderCaps())


def test_rotate_flag_and_reencode(clips):
    flag, flip = run(tasks.rotate([str(clips / "a.mp4")], "rotate-right")
                     + tasks.rotate([str(clips / "c.mkv")], "flip-h"))
    assert "losslessly" in flag.message and probe(flag.output).video[0].rotation == -90
    assert "Re-encoded" in flip.message and probe(flip.output).video[0].width == 256


def _loudness(path):
    from flicker.tools import ffbin
    from flicker.tools.plan import parse_loudnorm
    r = subprocess.run([ffbin.ffmpeg(), "-hide_banner", "-i", path, "-af",
                        "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    return float(parse_loudnorm(r.stderr)["input_i"])


def test_normalize_reaches_target(clips):
    job, = run(tasks.normalize([str(clips / "quiet.mp3")]))
    assert _loudness(str(clips / "quiet.mp3")) < -30
    assert abs(_loudness(job.output) - -16) < 1.5
    assert probe(job.output).audio[0].sample_rate == 44100   # not loudnorm's 192 kHz


def test_merge_lossless_and_reencode(clips):
    same, mixed = run(tasks.merge([str(clips / "a.mp4"), str(clips / "b.mp4")])
                      + tasks.merge([str(clips / "a.mp4"), str(clips / "c.mkv")]))
    assert same.remuxed and abs(probe(same.output).duration - 12) < 0.2
    info = probe(mixed.output)
    assert not mixed.remuxed and abs(info.duration - 9) < 0.3
    assert (info.video[0].width, info.video[0].height) == (320, 180)
    assert Path(same.output) != Path(mixed.output)       # parallel jobs got distinct names


def test_contact_sheet(clips):
    job, = run(tasks.contact_sheet([str(clips / "a.mp4")], cols=3, rows=2))
    w, h = Image.open(job.output).size
    assert w > 3 * 100 and h > 2 * 50


def test_resize_and_rotate_images(tmp_path):
    p = tmp_path / "big.jpg"
    Image.new("RGB", (4000, 2000), (9, 9, 9)).save(p)
    from shutter import tasks as photo_tasks
    half, fit, rot = run(photo_tasks.resize([str(p)], percent=50)
                         + photo_tasks.resize([str(p)], max_w=1000, max_h=1000)
                         + tasks.rotate([str(p)], "rotate-left"))
    assert Image.open(half.output).size == (2000, 1000)
    assert Image.open(fit.output).size == (1000, 500)
    assert "losslessly" in rot.message
    assert Image.open(rot.output).getexif()[0x0112] == 8


def test_rename_plan(tmp_path):
    from flicker.tools import tags, ffbin
    for i, title in enumerate(["Song: One", "Two"], 1):
        f = tmp_path / f"x{i}.mp3"
        subprocess.run([ffbin.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=d=0.5",
                        str(f)], check=True)
        tags.write(str(f), {"artist": "Band", "title": title, "track": str(i)})
    (tmp_path / "x3.mp3").write_bytes((tmp_path / "x1.mp3").read_bytes())
    tags.write(str(tmp_path / "x3.mp3"), {"artist": ""})
    files = [str(tmp_path / f"x{i}.mp3") for i in (1, 2, 3)]
    items = rename.plan(files, "{track:02} {artist} - {title}")
    names = [Path(i.dst).name if i.dst else i.reason for i in items]
    assert names[0] == "01 Band - Song_ One.mp3"          # ":" is not allowed in names
    assert names[1] == "02 Band - Two.mp3"
    assert "artist" in names[2]
    assert rename.apply(items) == []
    assert (tmp_path / "02 Band - Two.mp3").exists()
    with pytest.raises(ToolError):
        rename.plan(files[1:2], "{nonsense}")


@pytest.mark.parametrize("text,seconds", [("83.5", 83.5), ("1:23.5", 83.5), ("1:00:00", 3600)])
def test_parse_time(text, seconds):
    assert parse_time(text) == seconds
