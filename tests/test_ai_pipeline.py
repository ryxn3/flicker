"""AI upscaling / motion blur planning, the frame pipeline, the video and photo editors' models."""
import io
import os
import subprocess
from pathlib import Path

import pytest

from flicker.tools import ai, edit as E, framepipe as fp
from shutter import photo
from flicker.tools.errors import ToolError

HAVE_AI = all(ai.available().values())
# The ncnn tools and Anime4K need a Vulkan GPU; hosted CI runners (CI=true) have none.
ON_CI = os.environ.get("CI", "").lower() == "true"
needs_ai = pytest.mark.skipif(not HAVE_AI or ON_CI,
                              reason="needs the AI tools (setup_deps.py) and a Vulkan GPU")


# --------------------------------------------------------------------------- planning
@pytest.mark.parametrize("factor", ai.FACTORS)
@pytest.mark.parametrize("model", ["photo", "cugan", "anime", "fast"])
def test_passes_reach_the_exact_factor(factor, model):
    passes = ai.plan_passes(factor, model)
    assert 1 <= len(passes) <= 2
    m = ai.MODELS[model]
    # Real-ESRGAN's 4x-only models render 4x for 2x/3x (scaled down after); everything
    # else lands exactly on the factor.
    exact = factor > 4 or factor in m.native
    assert ai.ai_scale(factor, model) == pytest.approx(factor if exact else 4)


@pytest.mark.parametrize("factor", ai.FACTORS)
@pytest.mark.parametrize("denoise", list(ai.DENOISE))
def test_every_cugan_choice_uses_a_real_model_file(factor, denoise):
    passes = ai.plan_passes(factor, "cugan", denoise)
    assert all(p.engine == "realcugan" for p in passes)
    scale = 1
    for i, p in enumerate(passes):
        scale *= p.scale
        assert p.model in ai.CUGAN_MODELS and p.noise in ai.CUGAN_MODELS[p.model][p.scale]
        if i:
            assert p.noise <= 0           # the second pass never denoises again
        if ai.available()["realcugan"]:
            tag = {-1: "conservative", 0: "no-denoise"}.get(p.noise, f"denoise{p.noise}x")
            base = ai.realcugan_exe().parent / p.model / f"up{p.scale}x-{tag}"
            assert base.with_suffix(".param").is_file() and base.with_suffix(".bin").is_file()
    assert scale == factor
    assert passes[0].scale <= passes[-1].scale    # the cheaper pass first


def test_cugan_fallbacks_and_requested_levels():
    assert ai.cugan_model(2, 1) == ("models-se", 1)          # light exists at 2x
    assert ai.cugan_model(4, 1) == ("models-se", -1)         # light -> conservative
    assert ai.cugan_model(3, 2) == ("models-pro", 3)         # medium -> strong
    assert ai.cugan_model(2, -1) == ("models-pro", -1)       # pro preferred


def test_anime4k_filter_and_limits():
    with pytest.raises(ValueError):
        ai.plan_passes(2, "anime4k")
    assert [ai.anime4k_mode(h) for h in (1080, 720, 480)] == ["A", "B", "C"]
    assert "colorspace=bt709" in ai.color_tags(1920, 1080)
    assert "colorspace=smpte170m" in ai.color_tags(720, 480)
    assert "colorspace=bt2020nc" in ai.color_tags(3840, 2160, "bt2020nc")
    assert ai.filter_path(r"C:\it's here\a.glsl") == "C\\:/it\\'s here/a.glsl"
    e = _edit()
    e.upscale.factor, e.upscale.model = 6, "anime4k"
    with pytest.raises(ToolError):
        e.validate()
    e.upscale.factor = 2
    assert e.anime4k() and not e.needs_pipeline() and e.uses_ai()
    e.blur.enabled = True
    assert e.needs_pipeline()


