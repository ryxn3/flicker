"""Reel: Remove silence (detection on a real file, range maths, cutting in sync)."""
import subprocess

import pytest

from reel import ops, silence
from reel.model import Media, Project


def put(p, mid, start, src_in=0.0, length=None):
    clips = ops.make_clips(p, p.media_by_id(mid), start, src_in, length)
    ops.place(p, clips, {"video": p.video_tracks[0], "audio": p.audio_tracks[0]})
    return clips


def proj_with(duration=10.0, video=True):
    p = Project.new(fps=30.0)
    p.add_media(Media(id="m", path="C:/x.mp4", duration=duration, width=640, height=360,
                      fps=30.0, has_video=video, has_audio=True))
    return p


def test_quiet_parts_become_frame_ranges_with_padding():
    p = proj_with()
    clips = put(p, "m", 0)
    sil = {"m": ((2.0, 4.0), (7.0, 7.2))}            # the 0.2 s one is too short after padding
    r = silence.timeline_ranges(p, silence.sound_clips(p, clips), sil, keep_seconds=0.15)
    assert r == [(65, 115)]                           # 2.15-3.85 s, inside whole frames


def test_ranges_follow_trimmed_and_moved_clips():
    p = proj_with()
    clips = put(p, "m", 90, src_in=1.0, length=150)  # source 1-6 s placed at 3 s
    r = silence.timeline_ranges(p, silence.sound_clips(p, clips), {"m": ((2.0, 4.0),)}, 0.0)
    assert r == [(90 + 30, 90 + 90)]


def test_only_cut_where_every_chosen_clip_is_quiet():
    p = proj_with()
    p.add_media(Media(id="music", path="C:/m.mp3", duration=10.0, has_audio=True))
    voice = put(p, "m", 0)
    music = ops.make_clips(p, p.media_by_id("music"), 0)
    ops.place(p, music, {"audio": p.audio_tracks[1], "video": p.video_tracks[0]})
    sil = {"m": ((2.0, 4.0),), "music": ((3.0, 5.0),)}
    r = silence.timeline_ranges(p, silence.sound_clips(p, voice + music), sil, 0.0)
    assert r == [(90, 120)]                           # 3-4 s: both quiet


def test_cut_keeps_picture_and_sound_in_sync():
    p = proj_with()
    put(p, "m", 0)
    removed = silence.cut_ranges(p, [(60, 120), (180, 210)])
    assert removed == 90
    v, a = p.video_tracks[0].clips, p.audio_tracks[0].clips
    assert [(c.start, c.end, round(c.src_in, 3)) for c in v] == \
           [(c.start, c.end, round(c.src_in, 3)) for c in a]
    assert [(c.start, c.end) for c in v] == [(0, 60), (60, 120), (120, 210)]
    assert [round(c.src_in, 3) for c in v] == [0.0, 4.0, 7.0]
    # the pieces of each side stay linked to their partner
    assert all(x.link and x.link == y.link for x, y in zip(v, a))


def test_locked_tracks_are_not_touched():
    p = proj_with()
    put(p, "m", 0)
    p.audio_tracks[0].lock = True
    silence.cut_ranges(p, [(60, 120)])
    assert [(c.start, c.end) for c in p.audio_tracks[0].clips] == [(0, 300)]


@pytest.fixture(scope="module")
def gappy(tmp_path_factory):
    from flicker.tools.ffbin import ffmpeg
    out = tmp_path_factory.mktemp("sil") / "gappy.wav"
    # 1 s tone, 1.5 s silence, 1 s tone, 0.3 s silence (too short), 1 s tone
    expr = ("sin(2*PI*440*t)*0.5*(lt(t,1)+between(t,2.5,3.5)+between(t,3.8,4.8))")
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc='{expr}':s=16000:d=4.8", str(out)],
                   stdin=subprocess.DEVNULL, check=True, capture_output=True)
    return str(out)


def test_detect_finds_the_long_pause_only(gappy):
    found = silence.detect(gappy, -35.0, 0.6)
    assert len(found) == 1
    s, e = found[0]
    assert s == pytest.approx(1.0, abs=0.05) and e == pytest.approx(2.5, abs=0.05)
