"""High-level actions ("convert these files to X") that produce queue jobs.

Shared by the CLI, the player's Tools menu and the right-click helper. Nothing here
blocks: probing and encoder detection happen inside the job, on a worker thread.
"""
from __future__ import annotations

import dataclasses
import os
import threading
from pathlib import Path

from flicker.tools import encoders, images
from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE, detect_kind, get_target
from flicker.tools.jobs import CallableJob, FFmpegJob, Job, State
from flicker.tools.naming import output_path
from flicker.tools import plan as P
from flicker.tools.plan import (ConvertOptions, Plan, build_compress, build_convert,
                                build_frames, build_slideshow, build_strip_metadata)
from flicker.tools.probe import probe

_caps = None
_caps_lock = threading.Lock()


def caps() -> encoders.EncoderCaps:
    """Hardware encoder detection, run once per process (first video encode pays ~1 s)."""
    global _caps
    with _caps_lock:
        if _caps is None:
            _caps = encoders.detect()
        return _caps


def _with_duration(plan: Plan, duration: float) -> Plan:
    plan.duration = duration
    return plan


def _failed(title: str, src: str, message: str) -> Job:
    j = Job(title=title, source=src)
    j.state, j.message = State.FAILED, message
    return j


def _missing(f: str, title: str) -> Job | None:
    if not Path(f).is_file():
        return _failed(title, f, "The file doesn't exist (it may have been moved or deleted).")
    return None


def convert(files: list[str], to: str, opts: ConvertOptions | None = None) -> list[Job]:
    opts = opts or ConvertOptions()
    jobs = []
    for f in files:
        kind = detect_kind(f)
        target = get_target(to, kind)
        title = f"{Path(f).name} → {target.label}"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if target.kind == IMAGE:
            if kind != IMAGE:
                jobs.append(_failed(title, f, "Only images can be converted to "
                                    f"{target.label}."))
                continue
            jobs.append(CallableJob(title, f, _image_job(target, opts)))
            continue
        if kind == IMAGE:
            jobs.append(_failed(title, f, f"Images can't be converted to {target.label}."))
            continue

        def build(allow_hw: bool, f=f, target=target) -> Plan:
            info = probe(f)
            o = dataclasses.replace(opts, hw=opts.hw and allow_hw)
            return _with_duration(build_convert(info, target, o, caps()), info.duration)
        jobs.append(FFmpegJob(title, f, build, opts.out_dir, opts.replace))
    return jobs


def _image_job(target, opts: ConvertOptions):
    def run(job: CallableJob) -> None:
        job.check()
        out, notes = images.convert_image(job.source, target, opts.quality,
                                          opts.image_quality, opts.out_dir)
        if opts.replace:
            from send2trash import send2trash
            send2trash(job.source)
            dest = output_path(job.source, target.ext, opts.out_dir, suffix="")
            os.replace(out, dest)
            out = dest
        job.output, job.notes, job.message = str(out), notes, "Converted"
    return run


def compress(files: list[str], target_bytes: int, out_dir: str | None = None) -> list[Job]:
    jobs = []
    for f in files:
        title = f"{Path(f).name} → compress"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) == IMAGE:
            jobs.append(_failed(title, f, "Use 'Resize images' to make images smaller."))
            continue

        def build(_hw: bool, f=f) -> Plan:
            info = probe(f)
            return _with_duration(build_compress(info, target_bytes), info.duration)
        jobs.append(FFmpegJob(title, f, build, out_dir))
    return jobs


def strip_metadata(files: list[str], out_dir: str | None = None) -> list[Job]:
    jobs = []
    for f in files:
        title = f"{Path(f).name} → remove metadata"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) == IMAGE:
            def run(job: CallableJob, f=f) -> None:
                out, notes = images.strip_image_metadata(f, out_dir)
                job.output, job.notes, job.message = str(out), notes, "Metadata removed"
            jobs.append(CallableJob(title, f, run))
            continue

        def build(_hw: bool, f=f) -> Plan:
            info = probe(f)
            return _with_duration(build_strip_metadata(info), info.duration)
        jobs.append(FFmpegJob(title, f, build, out_dir))
    return jobs


