"""``shutter cli <command>``: photo tools on the command line (moved here from Flicker).

    shutter cli resize *.jpg --max 1920
    shutter cli remove-location holiday/*.jpg --camera
    shutter cli tag photo.jpg --title "Beach" --author "Me"
    shutter cli upscale small.png --scale 4
    shutter cli slideshow *.jpg --seconds 3
"""
from __future__ import annotations

import argparse
import sys

from flicker.tools.cli import _expand, _run
from flicker.tools.errors import ToolError
from shutter import __version__, tasks


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="shutter cli", description="Shutter photo tools. "
                                 "Everything runs locally; nothing is uploaded.")
    ap.add_argument("--version", action="version", version=f"Shutter {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p, jobs=True):
        p.add_argument("files", nargs="+", help="input photos (wildcards allowed)")
        p.add_argument("--out", metavar="DIR", help="output folder (default: next to input)")
        if jobs:
            p.add_argument("--jobs", type=int, metavar="N", help="photos to process at once")

    p = sub.add_parser("resize", help="resize photos (never enlarges)")
    common(p)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--percent", type=float)
    g.add_argument("--max", metavar="WxH", help="fit inside, e.g. 1920x1080 or 1920")

    p = sub.add_parser("remove-location", help="remove GPS location from photos")
    common(p)
    p.add_argument("--camera", action="store_true", help="also remove camera/lens/serial info")

    p = sub.add_parser("upscale", help="make photos bigger and sharper with AI (GPU)")
    common(p)
    p.add_argument("--scale", type=int, default=4, choices=[2, 3, 4, 6, 8, 12, 16])
    from flicker.tools.ai import DENOISE, MODELS
    p.add_argument("--model", default="photo", choices=[k for k, m in MODELS.items() if m.images],
                   help="photo: photos (best); cugan: anime and drawings (best, Real-CUGAN); "
                        "anime: drawings, Real-ESRGAN look; fast: quickest")
    p.add_argument("--denoise", default="conservative", choices=list(DENOISE),
                   help="clean-up strength for the cugan model (default conservative)")
    p.add_argument("--format", default="", choices=["", "png", "jpg", "tiff", "webp"],
                   help="output format (default: same as the original)")

    p = sub.add_parser("slideshow", help="make an MP4 slideshow video from photos")
    common(p, jobs=False)
    p.add_argument("--seconds", type=float, default=3.0, help="seconds per photo")

    p = sub.add_parser("tag", help="show or edit photo info (EXIF), losslessly for JPG/PNG")
    p.add_argument("files", nargs="+")
    for name in ("title", "description", "author", "copyright"):
        p.add_argument(f"--{name}", metavar="TEXT")
    p.add_argument("--date-taken", metavar="YYYY:MM:DD HH:MM:SS")
    p.add_argument("--remove-location", action="store_true")
    return ap


def _tag(files: list[str], args) -> int:
    from flicker.tools import exif
    changes = {k: v for k, v in (("title", args.title), ("description", args.description),
                                 ("author", args.author), ("copyright", args.copyright),
                                 ("date_taken", args.date_taken)) if v is not None}
    status = 0
    for f in files:
        try:
            if changes or args.remove_location:
                lossless = exif.write(f, changes, remove_gps=args.remove_location)
                print(f"OK   {f}" + ("" if lossless else " (re-saved)"))
            else:
                info = exif.read(f)
                print(f"== {f}")
                for k, v in info["fields"].items():
                    if v:
                        print(f"  {exif.LABELS[k]}: {v}")
                print(f"  Location: {'yes' if info['has_gps'] else 'no'}")
        except (ToolError, OSError) as e:
            print(f"FAIL {f}: {e}", file=sys.stderr)
            status = 1
    return status


def main(argv: list[str]) -> int:
    from flicker.tools.cli import safe_output
    safe_output()
    args = _parser().parse_args(argv)
    try:
        files = _expand(args.files)
        if args.command == "tag":
            return _tag(files, args)
        if args.command == "resize":
            if args.percent:
                jobs = tasks.resize(files, percent=args.percent, out_dir=args.out)
            else:
                w, _, h = args.max.lower().partition("x")
                jobs = tasks.resize(files, max_w=int(w), max_h=int(h or w), out_dir=args.out)
        elif args.command == "remove-location":
            jobs = tasks.remove_location(files, args.camera, args.out)
        elif args.command == "upscale":
            jobs = tasks.upscale(files, args.scale, args.model, args.out, args.format,
                                 args.denoise)
        elif args.command == "slideshow":
            jobs = tasks.slideshow(files, args.seconds, args.out)
        else:  # pragma: no cover - argparse rejects unknown commands
            return 2
        return _run(jobs, getattr(args, "jobs", None))
    except (ToolError, ValueError, FileNotFoundError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def entry() -> None:
    """``shutter-cli`` console launcher (the ``shutter`` launcher has no console)."""
    sys.exit(main(sys.argv[1:]))
