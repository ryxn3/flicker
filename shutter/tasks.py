"""Photo-only actions that produce queue jobs (moved here from Flicker).

Shared by Shutter's viewer, its right-click menu and its command line. They run on
Flicker's job engine (``flicker.tools.jobs``), so progress, cancel and notifications
work the same in both apps.
"""
from __future__ import annotations

from pathlib import Path

from flicker.tools import images
from flicker.tools.errors import ToolError
from flicker.tools.formats import IMAGE, detect_kind
from flicker.tools.jobs import Job
from flicker.tools.naming import output_path
from flicker.tools.tasks import _failed, _image_jobs, _missing


def resize(files: list[str], percent: float | None = None, max_w: int | None = None,
           max_h: int | None = None, out_dir: str | None = None) -> list[Job]:
    if not (percent or max_w or max_h):
        raise ToolError("Give a percentage or a maximum width/height.")
    return _image_jobs(files, "resize",
                       lambda f: images.resize_image(f, percent, max_w, max_h, out_dir))


def remove_location(files: list[str], camera: bool = False,
                    out_dir: str | None = None) -> list[Job]:
    """Strip GPS (and with ``camera``, camera/lens/serial info) from photos, losslessly
    for JPEG/PNG. Other metadata (date, title, ...) is kept."""
    from flicker.tools import exif

    def run(f: str):
        ext = Path(f).suffix.lower()
        ext = {".jpeg": ".jpg", ".jfif": ".jpg"}.get(ext, ext)
        dest = output_path(f, ext, out_dir, "clean")
        lossless = exif.clean(f, str(dest), camera=camera)
        what = "Location and camera info removed" if camera else "Location removed"
        return dest, [what + ("" if lossless else " (re-saved at high quality)") + "."]
    return _image_jobs(files, "privacy clean" if camera else "remove location", run)


def upscale(files: list[str], factor: int, model: str = "photo", out_dir: str | None = None,
            image_format: str = "", denoise: str = "conservative") -> list[Job]:
    """AI-upscale photos ``factor``x (2-16) on the GPU (Real-ESRGAN or, for anime and
    drawings, Real-CUGAN)."""
    from flicker.tools.framepipe import PipelineJob
    from shutter import photo
    jobs: list[Job] = []
    for f in files:
        title = f"{Path(f).name} → upscale {factor}x"
        if bad := _missing(f, title):
            jobs.append(bad)
            continue
        if detect_kind(f) != IMAGE:
            jobs.append(_failed(title, f, "Shutter upscales photos; use Flicker for videos."))
            continue

        def run(job, f=f) -> None:
            original, img = photo.load(f)
            job._set(progress=0.05)
            out_img = photo.upscale_image(img, factor, model, job, denoise)
            job._set(progress=0.9)
            fmt = image_format or photo.format_for(f)
            if fmt == "webp" and max(out_img.size) > 16383:
                fmt = "png"
            final = output_path(f, photo.SAVE_FORMATS[fmt][1], out_dir, f"{factor}x")
            photo.save(out_img, f, str(final), quality=95, original=original)
            job.output = str(final)
            job.message = f"Upscaled {factor}x with AI ({out_img.width} x {out_img.height})"
        jobs.append(PipelineJob(title, f, run))
    return jobs
