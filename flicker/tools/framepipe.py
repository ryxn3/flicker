"""Stream video frames through the AI tools without filling the disk.

    decode (ffmpeg -> PNG frames on a pipe)
      -> [interpolate (RIFE) -> blend (ffmpeg tmix)]     rendered motion blur
      -> [upscale (Real-ESRGAN)]                         AI upscaling
      -> encode (ffmpeg, PNG frames on stdin + the source's audio)

Frames travel as PNG bytes. The AI tools work on folders, so the stages write a chunk
of frames (a few seconds' worth) to a temp folder, run the tool, pass the results on and
delete the folder. Every stage is a generator, so only a chunk or two exists at a time.
"""
from __future__ import annotations

import collections
import logging
import math
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator

from flicker.tools import ai, ffbin, proc
from flicker.tools.errors import ToolError, friendly_error
from flicker.tools.jobs import Cancelled, Job, State

log = logging.getLogger(__name__)

PNG_SIG = b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------------- job
class PipelineJob(Job):
    """A job running several processes at once; pause/cancel apply to all of them."""

    def __init__(self, title: str, source: str, fn: Callable[["PipelineJob"], None]) -> None:
        super().__init__(title=title, source=source)
        self._fn = fn
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def track(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.add(p)
        if self.cancelled:
            p.kill()
        elif not self._resume.is_set():
            proc.suspend(p)

    def untrack(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.discard(p)

    def _each(self, fn) -> None:
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            if p.poll() is None:
                try:
                    fn(p)
                except OSError:
                    pass

    def cancel(self) -> None:
        self._cancel.set()
        self._resume.set()
        self._each(lambda p: (proc.resume(p), p.kill()))

    def pause(self) -> None:
        if self.state == State.RUNNING:
            self._resume.clear()
            self._each(proc.suspend)
            self._set(state=State.PAUSED)

    def resume(self) -> None:
        if self.state == State.PAUSED:
            self._each(proc.resume)
            self._resume.set()
            self._set(state=State.RUNNING)

    def execute(self) -> None:
        self._fn(self)
        if self.state == State.RUNNING:
            self._set(state=State.DONE, progress=1.0, eta=0, message=self.message or "Done")


# --------------------------------------------------------------------------- helpers
def read_pngs(stream) -> Iterator[bytes]:
    """Split a stream of concatenated PNG files (ffmpeg's image2pipe) into files."""
    while True:
        sig = stream.read(8)
        if not sig:
            return
        if sig != PNG_SIG:
            raise ToolError("Couldn't read the decoded frames.", f"bad PNG signature {sig!r}")
        parts = [sig]
        while True:
            head = stream.read(8)
            if len(head) < 8:
                raise ToolError("The decoder stopped in the middle of a frame.")
            length = int.from_bytes(head[:4], "big")
            body = stream.read(length + 4)          # data + CRC
            parts += (head, body)
            if head[4:8] == b"IEND":
                break
        yield b"".join(parts)


def _drain(pipe, tail: collections.deque) -> threading.Thread:
    t = threading.Thread(target=lambda: tail.extend(
        line.decode("utf-8", "replace").rstrip() for line in pipe), daemon=True)
    t.start()
    return t


def _ffmpeg(*args: str) -> list[str]:
    return [ffbin.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args]


def prefetch(it: Iterable, size: int = 16) -> Iterator:
    """Run ``it`` on a thread, ``size`` items ahead, so stages overlap."""
    q: queue.Queue = queue.Queue(size)
    stop = threading.Event()
    end = object()

    class Failed:
        def __init__(self, e: BaseException) -> None:
            self.e = e

    def run() -> None:
        gen = iter(it)
        try:
            for x in gen:
                while not stop.is_set():
                    try:
                        q.put(x, timeout=0.2)
                        break
                    except queue.Full:
                        continue
                if stop.is_set():
                    break
        except BaseException as e:          # noqa: BLE001 - handed to the consumer
            q.put(Failed(e))
            return
        finally:
            close = getattr(gen, "close", None)
            if close:
                close()
        q.put(end)

    threading.Thread(target=run, daemon=True, name="prefetch").start()
    try:
        while True:
            x = q.get()
            if x is end:
                return
            if isinstance(x, Failed):
                raise x.e
            yield x
    finally:
        stop.set()


def chunked(frames: Iterable[bytes], size: int) -> Iterator[list[bytes]]:
    chunk: list[bytes] = []
    for f in frames:
        chunk.append(f)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def _write_frames(frames: list[bytes], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for i, data in enumerate(frames, 1):
        (folder / f"{i:08d}.png").write_bytes(data)


def _read_frames(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.png"))


def chunk_size(out_w: int, out_h: int) -> int:
    """Frames per AI chunk: about 1 GB of output PNGs, 16-240 frames. (Up to three chunks
    exist at once: one being encoded, one ready, one on the GPU.)"""
    return max(16, min(240, int(1.0e9 / max(1, out_w * out_h * 1.5))))


def _gpu_ahead(job: PipelineJob, work: Callable[[], Iterator[tuple[list, Path | None]]]
               ) -> Iterator[bytes]:
    """Run the GPU stage ``work`` one chunk ahead of the consumer, on its own thread.

    ``work()`` yields (items, folder): items are file paths (or bytes) to pass on, and the
    folder is deleted once they have been read. While the encoder takes one chunk's
    frames, the GPU is already working on the next, so it never waits for the CPU side.
    """
    ready: queue.Queue = queue.Queue(maxsize=1)
    stop = threading.Event()
    end = object()

    def offer(item) -> bool:
        """Hand an item to the consumer; False if it stopped listening."""
        while not stop.is_set():
            try:
                ready.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def run() -> None:
        gen = work()
        try:
            for item in gen:
                if not offer(item):
                    if item[1] is not None:
                        shutil.rmtree(item[1], ignore_errors=True)
                    break
        except BaseException as e:          # noqa: BLE001 - handed to the consumer
            offer(("error", e))
            return
        finally:
            gen.close()
        offer(end)

    worker = threading.Thread(target=run, daemon=True, name="gpu-ahead")
    worker.start()
    try:
        while True:
            item = ready.get()
            if item is end:
                return
            if item[0] == "error":
                raise item[1]
            items, folder = item
            try:
                for x in items:
                    yield x if isinstance(x, bytes) else x.read_bytes()
            finally:
                if folder is not None:
                    shutil.rmtree(folder, ignore_errors=True)
    finally:
        stop.set()
        # Let the worker finish its current step (a cancel kills its GPU process, so this
        # is quick), then delete any chunk it handed over that nobody read.
        worker.join(timeout=120)
        try:
            while True:
                item = ready.get_nowait()
                if item is not end and item[0] != "error" and item[1] is not None:
                    shutil.rmtree(item[1], ignore_errors=True)
        except queue.Empty:
            pass


# --------------------------------------------------------------------------- stages
def decode(job: PipelineJob, args: list[str]) -> Iterator[bytes]:
    """Frames from ``ffmpeg <args> -f image2pipe -c:v png -``; args select/filter the video."""
    cmd = _ffmpeg(*args, "-an", "-sn", "-f", "image2pipe", "-c:v", "png",
                  "-compression_level", "1", "-")
    log.debug("decode: %s", subprocess.list2cmdline(cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, creationflags=ffbin.NO_WINDOW,
                         bufsize=1 << 20)
    job.track(p)
    tail: collections.deque = collections.deque(maxlen=60)
    t = _drain(p.stderr, tail)
    try:
        yield from read_pngs(p.stdout)
        code = p.wait()
        t.join(timeout=2)
        if job.cancelled:
            raise Cancelled
        if code != 0:
            details = "\n".join(tail)
            raise ToolError(friendly_error(details), details)
    finally:
        if p.poll() is None:
            p.kill()
        job.untrack(p)


def upscale(job: PipelineJob, frames: Iterable[bytes], factor: int, model: str,
            size: int, gpu: int | None = None,
            denoise: str = "conservative") -> Iterator[bytes]:
    """AI-upscale every frame (see :func:`ai.plan_passes`); output is ``ai_scale`` x."""
    from PIL import Image
    passes = ai.plan_passes(factor, model, denoise)
    root = Path(tempfile.mkdtemp(prefix="flicker-up-"))

    def work():
        for idx, chunk in enumerate(chunked(frames, size)):
            job.check()
            folder = root / f"c{idx}"
            src = folder / "in"
            _write_frames(chunk, src)
            for n, p in enumerate(passes):
                dst = folder / f"p{n}"
                ai.upscale_dir(src, dst, p, gpu, job)
                if p.resize_after:
                    for f in _read_frames(dst):
                        with Image.open(f) as im:
                            im.load()
                            w = ai.even(im.width * p.resize_after)
                            h = ai.even(im.height * p.resize_after)
                            im.resize((w, h), Image.Resampling.LANCZOS).save(
                                f, compress_level=1)
                shutil.rmtree(src, ignore_errors=True)
                src = dst
            yield _read_frames(src), folder

    try:
        yield from _gpu_ahead(job, work)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def interpolate(job: PipelineJob, frames: Iterable[bytes], k: int, size: int,
                gpu: int | None = None) -> Iterator[bytes]:
    """``k`` evenly spaced frames per input frame (the input plus k-1 made by RIFE).

    Chunks overlap by one frame, so the frames between chunk boundaries are made too.
    The last input frame is repeated k times so the result lasts exactly as long.
    """
    root = Path(tempfile.mkdtemp(prefix="flicker-rife-"))

    def work():
        last: bytes | None = None
        for idx, chunk in enumerate(chunked(frames, size)):
            job.check()
            seq = ([last] if last is not None else []) + chunk
            if len(seq) >= 2:
                folder = root / f"c{idx}"
                src, dst = folder / "in", folder / "out"
                _write_frames(seq, src)
                ai.interpolate_dir(src, dst, len(seq) * k, gpu, job)
                shutil.rmtree(src, ignore_errors=True)
                # up to (not including) the last frame: the next chunk starts with it
                yield _read_frames(dst)[:(len(seq) - 1) * k], folder
            last = seq[-1]
        if last is not None:
            yield [last] * k, None

    try:
        yield from _gpu_ahead(job, work)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def blur_filter(rate_in: float, k: int, shutter: float, out_fps: float,
                src_fps: float, soft: bool = False) -> str:
    """ffmpeg filters turning ``k``x interpolated frames into motion-blurred frames.

    Each output frame is the average of the interpolated frames inside its exposure:
    ``shutter`` degrees of one output frame (180 = half the frame time, like film;
    360 = the whole frame time). The window is centred on the output frame's time.
    """
    exposure_src_frames = (shutter / 360.0) * (src_fps / out_fps)
    n = max(1, min(1024, round(exposure_src_frames * k)))
    if soft and n > 2:
        # Gaussian-ish weights: the middle of the exposure counts most (smoother trails).
        c = (n - 1) / 2
        sigma = max(0.5, n / 4)
        weights = [math.exp(-((i - c) ** 2) / (2 * sigma * sigma)) for i in range(n)]
        w = " ".join(f"{x * 1000 / max(weights):.0f}" for x in weights)
    else:
        w = " ".join(["1"] * n)
    # tmix's output at frame i averages frames i-n+1..i, so it's centred (n-1)/2 frames
    # earlier. The fps filter then takes, for output time t, the last frame before
    # t + half an output interval; move frames back by that too so the exposure is
    # centred exactly on t (checked in tests/test_ai_pipeline.py).
    shift = (n - 1) / 2 / rate_in - 0.5 / out_fps
    return (f"tmix=frames={n}:weights='{w}':scale=0,"
            f"setpts=PTS{-shift:+.6f}/TB,fps=fps={out_fps:.6g}:start_time=0")


def ffmpeg_filter(job: PipelineJob, frames: Iterable[bytes], rate: float,
                  vf: str) -> Iterator[bytes]:
    """Run frames through an ffmpeg filter chain (PNG in, PNG out)."""
    cmd = _ffmpeg("-f", "image2pipe", "-framerate", f"{rate:.6g}", "-c:v", "png", "-i", "-",
                  "-vf", vf, "-f", "image2pipe", "-c:v", "png", "-compression_level", "1",
                  "-")
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, creationflags=ffbin.NO_WINDOW,
                         bufsize=1 << 20)
    job.track(p)
    tail: collections.deque = collections.deque(maxlen=60)
    t = _drain(p.stderr, tail)
    error: list[BaseException] = []

    def feed() -> None:
        try:
            for f in frames:
                p.stdin.write(f)
        except (BrokenPipeError, OSError):
            pass
        except BaseException as e:      # noqa: BLE001 - re-raised below
            error.append(e)
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    writer = threading.Thread(target=feed, daemon=True, name="filter-feed")
    writer.start()
    try:
        yield from read_pngs(p.stdout)
        writer.join()
        code = p.wait()
        t.join(timeout=2)
        if error:
            raise error[0]
        if job.cancelled:
            raise Cancelled
        if code != 0:
            details = "\n".join(tail)
            raise ToolError(friendly_error(details), details)
    finally:
        if p.poll() is None:
            p.kill()
        job.untrack(p)


def encode(job: PipelineJob, frames: Iterable[bytes], rate: float, out: Path,
           output_args: list[str], extra_inputs: list[str] | None = None,
           filter_complex: str = "", maps: list[str] | None = None,
           total_frames: int = 0, pre_input: list[str] | None = None) -> None:
    """Encode PNG frames (input 0, at ``rate`` fps) plus optional other inputs.

    ``pre_input`` goes before the inputs (e.g. a Vulkan device for Anime4K)."""
    cmd = _ffmpeg(*(pre_input or []), "-f", "image2pipe", "-framerate", f"{rate:.6g}", "-c:v", "png", "-i", "-",
                  *(extra_inputs or []))
    if filter_complex:
        cmd += ["-filter_complex", filter_complex]
    for m in maps or ["0:v"]:
        cmd += ["-map", m]
    cmd += [*output_args, str(out)]
    log.debug("encode: %s", subprocess.list2cmdline(cmd))
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, creationflags=ffbin.NO_WINDOW,
                         bufsize=1 << 20)
    job.track(p)
    tail: collections.deque = collections.deque(maxlen=60)
    t = _drain(p.stderr, tail)
    started = time.monotonic()
    last = 0.0
    done = 0
    try:
        for f in frames:
            try:
                p.stdin.write(f)
            except (BrokenPipeError, OSError):
                break                       # the encoder died; its error is reported below
            done += 1
            now = time.monotonic()
            if total_frames and now - last > 0.5:
                last = now
                frac = min(0.999, done / total_frames)
                fps = done / max(1e-6, now - started)
                job.progress = frac
                job.speed = f"{fps:.1f} fps"
                job.eta = (total_frames - done) / fps if fps > 0 else None
                job._notify(job)
        try:
            p.stdin.close()
        except OSError:
            pass
        code = p.wait()
        t.join(timeout=2)
        if job.cancelled:
            raise Cancelled
        if code != 0:
            details = "\n".join(tail)
            raise ToolError(friendly_error(details), details)
    finally:
        if p.poll() is None:
            p.kill()
        job.untrack(p)