def extract_frames(files: list[str], every_seconds: float = 1.0, fmt: str = "png",
                   out_dir: str | None = None) -> list[Job]:
    jobs = []
    for f in files:
        def build(_hw: bool, f=f) -> Plan:
            info = probe(f)
            return _with_duration(build_frames(info, every_seconds, fmt), info.duration)
        jobs.append(FFmpegJob(f"{Path(f).name} → frames", f, build, out_dir))
    return jobs


def slideshow(image_files: list[str], seconds_each: float = 3.0,
              out_dir: str | None = None) -> list[Job]:
    if not image_files:
        raise ToolError("No images were given.")

    def build(allow_hw: bool) -> Plan:
        plan = build_slideshow(image_files, seconds_each, caps=caps() if allow_hw else None)
        return _with_duration(plan, seconds_each * len(image_files))
    first = image_files[0]
    return [FFmpegJob(f"Slideshow of {len(image_files)} images", first, build, out_dir)]


# --------------------------------------------------------------------------- phase 4 tools
def _hw_caps(allow_hw: bool) -> encoders.EncoderCaps:
    return caps() if allow_hw else encoders.EncoderCaps()


def _media_jobs(files: list[str], label: str, make_plan, out_dir: str | None = None,
                kinds: tuple[str, ...] = ("video", "audio")) -> list[Job]:
    """One FFmpeg job per file; ``make_plan(info, caps)`` builds the plan."""
    jobs: list[Job] = []
    for f in files:
        title = f"{Path(f).name} → {label}"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) not in kinds:
            jobs.append(_failed(title, f, f"'{label}' doesn't work on this kind of file."))
            continue

        def build(allow_hw: bool, f=f) -> Plan:
            return make_plan(probe(f), _hw_caps(allow_hw))
        jobs.append(FFmpegJob(title, f, build, out_dir))
    return jobs


def _image_jobs(files: list[str], label: str, fn) -> list[Job]:
    """One in-process job per image; ``fn(path) -> (output, notes)``."""
    jobs: list[Job] = []
    for f in files:
        title = f"{Path(f).name} → {label}"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) != IMAGE:
            jobs.append(_failed(title, f, f"'{label}' only works on images."))
            continue

        def run(job: CallableJob, f=f) -> None:
            job.check()
            out, notes = fn(f)
            job.output, job.notes = str(out), notes
            job.message = notes.pop(0).rstrip(".") if notes else "Done"
        jobs.append(CallableJob(title, f, run))
    return jobs


def trim(files: list[str], start: float, end: float, precise: bool = False,
         out_dir: str | None = None) -> list[Job]:
    return _media_jobs(files, "trim",
                       lambda info, c: P.build_trim(info, start, end, precise, c), out_dir)


def rotate(files: list[str], op: str, out_dir: str | None = None) -> list[Job]:
    from flicker.tools.exif import OP_LABELS
    label = OP_LABELS.get(op, op).lower()
    video = [f for f in files if detect_kind(f) != IMAGE]
    pics = [f for f in files if detect_kind(f) == IMAGE]
    return (_media_jobs(video, label, lambda info, c: P.build_rotate(info, op, c), out_dir,
                        kinds=("video",))
            + _image_jobs(pics, label, lambda f: images.rotate_image(f, op, out_dir)))


def normalize(files: list[str], out_dir: str | None = None) -> list[Job]:
    return _media_jobs(files, "normalize volume", P.build_normalize, out_dir)


def contact_sheet(files: list[str], cols: int = 4, rows: int = 4,
                  out_dir: str | None = None) -> list[Job]:
    return _media_jobs(files, "thumbnail sheet",
                       lambda info, c: P.build_contact_sheet(info, cols, rows), out_dir,
                       kinds=("video",))