@pytest.mark.skipif(not ai.available()["anime4k"], reason="Anime4K not installed")
def test_anime4k_shader_and_plan(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    shader = ai.anime4k_shader("A").read_text("utf-8")
    for name in ai.ANIME4K_MODES["A"]:      # every stage, in full, in the one file
        assert (ai.anime4k_dir() / f"Anime4K_{name}.glsl").read_text("utf-8") in shader
    assert shader.count("//!HOOK") >= len(ai.ANIME4K_MODES["A"])
    e = _edit()
    e.upscale.factor, e.upscale.model = 2, "anime4k"
    from flicker.tools.encoders import EncoderCaps
    args = E.build_plan(e, EncoderCaps(), True).passes[0]
    i = args.index("-i")
    assert args[:i][:len(ai.ANIME4K_HW)] == ai.ANIME4K_HW and "-hwaccel" in args[:i]
    soft = E.build_plan(e, EncoderCaps(), False).passes[0]     # software retry: CPU decode
    assert "-hwaccel" not in soft[:soft.index("-i")]
    graph = args[args.index("-filter_complex") + 1]
    assert "libplacebo=w=3840:h=2160" in graph and "custom_shader_path=" in graph


def test_gpu_ahead_keeps_order_cleans_up_and_reports_errors(tmp_path):
    class J:
        def check(self):
            pass
    folders = []

    def work():
        for i in range(4):
            d = tmp_path / f"c{i}"
            d.mkdir()
            files = []
            for k in range(3):
                f = d / f"{k}.png"
                f.write_bytes(bytes([i, k]))
                files.append(f)
            folders.append(d)
            yield files, d
        yield [b"end"], None
    out = list(fp._gpu_ahead(J(), work))
    assert out == [bytes([i, k]) for i in range(4) for k in range(3)] + [b"end"]
    assert not any(d.exists() for d in folders)

    def broken():
        yield [b"x"], None
        raise ToolError("GPU fell over")
    with pytest.raises(ToolError):
        list(fp._gpu_ahead(J(), broken))


def test_fast_model_uses_native_scales_and_names():
    assert ai.plan_passes(2, "fast") == [ai.Pass("realesr-animevideov3-x2", 2, 0)]
    assert ai.plan_passes(8, "photo")[0].resize_after == 0.5
    with pytest.raises(ValueError):
        ai.plan_passes(5)


def test_size_limits():
    assert ai.video_limit_reason(1920, 1080, 4) == ""                # 8K is fine
    assert "8K" in ai.video_limit_reason(1920, 1080, 6)
    assert ai.max_factor(480, 270, video=True) == 16
    assert ai.image_limit_reason(4000, 3000, 16)                    # 3 gigapixels
    assert ai.max_factor(4000, 3000, video=False) == 4


# --------------------------------------------------------------------------- pipeline bits
def _png(color) -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(b, "PNG")
    return b.getvalue()


def test_read_pngs_splits_a_stream():
    frames = [_png((i * 40, 0, 0)) for i in range(5)]
    got = list(fp.read_pngs(io.BytesIO(b"".join(frames))))
    assert got == frames
    with pytest.raises(ToolError):
        list(fp.read_pngs(io.BytesIO(b"not a png at all")))


def test_chunked_and_prefetch_keep_order_and_errors():
    assert [len(c) for c in fp.chunked(range(10), 4)] == [4, 4, 2]
    assert list(fp.prefetch(iter(range(100)), 3)) == list(range(100))

    def boom():
        yield 1
        raise ToolError("bad")
    with pytest.raises(ToolError):
        list(fp.prefetch(boom()))


def test_blur_filter_window_and_centering():
    vf = fp.blur_filter(rate_in=240, k=8, shutter=180, out_fps=30, src_fps=30)
    assert "tmix=frames=4" in vf and "fps=fps=30" in vf
    # 360° at 60 -> 30 fps covers two source frames
    assert "tmix=frames=16" in fp.blur_filter(480, 8, 360, 30, 60)
    offset = float(vf.split("setpts=PTS")[1].split("/TB")[0])
    assert offset == pytest.approx(-(1.5 / 240 - 0.5 / 30), abs=1e-6)


# --------------------------------------------------------------------------- video edit
def _edit(**kw) -> E.VideoEdit:
    return E.VideoEdit(source="in.mp4", duration=10.0, width=1920, height=1080, fps=30.0, **kw)


def test_graph_cuts_speed_and_filters():
    e = _edit(keep=[(1.0, 3.0), (5.0, 6.0)], speed=2.0, rotate=90, fade_in=0.5)
    e.color.saturation = 1.5
    graph, v, a = e.graph()
    assert v == "[vout]" and a == "[aout]"
    assert "concat=n=2:v=1:a=1" in graph and "setpts=PTS/2" in graph
    assert "transpose=1" in graph and "saturation=1.500" in graph and "atempo=2" in graph
    assert e.out_duration() == pytest.approx(1.5)
    assert e.frame_size() == (1080, 1920)


def test_whole_clip_needs_no_trim_and_mute_drops_audio():
    graph, _v, a = _edit(volume=0).graph()
    assert "trim" not in graph and a == ""


def test_out_size_and_validation():
    e = _edit(crop=(0, 0, 960, 540))
    e.upscale.factor = 4
    assert e.out_size() == (3840, 2160)
    e.upscale.factor = 16
    with pytest.raises(ToolError):
        e.validate()
    with pytest.raises(ToolError):
        _edit(keep=[(9.99, 10.0)]).validate()
    with pytest.raises(ToolError):
        _edit(format="webm", codec="h264").validate()


def test_atempo_chain_stays_in_range():
    for s in (0.25, 0.3, 0.5, 1.7, 3.0, 4.0):
        parts = [float(x.split("=")[1]) for x in E.atempo_chain(s)]
        assert all(0.5 <= p <= 2.0 for p in parts)
        prod = 1.0
        for p in parts:
            prod *= p
        assert prod == pytest.approx(s)


def test_edit_round_trips_through_dict():
    e = _edit(keep=[(1.0, 2.0)], crop=(2, 4, 100, 50))
    e.blur.enabled, e.upscale.factor, e.color.hue = True, 2, 30.0
    assert E.VideoEdit.from_dict(e.to_dict()) == e


# --------------------------------------------------------------------------- timeline cuts
def test_cuts_split_remove_and_keep():
    from flicker.toolsui.timeline import Cuts
    c = Cuts(10.0)
    assert c.split(3.0) and c.split(6.0)
    assert not c.split(6.01)                    # too close to another cut
    c.toggle(1)                                  # remove 3..6
    assert c.keep() == [(0.0, 3.0), (6.0, 10.0)]
    c.split(4.0)                                 # splitting a removed part keeps both removed
    assert c.keep() == [(0.0, 3.0), (6.0, 10.0)]
    c.remove_after(8.0)
    assert c.keep() == [(0.0, 3.0), (6.0, 8.0)]
    d = Cuts(10.0)
    d.from_keep(c.keep())
    assert d.keep() == c.keep()


# --------------------------------------------------------------------------- photo
def test_default_photo_edit_changes_nothing():
    from PIL import Image, ImageChops
    img = Image.radial_gradient("L").convert("RGB")
    assert ImageChops.difference(photo.render(img, photo.PhotoEdit()), img).getbbox() is None
    assert photo.tone_luts(photo.PhotoEdit()) == list(range(256)) * 3


def test_photo_adjustments_go_the_right_way():
    from PIL import Image, ImageStat
    img = Image.new("RGB", (64, 64), (120, 110, 100))

    def mean(e):
        return ImageStat.Stat(photo.render(img, e)).mean
    assert mean(photo.PhotoEdit(exposure=100))[0] > 200          # +1 stop ~ doubles
    r, g, b = mean(photo.PhotoEdit(temperature=60))
    assert r > 120 and b < 100                                    # warmer
    r, g, b = mean(photo.PhotoEdit(saturation=-100))
    assert abs(r - b) < 2                                         # grey
    for name, values in photo.FILTERS.items():                    # every filter runs
        photo.render(img, photo.PhotoEdit(**values))


def test_photo_geometry_and_output_size():
    from PIL import Image
    img = Image.new("RGB", (400, 300))
    e = photo.PhotoEdit(rotate=90, crop=(0.0, 0.0, 0.5, 0.5))
    assert photo.geometry(img, e).size == (150, 200)
    assert photo.output_size(400, 300, e) == (150, 200)
    e.upscale = 4
    assert photo.output_size(400, 300, e) == (600, 800)
    assert 0.7 < photo.straighten_scale(400, 300, 10) < 1
    assert photo.PhotoEdit.from_dict(e.to_dict()) == e


# --------------------------------------------------------------------------- real GPU runs
def _make_clip(path: Path) -> None:
    from flicker.tools import ffbin
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=0x202030:s=320x180:r=30:d=1",
                    "-f", "lavfi", "-i", "color=c=white:s=30x60:r=30:d=1",
                    "-f", "lavfi", "-i", "sine=f=440:d=1",
                    "-filter_complex", "[0][1]overlay=x='mod(t*480,290)':y=60:eval=frame[v]",
                    "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(path)], check=True)


def _box_centre(path: Path, n: int) -> float:
    from PIL import Image
    from flicker.tools import ffbin
    png = path.with_suffix(f".{n}.png")
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-i", str(path),
                    "-vf", f"select=eq(n\\,{n})", "-frames:v", "1", str(png)], check=True)
    im = Image.open(png).convert("L")
    row = [max(0, im.getpixel((x, 90)) - 40) for x in range(im.width)]
    return sum(x * v for x, v in enumerate(row)) / sum(row)


