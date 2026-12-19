"""``flicker <command>`` command line interface for the conversion tools.

Examples::

    flicker convert video.mp4 --to mov
    flicker convert *.flac --to mp3 --quality best
    flicker compress video.mp4 --size 25MB
    flicker strip-metadata video.mp4
    flicker info video.mkv

Photo-only commands (resize, remove-location, slideshow, photo tags, image upscaling)
live in Shutter: ``shutter cli --help``.
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
import threading
import time
from dataclasses import asdict

from flicker import __version__
from flicker.tools import tasks
from flicker.tools.errors import ToolError
from flicker.tools.formats import TARGETS, IMAGE_GIF
from flicker.tools.jobs import Job, JobQueue, State
from flicker.tools.naming import human_size, parse_size
from flicker.tools.plan import QUALITIES, ConvertOptions
from flicker.util import format_time

from flicker.tools import COMMANDS  # noqa: F401  (re-exported)


def _expand(patterns: list[str]) -> list[str]:
    """Expand wildcards ourselves: cmd.exe and PowerShell pass them through literally."""
    files: list[str] = []
    for p in patterns:
        matches = sorted(glob.glob(p)) if any(c in p for c in "*?[") else [p]
        files.extend(matches or [p])
    return files


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="flicker", description="Flicker media tools. "
                                 "Everything runs locally; nothing is uploaded.")
    ap.add_argument("--version", action="version", version=f"Flicker {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p, jobs=True):
        p.add_argument("files", nargs="+", help="input files (wildcards allowed)")
        p.add_argument("--out", metavar="DIR", help="output folder (default: next to input)")
        if jobs:
            p.add_argument("--jobs", type=int, metavar="N", help="files to process at once")

    p = sub.add_parser("convert", help="convert files to another format")
    common(p)
    p.add_argument("--to", required=True, metavar="FORMAT", help="e.g. mp4, mkv, mp3, png")
    p.add_argument("--quality", choices=QUALITIES, default="balanced")
    p.add_argument("--crf", type=int, help="advanced: constant quality value (forces re-encode)")
    p.add_argument("--vbitrate", metavar="RATE", help="advanced: video bitrate, e.g. 4M")
    p.add_argument("--abitrate", metavar="RATE", help="audio bitrate, e.g. 192k")
    p.add_argument("--height", type=int, help="scale video down to this height")
    p.add_argument("--fps", type=float, help="change frame rate")
    p.add_argument("--sample-rate", type=int, help="audio sample rate, e.g. 48000")
    p.add_argument("--vcodec", help="video codec: h264, hevc, av1, vp9...")
    p.add_argument("--acodec", help="audio codec: aac, opus, mp3, flac...")
    p.add_argument("--image-quality", type=int, metavar="1-100")
    p.add_argument("--reencode", action="store_true", help="re-encode even if remux is possible")
    p.add_argument("--no-hw", action="store_true", help="don't use hardware encoders")
    p.add_argument("--replace", action="store_true",
                   help="replace the original (it goes to the Recycle Bin)")

    p = sub.add_parser("compress", help="compress video/audio to fit a target size")
    common(p)
    p.add_argument("--size", required=True, help="target size, e.g. 8MB, 25MB, 1.5GB")

    p = sub.add_parser("strip-metadata", help="remove tags, GPS and other metadata")
    common(p)

    p = sub.add_parser("frames", help="save video frames as images")
    common(p)
    p.add_argument("--every", type=float, default=1.0, metavar="SECONDS")
    p.add_argument("--format", choices=("png", "jpg"), default="png")

    from flicker.tools.tags import FIELDS
    p = sub.add_parser("tag", help="show or edit tags (lossless)",
                       description="Without options, prints the tags. Values apply to every "
                       "file; use \"\" to clear a field.")
    p.add_argument("files", nargs="+")
    for f in FIELDS:
        p.add_argument(f"--{f}", metavar="TEXT")
    p.add_argument("--cover", metavar="IMAGE", help="set the cover art from an image file")
    p.add_argument("--remove-cover", action="store_true")
    p.add_argument("--extract-cover", metavar="FILE", help="save the cover art to FILE")
    p.add_argument("--backup", action="store_true", help="keep a copy of the original first")
    p.add_argument("--undo", action="store_true", help="undo the last tag edit")

    p = sub.add_parser("trim", help="cut a part out of a video or audio file")
    common(p)
    p.add_argument("--start", default="0", help="e.g. 1:23 or 83.5 (default 0)")
    p.add_argument("--end", required=True, help="e.g. 2:10")
    p.add_argument("--precise", action="store_true", help="frame-accurate (re-encodes)")

    from flicker.tools.exif import OPS
    p = sub.add_parser("rotate", help="rotate or flip videos and images")
    common(p)
    p.add_argument("--op", required=True, choices=list(OPS))

    p = sub.add_parser("normalize", help="normalize loudness (EBU R128, -16 LUFS)")
    common(p)

    p = sub.add_parser("merge", help="join files in the given order")
    common(p, jobs=False)

    p = sub.add_parser("thumbs", help="make a thumbnail sheet (one JPG per video)")
    common(p)
    p.add_argument("--grid", default="4x4", help="columns x rows (default 4x4)")

    p = sub.add_parser("upscale", help="make videos bigger and sharper with AI (GPU)")
    common(p)
    p.add_argument("--scale", type=int, default=4, choices=[2, 3, 4, 6, 8, 12, 16],
                   help="how many times bigger (default 4)")
    from flicker.tools.ai import DENOISE, MODELS
    p.add_argument("--model", default="photo", choices=list(MODELS),
                   help="photo: camera video (best); cugan: anime (best, Real-CUGAN); "
                        "anime: anime, Real-ESRGAN look; fast: animated video; "
                        "anime4k: anime, fastest (up to 4x)")
    p.add_argument("--denoise", default="conservative", choices=list(DENOISE),
                   help="clean-up strength for the cugan model (default conservative)")

    p = sub.add_parser("motion-blur",
                       help="add rendered motion blur to videos (AI in-between frames)")
    common(p)
    p.add_argument("--shutter", type=float, default=180,
                   help="shutter angle in degrees, 45-360 (default 180, the film look)")
    p.add_argument("--quality", type=int, default=8, choices=[4, 8, 16, 32],
                   help="in-between frames per frame (default 8)")
    p.add_argument("--fps", type=float, default=0,
                   help="output frame rate (default: same as the source)")

    p = sub.add_parser("rename", help="rename files from their metadata")
    p.add_argument("files", nargs="+")
    p.add_argument("--pattern", required=True, help='e.g. "{artist} - {title}", '
                   '"{track:02} {title}", "{date} {name}"')
    p.add_argument("--yes", action="store_true", help="rename without asking")

    p = sub.add_parser("info", help="show media information")
    p.add_argument("file")
    p.add_argument("--json", action="store_true")

    sub.add_parser("formats", help="list output formats")
    p = sub.add_parser("encoders", help="show which hardware encoders work on this PC")
    p.add_argument("--retest", action="store_true")
    return ap


# --------------------------------------------------------------------------- progress
class _Printer:
    """Prints one line per finished job plus a live status line (TTY only)."""

    def __init__(self, jobs: list[Job]) -> None:
        self.jobs = jobs
        self.lock = threading.Lock()
        self.reported: set[int] = set()
        self.tty = sys.stdout.isatty()

    def on_change(self, job: Job) -> None:
        with self.lock:
            if job.state.finished and job.id not in self.reported:
                self.reported.add(job.id)
                self._clear()
                print(_result_line(job), flush=True)
            elif self.tty:
                self._status()

    def _clear(self) -> None:
        if self.tty:
            print("\r" + " " * 79 + "\r", end="")

    def _status(self) -> None:
        running = [j for j in self.jobs if j.state in (State.RUNNING, State.PAUSED)]
        done = sum(j.state.finished for j in self.jobs)
        if not running:
            return
        j = running[0]
        eta = f" ETA {format_time(j.eta)}" if j.eta else ""
        line = (f"[{done}/{len(self.jobs)}] {j.title[:40]} {j.progress * 100:3.0f}% "
                f"{j.speed}{eta}")
        print("\r" + line[:79].ljust(79), end="", flush=True)


def _result_line(job: Job) -> str:
    icon = {State.DONE: "OK  ", State.SKIPPED: "SKIP", State.CANCELLED: "STOP"}.get(
        job.state, "FAIL")
    line = f"{icon} {job.title}: {job.message}"
    if job.output:
        line += f"\n     -> {job.output}"
    for n in job.notes:
        line += f"\n     note: {n}"
    if job.state == State.FAILED and job.details:
        last = [ln for ln in job.details.splitlines() if ln.strip()][-3:]
        line += "\n     details: " + "\n              ".join(last)
    return line


def _run(jobs: list[Job], workers: int | None) -> int:
    printer = _Printer(jobs)
    queue = JobQueue(workers, on_change=printer.on_change)
    try:
        for j in jobs:
            if j.state.finished:        # rejected up front (e.g. wrong file type)
                printer.on_change(j)
                queue.jobs.append(j)
            else:
                queue.add(j)
        while not all(j.state.finished for j in jobs):
            time.sleep(0.1)            # keeps Ctrl+C responsive on Windows
    except KeyboardInterrupt:
        print("\nCancelling...")
        queue.cancel_all()
        queue.wait()
        return 130
    ok = all(j.state in (State.DONE, State.SKIPPED) for j in jobs)
    if len(jobs) > 1:
        n_ok = sum(j.state in (State.DONE, State.SKIPPED) for j in jobs)
        print(f"\n{n_ok} of {len(jobs)} file(s) finished.")
    return 0 if ok else 1


# --------------------------------------------------------------------------- commands
def _info(path: str, as_json: bool) -> int:
    from flicker.tools.probe import probe
    info = probe(path)
    if as_json:
        print(json.dumps(asdict(info), indent=2, ensure_ascii=False))
        return 0
    print(f"File:      {info.path}")
    print(f"Format:    {info.format_name}")
    print(f"Duration:  {format_time(info.duration)}")
    print(f"Size:      {human_size(info.size)}")
    if info.bit_rate:
        print(f"Bitrate:   {info.bit_rate // 1000} kbps")
    for s in info.streams:
        desc = f"#{s.index} {s.type:<9} {s.codec}"
        if s.is_cover:
            desc += " (cover art)"
        elif s.type == "video":
            desc += f"  {s.width}x{s.height}  {s.fps:.3g} fps  {s.pix_fmt}"
        elif s.type == "audio":
            desc += f"  {s.channels} ch  {s.sample_rate} Hz"
        if s.bit_rate:
            desc += f"  {s.bit_rate // 1000} kbps"
        if s.language:
            desc += f"  [{s.language}]"
        if s.title:
            desc += f"  \"{s.title}\""
        print("  " + desc)
    if info.chapters:
        print(f"Chapters:  {info.chapters}")
    for k, v in info.tags.items():
        print(f"  {k}: {v}")
    return 0


def _tag(files: list[str], args) -> int:
    from pathlib import Path
    from flicker.tools import tags
    from flicker.tools.formats import IMAGE, detect_kind
    av_changes = {f: getattr(args, f) for f in tags.FIELDS if getattr(args, f) is not None}
    editing = bool(av_changes or args.cover or args.remove_cover)
    status = 0
    for f in files:
        try:
            if detect_kind(f) == IMAGE:
                print(f"SKIP {f}: photo info is edited with Shutter (shutter cli tag)",
                      file=sys.stderr)
                status = 1
                continue
            if args.undo:
                tags.undo(f)
                print(f"OK   {f}: last edit undone")
            elif editing:
                cover = tags._KEEP
                if args.cover:
                    cover = Path(args.cover).read_bytes()
                elif args.remove_cover:
                    cover = None
                tags.write(f, av_changes, cover=cover, backup=args.backup)
                print(f"OK   {f}")
            else:
                t = tags.read(f)
                print(f"== {f}")
                for k in tags.FIELDS:
                    if t.fields.get(k):
                        print(f"  {tags.LABELS[k]}: {t.fields[k]}")
                if t.cover:
                    print(f"  Cover: {t.cover_mime}, {human_size(len(t.cover))}")
                for c in t.chapters:
                    print(f"  Chapter {format_time(c.start)}: {c.title}")
                if args.extract_cover and t.cover:
                    Path(args.extract_cover).write_bytes(t.cover)
                    print(f"  Cover saved to {args.extract_cover}")
        except (ToolError, OSError) as e:
            print(f"FAIL {f}: {e}", file=sys.stderr)
            status = 1
    return status


def _rename(files: list[str], pattern: str, yes: bool) -> int:
    from pathlib import Path
    from flicker.tools import rename
    items = rename.plan(files, pattern)
    for it in items:
        if it.changes:
            print(f"  {Path(it.src).name}  ->  {Path(it.dst).name}")
        elif it.reason:
            print(f"  {Path(it.src).name}  (skipped: {it.reason})")
    todo = [it for it in items if it.changes]
    if not todo:
        print("Nothing to rename.")
        return 0
    if not yes:
        if not sys.stdin.isatty():
            print("Preview only. Add --yes to rename.")
            return 0
        try:
            answer = input(f"Rename {len(todo)} file(s)? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            return 0
    errors = rename.apply(todo)
    for e in errors:
        print(f"FAIL {e}", file=sys.stderr)
    print(f"Renamed {len(todo) - len(errors)} file(s).")
    return 1 if errors else 0


def _formats() -> int:
    groups: dict[str, list[str]] = {}
    for t in [*TARGETS.values()]:
        groups.setdefault(t.kind, []).append(t.key)
    groups.setdefault("image", []).append(IMAGE_GIF.key)
    names = {"video": "Video", "gif": "Animated", "audio": "Audio (also extracts from video)",
             "image": "Images"}
    for kind, keys in groups.items():
        print(f"{names.get(kind, kind)}: {', '.join(dict.fromkeys(keys))}")
    return 0


def _encoders(retest: bool) -> int:
    from flicker.tools.encoders import detect
    caps = detect(force=retest)
    if not caps.hw:
        print("No working hardware encoders found; software encoders will be used.")
    for codec, enc in caps.hw.items():
        print(f"{codec}: {enc}")
    return 0


def safe_output() -> None:
    """Redirected output (a pipe, a file, or no console) uses Windows' legacy code page,
    which can't encode characters like "→" in job titles; replace them instead of
    crashing the whole command."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def run(argv: list[str]) -> int:
    safe_output()
    args = _parser().parse_args(argv)
    try:
        if args.command == "info":
            return _info(args.file, args.json)
        if args.command == "formats":
            return _formats()
        if args.command == "encoders":
            return _encoders(args.retest)

        files = _expand(args.files)
        if args.command == "tag":
            return _tag(files, args)
        if args.command == "rename":
            return _rename(files, args.pattern, args.yes)
        if args.command == "trim":
            from flicker.util import parse_time
            jobs = tasks.trim(files, parse_time(args.start), parse_time(args.end), args.precise,
                              args.out)
        elif args.command == "rotate":
            jobs = tasks.rotate(files, args.op, args.out)
        elif args.command == "normalize":
            jobs = tasks.normalize(files, args.out)
        elif args.command == "merge":
            jobs = tasks.merge(files, args.out)
        elif args.command == "thumbs":
            cols, _, rows = args.grid.lower().partition("x")
            jobs = tasks.contact_sheet(files, int(cols), int(rows or cols), args.out)
        elif args.command == "upscale":
            jobs = tasks.upscale(files, args.scale, args.model, args.out,
                                 denoise=args.denoise)
        elif args.command == "motion-blur":
            if not 45 <= args.shutter <= 360:
                raise ValueError("--shutter must be between 45 and 360 degrees.")
            jobs = tasks.motion_blur(files, args.shutter, args.quality, args.fps, args.out)
        elif args.command == "convert":
            opts = ConvertOptions(
                quality=args.quality, crf=args.crf, video_bitrate=args.vbitrate,
                audio_bitrate=args.abitrate, height=args.height, fps=args.fps,
                sample_rate=args.sample_rate, video_codec=args.vcodec,
                audio_codec=args.acodec, force_reencode=args.reencode, hw=not args.no_hw,
                image_quality=args.image_quality, out_dir=args.out, replace=args.replace)
            jobs = tasks.convert(files, args.to, opts)
        elif args.command == "compress":
            jobs = tasks.compress(files, parse_size(args.size), args.out)
        elif args.command == "strip-metadata":
            jobs = tasks.strip_metadata(files, args.out)
        elif args.command == "frames":
            jobs = tasks.extract_frames(files, args.every, args.format, args.out)
        else:  # pragma: no cover - argparse rejects unknown commands
            return 2
        return _run(jobs, getattr(args, "jobs", None))
    except (ToolError, ValueError, FileNotFoundError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
