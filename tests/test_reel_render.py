"""Reel: filtergraph generation, export through the job queue, preview chunks, UI smoke."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import requires_ffmpeg
from flicker.tools.encoders import EncoderCaps
from flicker.tools.errors import ToolError
from reel import ops, render
from reel.model import Media, Project


def media(mid, duration=10.0, w=1280, h=720, video=True, audio=True, still=False):
    return Media(id=mid, path=f"C:/m/{mid}.mp4", duration=duration, width=w, height=h,
                 fps=30, has_video=video, has_audio=audio, still=still)


def project():
    p = Project.new(width=1280, height=720, fps=30.0)
    for m in (media("a"), media("b", 6.0, 640, 480), media("song", 30.0, video=False),
              media("pic", 0, 800, 800, audio=False, still=True)):
        p.add_media(m)
    return p


def put(p, mid, start, track=0, **kw):
    clips = ops.make_clips(p, p.media_by_id(mid), start, **kw)
    ops.place(p, clips, {"video": p.video_tracks[track], "audio": p.audio_tracks[track]})
    return clips


# --------------------------------------------------------------------------- graph text
def test_empty_window_is_black_and_silent():
    p = project()
    g = render.build_graph(p, 0, 60)
    assert g.inputs == []
    assert "color=c=black:s=1280x720:r=30" in g.filter
    assert "[base]trim=end_frame=60" in g.filter
    assert "atrim=end_sample=96000[bed]" in g.filter and "[bed]anull[aout]" in g.filter
    assert (g.duration, g.frames) == (2.0, 60)


def test_clip_inputs_are_seeked_and_conformed():
    p = project()
    v, a = put(p, "a", 30, src_in=2.0, length=90)
    g = render.build_graph(p, 0, 150)
    # video and audio each get an input seeked to the clip's source in-point
    assert g.inputs.count("-ss") == 2 and "2" in g.inputs
    i = g.inputs.index("-ss")
    assert g.inputs[i + 1] == "2"
    assert "fps=30" in g.filter and "trim=end_frame=90" in g.filter
    assert "setpts=PTS-STARTPTS+1/TB" in g.filter           # placed at 1 s
    assert "adelay=delays=48000S:all=1" in g.filter         # audio at 1 s
    assert "amix=inputs=2:normalize=0" in g.filter
    assert "scale=1280:720" in g.filter                     # fits the 1280x720 canvas


def test_window_starting_inside_a_clip_seeks_further():
    p = project()
    put(p, "a", 0, src_in=1.0, length=300)
    g = render.build_graph(p, 120, 240)
    i = g.inputs.index("-ss")
    assert float(g.inputs[i + 1]) == pytest.approx(5.0)     # 1 s + 120 frames
    assert "trim=end_frame=120" in g.filter


def test_letterboxed_source_keeps_aspect_and_transform():
    p = project()
    (v, _a) = put(p, "b", 0, length=30)                     # 640x480 in 1280x720
    v.transform.zoom = 0.5
    v.transform.x = 100
    v.transform.rotation = 90
    v.transform.crop_left = 40
    v.opacity = 0.5
    g = render.build_graph(p, 0, 30)
    assert "crop=600:480:40:0" in g.filter
    assert "scale=450:360" in g.filter                      # fit 600x480 to 720 high, x0.5
    assert "rotate=a=1.570796" in g.filter and "lut=a=val*0.5" in g.filter
    assert "x=(main_w-overlay_w)/2+100" in g.filter
    small = render.build_graph(p, 0, 30, 640, 360)          # preview size scales too
    assert "scale=224:180" in small.filter and "+50:" in small.filter


def test_hidden_disabled_muted_and_solo():
    p = project()
    put(p, "a", 0, length=30)
    put(p, "song", 0, track=1, length=30)
    g = render.build_graph(p, 0, 30)
    assert g.filter.count("overlay=") == 1 and "amix=inputs=3" in g.filter
    p.video_tracks[0].mute = True
    p.audio_tracks[1].solo = True
    g = render.build_graph(p, 0, 30)
    assert "overlay=" not in g.filter and "amix=inputs=2" in g.filter
    p.audio_tracks[1].clips[0].enabled = False
    assert "[bed]anull[aout]" in render.build_graph(p, 0, 30).filter


def test_higher_tracks_are_overlaid_last():
    p = project()
    put(p, "a", 0, track=1, length=30)
    put(p, "b", 0, track=0, length=30)
    g = render.build_graph(p, 0, 30)
    first = g.filter.index("[0:v]")
    assert g.inputs[g.inputs.index("-i") + 1] == "C:/m/b.mp4"   # V1 first
    assert first < g.filter.index("[1:v]")


def test_dissolve_uses_handles_on_both_sides():
    p = project()
    a = put(p, "a", 0, src_in=1.0, length=60)
    b = put(p, "b", 60, src_in=1.0, length=60)
    ops.add_transition(p, b[0], "dissolve", 20)
    ops.add_transition(p, b[1], "dissolve", 20)
    g = render.build_graph(p, 0, 120)
    # outgoing clip runs 10 frames past the cut, incoming starts 10 frames early
    assert "trim=end_frame=70" in g.filter
    seeks = [float(g.inputs[i + 1]) for i, x in enumerate(g.inputs) if x == "-ss"]
    assert pytest.approx(1.0 - 10 / 30) in seeks
    assert "fade=t=in:st=0:d=0.666667:alpha=1" in g.filter
    assert "setpts=PTS-STARTPTS+1.666667/TB" in g.filter    # B placed at 60-10 frames
    assert "afade=t=in:st=0:d=0.666667:curve=qsin" in g.filter
    assert "afade=t=out:st=1.666667:d=0.666667:curve=qsin" in g.filter   # A: 60+10 frames


def test_missing_handles_hold_the_first_frame():
    p = project()
    put(p, "a", 0, length=60)
    b = put(p, "b", 60, length=60)                          # src_in 0: nothing before it
    ops.add_transition(p, b[0], "wipe_left", 30)
    g = render.build_graph(p, 0, 120)
    assert "tpad=start_mode=clone:start_duration=0.5" in g.filter
    assert "geq=" in g.filter and "enable='lt(t,1)'" in g.filter


def test_dip_and_slide_transitions():
    p = project()
    put(p, "a", 0, length=60)
    b = put(p, "b", 60, length=60)
    ops.add_transition(p, b[0], "dip", 30)
    g = render.build_graph(p, 0, 120)
    assert "fade=t=out:st=1.5:d=0.5" in g.filter            # A to black over its last 15
    assert "fade=t=in:st=0:d=0.5" in g.filter               # B from black
    b[0].transition.kind = "slide_left"
    g = render.build_graph(p, 0, 120)
    assert "+main_w*(1-clip((t-1.5)/1,0,1))" in g.filter


def test_title_layer(tmp_path):
    p = project()
    t = ops.add_title(p, p.video_tracks[1], 15, 2.0, "Hello: 'world'\n100%")
    t.title.box = True
    t.title.outline = 4
    t.fade_in = 0.5
    g = render.build_graph(p, 0, 90, workdir=str(tmp_path))
    (path, text), = [(k, v) for k, v in g.files.items()]
    assert text == "Hello: 'world'\n100%"                   # no escaping needed in textfile
    assert "expansion=none" in g.filter and "drawtext=" in g.filter
    assert "box=1" in g.filter and "borderw=4" in g.filter
    assert "fade=t=in:st=0:d=0.5:alpha=1" in g.filter
    assert render.escape_path(r"C:\a b\it's.txt") == r"'C\:/a b/it\'s.txt'"


def test_photo_input_loops():
    p = project()
    put(p, "pic", 0)
    g = render.build_graph(p, 0, 150)
    assert g.inputs[:2] == ["-loop", "1"]
    assert "scale=720:720" in g.filter                       # square photo, fit to height


def test_render_range_and_export_plan(tmp_path):
    p = project()
    put(p, "a", 0, length=90)
    for m in p.media:                                   # export refuses offline media
        m.path = str(tmp_path / f"{m.id}.mp4")
        Path(m.path).write_bytes(b"")
    assert render.render_range(p) == (0, 90)
    p.mark_in, p.mark_out = 30, 59
    assert render.render_range(p, use_marks=True) == (30, 60)
    opts = render.ExportOptions(format="mkv", codec="hevc", height=360, use_marks=True)
    plan = render.export_plan(p, opts, EncoderCaps(hw={"hevc": "hevc_nvenc"}), True,
                              str(tmp_path))
    args = plan.passes[0]
    assert plan.ext == ".mkv" and plan.duration == pytest.approx(1.0)
    assert "hevc_nvenc" in args and plan.hw_encoder == "hevc_nvenc"
    assert args[args.index("-/filter_complex") + 1] == str(tmp_path / "graph.txt")
    assert "s=640x360" in (tmp_path / "graph.txt").read_text()
    soft = render.export_plan(p, opts, EncoderCaps(hw={"hevc": "hevc_nvenc"}), False,
                              str(tmp_path))
    assert "libx265" in soft.passes[0]
    with pytest.raises(ToolError):
        render.ExportOptions(format="mp4", codec="vp9").validate()
    with pytest.raises(ToolError):
        render.render_range(Project.new())


# --------------------------------------------------------------------------- real renders
def _make_sources(media_dir, tmp_path):
    from flicker.tools import ffbin
    ff = ffbin.ffmpeg()
    b = tmp_path / "bars.mp4"
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "smptebars=s=320x240:r=25",
                    "-f", "lavfi", "-i", "sine=frequency=660", "-t", "4", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(b)], stdin=subprocess.DEVNULL,
                   check=True)
    return [str(media_dir / "clip.mp4"), str(b), str(media_dir / "tone.flac")]


def _edit(paths):
    from reel.media import probe_media
    p = Project.new(width=320, height=180, fps=30.0, name="Test edit")
    clip, bars, tone = (p.add_media(probe_media(x)) for x in paths)
    a = put(p, clip.id, 0, src_in=1.0, length=60)
    b = put(p, bars.id, 60, src_in=0.5, length=60)
    ops.add_transition(p, b[0], "dissolve", 12)
    ops.add_transition(p, b[1], "dissolve", 12)
    t = ops.add_title(p, p.video_tracks[1], 20, 1.0, "Reel")
    t.title.size = 40
    ops.place(p, ops.make_clips(p, tone, 0, length=90),
              {"video": p.video_tracks[0], "audio": p.audio_tracks[1]})
    ops.split_at(p, 100)
    return p


def _probe(path):
    from flicker.tools import ffbin
    r = subprocess.run([ffbin.ffprobe(), "-v", "error", "-count_frames", "-print_format",
                        "json", "-show_streams", "-show_format", str(path)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


@requires_ffmpeg
def test_export_job_renders_the_timeline(media_dir, tmp_path):
    from flicker.tools.jobs import JobQueue, State
    p = _edit(_make_sources(media_dir, tmp_path))
    p.save(tmp_path / "t.reel")
    p = Project.load(tmp_path / "t.reel")
    out = tmp_path / "out.mp4"
    job = render.export_job(p, render.ExportOptions(format="mp4", codec="h264", hw=False),
                            str(out))
    q = JobQueue(workers=1)
    q.add(job)
    q.wait()
    assert job.state == State.DONE, (job.message, job.details[-1500:])
    info = _probe(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (v["width"], v["height"], v["codec_name"]) == (320, 180, "h264")
    assert int(v["nb_read_frames"]) == 120
    assert float(info["format"]["duration"]) == pytest.approx(4.0, abs=0.1)
    assert a["codec_name"] == "aac"


@requires_ffmpeg
def test_export_frames_show_the_edit(media_dir, tmp_path):
    """Pixel check: black where nothing is, the bars clip after the cut."""
    from flicker.tools import ffbin
    from PIL import Image
    p = _edit(_make_sources(media_dir, tmp_path))
    p.video_tracks[0].clips[0].start = 15      # leave a black gap at the start
    p.video_tracks[0].clips[0].length = 45
    p.video_tracks[1].clips.clear()
    opts = render.ExportOptions(format="mkv", codec="h264", hw=False)
    plan = render.export_plan(p, opts, EncoderCaps(), False, str(tmp_path))
    out = tmp_path / "o.mkv"
    args = [str(out) if a == "{out}" else a for a in plan.passes[0]]
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", *args], stdin=subprocess.DEVNULL,
                   check=True)
    frames = tmp_path / "f%d.png"
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-i", str(out), "-vf",
                    r"select='eq(n\,5)+eq(n\,110)'", "-fps_mode", "passthrough", str(frames)],
                   stdin=subprocess.DEVNULL, check=True)
    black = Image.open(tmp_path / "f1.png").convert("L")
    assert black.getextrema()[1] < 30
    bars = Image.open(tmp_path / "f2.png").convert("RGB")
    assert max(bars.getpixel((10, 40))) < 30                 # pillarbox (4:3 in 16:9)
    left = bars.getpixel((60, 40))                           # SMPTE bars: grey first bar
    assert min(left) > 150


@requires_ffmpeg
def test_preview_chunks_and_edl(media_dir, tmp_path):
    import threading
    from reel.preview import PreviewEngine
    p = _edit(_make_sources(media_dir, tmp_path))
    done = threading.Event()
    eng = PreviewEngine(tmp_path / "cache",
                        on_ready=lambda c: eng.ready_count() == len(eng.chunks) and done.set())
    try:
        chunks = eng.update(p, height=120)
        assert len(chunks) == 1 and chunks[0].b == 120
        assert done.wait(60)
        edl = eng.write_edl()
        text = open(edl, encoding="utf-8").read().splitlines()
        assert text[0] == "# mpv EDL v0" and text[1].endswith(",0,4.000000")
        assert "blank" not in text[1]
        assert b"\r" not in Path(edl).read_bytes()           # mpv only reads LF headers
        # unchanged project: nothing to render again; an edit re-renders
        again = eng.update(p, height=120)
        assert all(c.ready for c in again) and eng.pending() == 0
        p.video_tracks[0].clips[0].opacity = 0.5
        assert not eng.update(p, height=120)[0].ready
    finally:
        eng.shutdown()


# --------------------------------------------------------------------------- UI smoke
@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
    for w in app.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, 0)


def test_window_edits_undo_and_save(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_NO_PLAYER", "1")
    from reel.ui.window import MainWindow
    w = MainWindow()
    try:
        p = w.project
        for m in (media("a"), media("b", 6.0)):
            p.add_media(m)
        w.pool.refresh()
        w.drop_media([p.media_by_id("a"), p.media_by_id("b")], None, 0, False)
        assert p.duration() == 480
        assert (p.width, p.height) == (1280, 720)            # adopted from the first clip
        w.seek_frame(150)
        w.split_playhead()
        assert len(p.video_tracks[0].clips) == 3
        w.select({p.video_tracks[0].clips[1].id})
        w.add_transition()
        assert p.video_tracks[0].clips[1].transition is not None
        w.add_title(30)
        assert any(c.kind == "title" for c in w.project.clips())
        last = w.project.video_tracks[0].clips[2]
        w.select({c.id for c in w.expand_linked([last])})   # video + its audio
        w.ripple_delete_selected()
        assert w.project.duration() == 300
        w.undo()
        assert w.project.duration() == 480
        w.redo()
        assert w.project.duration() == 300
        w.select({w.project.clips()[0].id})                  # inspector builds every section
        w.select([], transition=w.project.video_tracks[0].clips[1].id)
        w.timeline.zoom_fit()
        w.timeline.repaint()
        assert w._save_to(str(tmp_path / "x.reel"))
        assert not w.history.dirty()
        again = Project.load(tmp_path / "x.reel")
        assert again.to_dict() == w.project.to_dict()
    finally:
        w.history.mark_saved()
        w.preview.shutdown()
        w.close()