@needs_ai
def test_motion_blur_is_rendered_and_centred(tmp_path):
    from flicker.tools import tasks
    from flicker.tools.jobs import JobQueue, State
    from flicker.tools.probe import probe
    clip = tmp_path / "box.mp4"
    _make_clip(clip)
    jobs = tasks.motion_blur([str(clip)], shutter=360, quality=8)
    q = JobQueue(1)
    [q.add(j) for j in jobs]
    q.wait()
    assert jobs[0].state == State.DONE, jobs[0].details
    out = Path(jobs[0].output)
    info = probe(str(out))
    assert info.audio and abs(info.duration - 1.0) < 0.1
    # The blurred box is centred where the sharp one is (no time shift)...
    assert _box_centre(out, 12) == pytest.approx(_box_centre(clip, 12), abs=2.0)
    # ...and smeared: more columns are partly lit than the 30-px box.
    from PIL import Image
    im = Image.open(out.with_suffix(".12.png")).convert("L")
    partly = [x for x in range(im.width) if 60 < im.getpixel((x, 90)) < 200]
    assert len(partly) >= 8


@needs_ai
def test_upscale_image_and_video(tmp_path):
    from PIL import Image
    from flicker.tools import tasks
    from flicker.tools.jobs import JobQueue, State
    from flicker.tools.probe import probe
    img = tmp_path / "pic.png"
    Image.radial_gradient("L").convert("RGB").resize((64, 48)).save(img)
    clip = tmp_path / "clip.mp4"
    _make_clip(clip)
    from shutter import tasks as photo_tasks
    jobs = (photo_tasks.upscale([str(img)], 3) + tasks.upscale([str(clip)], 2, "fast")
            + photo_tasks.upscale([str(img)], 4, "cugan", denoise="strong")
            + tasks.upscale([str(clip)], 3, "cugan", denoise="light")
            + tasks.upscale([str(clip)], 2, "anime4k"))
    q = JobQueue(1)
    [q.add(j) for j in jobs]
    q.wait()
    assert all(j.state == State.DONE for j in jobs), [(j.title, j.details) for j in jobs]
    assert Image.open(jobs[0].output).size == (192, 144)
    v = probe(jobs[1].output)
    assert (v.video[0].width, v.video[0].height) == (640, 360) and v.audio
    assert Image.open(jobs[2].output).size == (256, 192)
    v = probe(jobs[3].output)
    assert (v.video[0].width, v.video[0].height) == (960, 540) and v.audio
    v = probe(jobs[4].output)
    assert (v.video[0].width, v.video[0].height) == (640, 360) and v.audio


