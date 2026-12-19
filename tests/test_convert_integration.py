"""End-to-end conversions with the real FFmpeg (skipped if it isn't installed)."""
from pathlib import Path

from flicker.tools import tasks
from flicker.tools.jobs import JobQueue, State
from flicker.tools.plan import ConvertOptions
from flicker.tools.probe import probe


def run_all(jobs):
    q = JobQueue(workers=2)
    for j in jobs:
        q.add(j)
    q.wait()
    for j in jobs:
        assert j.state in (State.DONE, State.SKIPPED), (j.message, j.details[-800:])
    return jobs


def test_remux_mp4_to_mkv_and_mov(media_dir):
    src = str(media_dir / "clip.mp4")
    mkv, = run_all(tasks.convert([src], "mkv"))
    mov, = run_all(tasks.convert([src], "mov"))
    for job in (mkv, mov):
        assert job.remuxed and job.message.startswith("Remuxed")
        info = probe(job.output)
        assert info.video[0].codec == "h264" and info.tags.get("title") == "Test Clip"
    assert Path(mkv.output).name == "clip (converted).mkv"
    assert not list(media_dir.glob(".*flicker-part*"))       # temp files cleaned up


def test_reencode_to_webm_and_extract_audio(media_dir):
    src = str(media_dir / "clip.mp4")
    webm, mp3 = run_all(tasks.convert([src], "webm", ConvertOptions(quality="smallest"))
                        + tasks.convert([src], "mp3"))
    assert not webm.remuxed and probe(webm.output).video[0].codec == "vp9"
    info = probe(mp3.output)
    assert not info.video and info.audio[0].codec == "mp3"
    assert abs(info.duration - 6) < 0.5


def test_audio_conversion_keeps_tags(media_dir):
    job, = run_all(tasks.convert([str(media_dir / "tone.flac")], "m4a"))
    assert probe(job.output).tags.get("artist") == "Tester"


def test_compress_to_target_size(media_dir):
    target = 300_000
    job, = run_all(tasks.compress([str(media_dir / "clip.mp4")], target))
    size = Path(job.output).stat().st_size
    assert size <= target * 1.05, size        # two-pass lands within a few percent


def test_gif_and_frames(media_dir):
    gif, frames = run_all(tasks.convert([str(media_dir / "clip.mp4")], "gif")
                          + tasks.extract_frames([str(media_dir / "clip.mp4")], 2.0, "jpg"))
    assert Path(gif.output).stat().st_size > 0
    assert len(list(Path(frames.output).glob("frame_*.jpg"))) == 3


def test_strip_metadata_media(media_dir):
    job, = run_all(tasks.strip_metadata([str(media_dir / "clip.mp4")]))
    assert "title" not in probe(job.output).tags


def test_broken_file_fails_cleanly(tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"this is not a video" * 100)
    q = JobQueue(workers=1)
    job = q.add(tasks.convert([str(bad)], "mkv")[0])
    q.wait()
    assert job.state == State.FAILED
    assert "damaged" in job.message or "couldn't be read" in job.message


def test_hardware_failure_falls_back_to_software(media_dir):
    """A GPU encode that fails (here: a GPU index that doesn't exist) is retried in software."""
    from flicker.tools.jobs import FFmpegJob
    from flicker.tools.plan import OUT, Plan
    src = str(media_dir / "clip.mp4")

    def build(allow_hw: bool) -> Plan:
        enc = ["-c:v", "h264_nvenc", "-gpu", "99"] if allow_hw else ["-c:v", "libx264"]
        return Plan([["-i", src, "-t", "1", *enc, "-an", "-f", "mp4", OUT]], ".mp4",
                    hw_encoder="h264_nvenc" if allow_hw else None, duration=1)
    job, = run_all([FFmpegJob("fallback", src, build)])
    assert any("software" in n for n in job.notes)
    assert probe(job.output).video[0].codec == "h264"


def test_missing_file_reason():
    job, = tasks.convert(["nope/does-not-exist.mp4"], "png")
    assert job.state == State.FAILED and "doesn't exist" in job.message


def test_cancel(media_dir):
    q = JobQueue(workers=1)
    job = q.add(tasks.convert([str(media_dir / "clip.mp4")], "webm",
                              ConvertOptions(quality="best"))[0])
    job.cancel()
    q.wait()
    assert job.state == State.CANCELLED
    assert not list(media_dir.glob(".*flicker-part*"))