def merge(files: list[str], out_dir: str | None = None) -> list[Job]:
    """All files (in the given order) into one."""
    if len(files) < 2:
        raise ToolError("Pick at least two files to merge.")
    for f in files:
        if not Path(f).is_file():
            raise ToolError(f"{Path(f).name} doesn't exist.")
        if detect_kind(f) == IMAGE:
            raise ToolError("Images can't be merged; use 'Make slideshow' instead.")

    def build(allow_hw: bool) -> Plan:
        return P.build_merge([probe(f) for f in files], _hw_caps(allow_hw))
    return [FFmpegJob(f"Merge {len(files)} files", files[0], build, out_dir)]


# --------------------------------------------------------------------------- AI tools
def upscale(files: list[str], factor: int, model: str = "photo", out_dir: str | None = None,
            image_format: str = "", denoise: str = "conservative") -> list[Job]:
    """AI-upscale videos ``factor``x (2-16), keeping their audio. Images are Shutter's job
    (:func:`shutter.tasks.upscale`).

    Real-ESRGAN / Real-CUGAN stream frames through the AI tools; Anime4K runs inside one
    FFmpeg command (GPU decode -> Vulkan shaders -> GPU encode)."""
    from flicker.tools import ai
    from flicker.tools.framepipe import PipelineJob
    if model not in ai.MODELS:
        raise ToolError(f"Unknown model '{model}'. Choose one of: {', '.join(ai.MODELS)}.")
    jobs: list[Job] = []

    def make_edit(f: str):
        from flicker.tools.edit import VideoEdit
        e = VideoEdit.from_info(probe(f))
        e.upscale.factor, e.upscale.model, e.upscale.denoise = factor, model, denoise
        e.quality, e.codec = "best", "hevc"
        e.format = "mkv" if Path(f).suffix.lower() in (".mkv", ".webm") else "mp4"
        e.validate()
        return e

    for f in files:
        title = f"{Path(f).name} → upscale {factor}x"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) == "video" and ai.MODELS[model].engine == "anime4k":
            def build(allow_hw: bool, f=f) -> Plan:
                from flicker.tools.edit import build_plan
                e = make_edit(f)
                plan = build_plan(e, _hw_caps(allow_hw), allow_hw)
                plan.suffix = f"{factor}x"
                return plan
            jobs.append(FFmpegJob(title, f, build, out_dir))
        elif detect_kind(f) == "video":
            def run_video(job, f=f) -> None:
                from flicker.tools.edit import render_ai
                e = make_edit(f)
                final = output_path(f, e.ext(), out_dir, f"{factor}x")
                render_ai(job, e, str(final))
            jobs.append(PipelineJob(title, f, run_video))
        elif detect_kind(f) == IMAGE:
            jobs.append(_failed(title, f, "Photos are upscaled in Shutter."))
        else:
            jobs.append(_failed(title, f, "Upscaling works on videos."))
    return jobs


def motion_blur(files: list[str], shutter: float = 180.0, quality: int = 8,
                out_fps: float = 0.0, out_dir: str | None = None) -> list[Job]:
    """Rendered motion blur: AI in-between frames blended over the shutter time."""
    from flicker.tools.framepipe import PipelineJob
    jobs: list[Job] = []
    for f in files:
        title = f"{Path(f).name} → motion blur"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) != "video":
            jobs.append(_failed(title, f, "Motion blur only works on videos."))
            continue

        def run(job, f=f) -> None:
            from flicker.tools.edit import VideoEdit, render_ai
            e = VideoEdit.from_info(probe(f))
            e.blur.enabled, e.blur.shutter, e.blur.quality = True, shutter, quality
            e.blur.out_fps = out_fps
            e.quality = "best"
            e.format = "mkv" if Path(f).suffix.lower() in (".mkv", ".webm") else "mp4"
            e.validate()
            render_ai(job, e, str(output_path(f, e.ext(), out_dir, "motion blur")))
        jobs.append(PipelineJob(title, f, run))
    return jobs