@needs_ai
def test_anime4k_keeps_colours(tmp_path):
    """Anime4K must not shift colours (untagged video is read the way players read it)."""
    from PIL import Image
    from flicker.tools import ffbin, tasks
    from flicker.tools.jobs import JobQueue, State
    clip = tmp_path / "flat.mp4"
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=0xC85030:s=640x360:r=24:d=1", "-c:v", "libx264", "-crf", "12",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    jobs = tasks.upscale([str(clip)], 2, "anime4k", str(tmp_path))
    q = JobQueue(1)
    q.add(jobs[0])
    q.wait()
    assert jobs[0].state == State.DONE, jobs[0].details

    def centre(path) -> tuple:
        png = Path(str(path) + ".png")
        subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-i", str(path), "-frames:v", "1",
                        str(png)], check=True)
        im = Image.open(png).convert("RGB")
        return im.getpixel((im.width // 2, im.height // 2))
    a, b = centre(clip), centre(jobs[0].output)
    assert max(abs(x - y) for x, y in zip(a, b)) <= 4, (a, b)


@needs_ai
@pytest.mark.parametrize("model", ["cugan", "anime4k"])
def test_upscaled_hd_video_plays_with_the_same_colours(tmp_path, model):
    """Untagged HD video is shown as BT.709 by players; the upscaled file must be tagged and
    converted so a player shows the same colour (FFmpeg alone would assume BT.601)."""
    from PIL import Image
    from flicker.tools import ffbin, tasks
    from flicker.tools.jobs import JobQueue, State
    from flicker.tools.probe import probe
    src = tmp_path / "flat.mp4"
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=0x30B060:s=1280x720:r=24:d=0.3", "-c:v", "libx264", "-crf", "10",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    jobs = tasks.upscale([str(src)], 2, model, str(tmp_path))
    q = JobQueue(1)
    q.add(jobs[0])
    q.wait()
    assert jobs[0].state == State.DONE, jobs[0].details
    out = Path(jobs[0].output)
    v = probe(str(out)).video[0]
    assert v.color_space == "bt709" and v.color_range == "tv"

    def as_player(path: Path) -> tuple:
        info = probe(str(path)).video[0]
        m = ai.player_matrix(info.width, info.height, info.color_space)
        png = path.with_suffix(".png")
        subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-i", str(path), "-vf",
                        f"scale=in_color_matrix={m}:in_range=tv,format=rgb24", "-frames:v",
                        "1", str(png)], check=True)
        im = Image.open(png).convert("RGB")
        return im.getpixel((im.width // 2, im.height // 2))
    a, b = as_player(src), as_player(out)
    assert max(abs(x - y) for x, y in zip(a, b)) <= 4, (a, b)


@pytest.mark.parametrize("src_size,height_out", [((960, 540), 1080), ((1280, 720), 480)])
def test_resized_video_plays_with_the_same_colours(tmp_path, src_size, height_out):
    """A plain resize across the SD/HD line changes how players read untagged video (BT.601
    for SD, BT.709 for HD); the export must convert and tag it so the colour stays the same."""
    from PIL import Image
    from flicker.tools import ffbin
    from flicker.tools.jobs import JobQueue, State
    from flicker.tools.probe import probe
    src = tmp_path / "flat.mp4"
    w, h = src_size
    subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=0x30B060:s={w}x{h}:r=24:d=0.3", "-c:v", "libx264", "-crf", "10",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    e = E.VideoEdit.from_info(probe(str(src)))
    assert not e.color_space                        # untagged, like most SD rips
    e.height_out, e.hw = height_out, False
    job = E.render_job(e, str(tmp_path / "out.mp4"))
    q = JobQueue(1)
    q.add(job)
    q.wait()
    assert job.state == State.DONE, job.details
    out = Path(job.output)
    v = probe(str(out)).video[0]
    assert v.height == height_out
    assert v.color_space == "bt709" and v.color_range == "tv"

    def as_player(path: Path) -> tuple:
        info = probe(str(path)).video[0]
        m = ai.player_matrix(info.width, info.height, info.color_space)
        png = path.with_suffix(".png")
        subprocess.run([ffbin.ffmpeg(), "-v", "error", "-y", "-i", str(path), "-vf",
                        f"scale=in_color_matrix={m}:in_range=tv,format=rgb24", "-frames:v",
                        "1", str(png)], check=True)
        im = Image.open(png).convert("RGB")
        return im.getpixel((im.width // 2, im.height // 2))
    a, b = as_player(src), as_player(out)
    assert max(abs(x - y) for x, y in zip(a, b)) <= 4, (a, b)


def test_same_size_export_is_not_retagged():
    from flicker.tools.encoders import EncoderCaps
    e = _edit(speed=1.5)
    args = E.build_plan(e, EncoderCaps(), True).passes[0]
    assert "-colorspace" not in args and "out_color_matrix" not in " ".join(args)
