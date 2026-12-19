"""Job queue: runs conversions in parallel worker threads with progress, pause and cancel.

UI-agnostic: progress is reported through an ``on_change(job)`` callback that is called
from worker threads. The GUI marshals it onto the Qt thread; the CLI prints it.
"""
from __future__ import annotations

import collections
import itertools
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from flicker.tools import ffbin, proc
from flicker.tools.errors import ToolError, friendly_error, is_hw_failure
from flicker.tools.naming import output_path
from flicker.tools.plan import OUT, PASSLOG, Plan

log = logging.getLogger(__name__)
_ids = itertools.count(1)


class State(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in (State.DONE, State.SKIPPED, State.FAILED, State.CANCELLED)


class Cancelled(Exception):
    pass


@dataclass(eq=False)
class Job:
    """One unit of work. Subclasses implement :meth:`execute`."""
    title: str
    source: str = ""
    id: int = field(default_factory=lambda: next(_ids))
    state: State = State.QUEUED
    progress: float = 0.0           # 0..1
    speed: str = ""                 # e.g. "3.2x"
    eta: float | None = None        # seconds remaining
    message: str = ""               # friendly result / failure reason
    details: str = ""               # raw tool output for the "Details" view
    output: str = ""
    remuxed: bool = False
    notes: list[str] = field(default_factory=list)

    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _resume: threading.Event = field(default_factory=threading.Event, repr=False)
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _notify: Callable[["Job"], None] = field(default=lambda j: None, repr=False)

    def __post_init__(self) -> None:
        self._resume.set()

    # Controls (thread-safe, called from UI/CLI).
    def cancel(self) -> None:
        self._cancel.set()
        self._resume.set()
        p = self._proc
        if p and p.poll() is None:
            try:
                proc.resume(p)  # a suspended process can't handle termination cleanly
            finally:
                p.kill()

    def pause(self) -> None:
        if self.state == State.RUNNING:
            self._resume.clear()
            if self._proc and self._proc.poll() is None:
                proc.suspend(self._proc)
            self._set(state=State.PAUSED)

    def resume(self) -> None:
        if self.state == State.PAUSED:
            if self._proc and self._proc.poll() is None:
                proc.resume(self._proc)
            self._resume.set()
            self._set(state=State.RUNNING)

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        """Block while paused; raise if cancelled. Call between work steps."""
        self._resume.wait()
        if self._cancel.is_set():
            raise Cancelled

    def _set(self, **kw) -> None:
        for k, v in kw.items():
            setattr(self, k, v)
        self._notify(self)

    def execute(self) -> None:
        raise NotImplementedError


class FFmpegJob(Job):
    """Runs an FFmpeg :class:`Plan` built lazily in the worker (probing can take a while).

    ``build(allow_hw)`` returns the plan; if a hardware encoder fails, the job retries
    once with ``allow_hw=False``.
    """

    def __init__(self, title: str, source: str, build: Callable[[bool], Plan],
                 out_dir: str | None = None, replace: bool = False,
                 out_path: str | None = None) -> None:
        super().__init__(title=title, source=source)
        self._build = build
        self._out_dir = out_dir
        self._replace = replace
        self._out_path = out_path       # exact output file (e.g. chosen in a Save dialog)

    def execute(self) -> None:
        plan = self._build(True)
        if plan.skip_reason:
            self._set(state=State.SKIPPED, message=plan.skip_reason, progress=1.0)
            return
        try:
            self._run_plan(plan)
        except ToolError as e:
            if plan.hw_encoder and is_hw_failure(e.details) and not self.cancelled:
                log.warning("%s failed, retrying in software", plan.hw_encoder)
                plan = self._build(False)
                plan.notes.append(f"Hardware encoder ({plan.hw_encoder or 'GPU'}) failed; "
                                  "used the software encoder instead.")
                self._run_plan(plan)
            else:
                raise

    def _run_plan(self, plan: Plan) -> None:
        final = (Path(self._out_path) if self._out_path
                 else output_path(self.source, plan.ext, self._out_dir, plan.suffix))
        if plan.output_is_dir:
            temp = final
            temp.mkdir(parents=True)
        else:
            # Hidden temp file in the same folder so the final rename is atomic and a
            # crash never leaves a half-written file under the real name.
            temp = final.with_name(f".{final.stem}.flicker-part{final.suffix}")
        work = Path(tempfile.mkdtemp(prefix="flicker-"))
        subst = {OUT: str(temp), PASSLOG: str(work / "pass")}
        for placeholder, content in plan.files.items():
            p = work / placeholder.strip("{}")
            p.write_text(content, "utf-8")
            subst[placeholder] = str(p)
        try:
            n = len(plan.passes)
            stderr = ""
            for i, args in enumerate(plan.passes):
                if callable(args):           # pass built from the previous pass's output
                    args = args(stderr)
                args = [_substitute(a, subst) for a in args]
                stderr = self._run_ffmpeg(args, plan.duration, base=i / n, weight=1 / n)
        except BaseException:
            if plan.output_is_dir:
                shutil.rmtree(temp, ignore_errors=True)
            else:
                temp.unlink(missing_ok=True)
            raise
        finally:
            shutil.rmtree(work, ignore_errors=True)

        if not plan.output_is_dir:
            if self._replace:
                final = self._replace_original(temp, plan.ext)
            else:
                os.replace(temp, final)
        self.output = str(final)
        self.remuxed = plan.remuxed
        self.notes = plan.notes
        how = "Remuxed (no re-encoding, no quality loss)" if plan.remuxed else "Re-encoded"
        if plan.suffix in ("compressed", "frames", "slideshow", "clean", "normalized",
                           "thumbnails", "merged", "trimmed", "rotated"):
            how = plan.notes.pop(0).rstrip(".") if plan.notes else "Done"  # note -> message
        if plan.hw_encoder:
            how += f" on the GPU ({plan.hw_encoder})"
        self._set(state=State.DONE, progress=1.0, eta=0, message=how)

    def _replace_original(self, temp: Path, ext: str) -> Path:
        from send2trash import send2trash
        src = Path(self.source)
        send2trash(str(src))
        dest = output_path(src, ext, self._out_dir, suffix="")
        os.replace(temp, dest)
        return dest

    def _run_ffmpeg(self, args: list[str], duration: float, base: float,
                    weight: float) -> str:
        """Run one pass; returns the tail of its stderr."""
        self.check()
        cmd = [ffbin.ffmpeg(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1",
               "-nostats", *args]
        log.debug("run: %s", subprocess.list2cmdline(cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL, creationflags=ffbin.NO_WINDOW)
        self._proc = p
        if self.cancelled:  # cancel() raced with Popen
            p.kill()
        tail: collections.deque[str] = collections.deque(maxlen=300)
        # Drain stderr on its own thread so a full pipe can never deadlock ffmpeg.
        t = threading.Thread(target=lambda: tail.extend(
            line.decode("utf-8", "replace").rstrip() for line in p.stderr), daemon=True)
        t.start()

        started = time.monotonic()
        last_emit = 0.0
        for raw in p.stdout:
            key, _, value = raw.decode("ascii", "replace").strip().partition("=")
            if key == "out_time_us" and duration > 0 and value.isdigit():
                frac = min(1.0, int(value) / 1e6 / duration)
                total = base + frac * weight
                if frac > 0.01:
                    # Estimated length of one pass, times what's left of this pass plus
                    # the passes still to come (two-pass encodes).
                    per_pass = (time.monotonic() - started) / frac
                    passes_left = round((1 - base - weight) / weight)
                    self.eta = per_pass * (1 - frac + passes_left)
                self.progress = total
            elif key == "speed":
                self.speed = value.strip()
            elif key == "progress" and time.monotonic() - last_emit > 0.25:
                last_emit = time.monotonic()
                self._notify(self)
        code = p.wait()
        t.join(timeout=2)
        self._proc = None
        if self.cancelled:
            raise Cancelled
        details = "\n".join(tail)
        if code != 0:
            raise ToolError(friendly_error(details), details)
        return details


class CallableJob(Job):
    """Runs a Python function ``fn(job)``; used for image tools (Pillow, in-process)."""

    def __init__(self, title: str, source: str, fn: Callable[["CallableJob"], None]) -> None:
        super().__init__(title=title, source=source)
        self._fn = fn

    def execute(self) -> None:
        self._fn(self)
        if self.state == State.RUNNING:
            self._set(state=State.DONE, progress=1.0, message=self.message or "Done")


def _substitute(arg: str, subst: dict[str, str]) -> str:
    for k, v in subst.items():
        if k in arg:
            arg = arg.replace(k, v)
    return arg


def default_workers() -> int:
    """FFmpeg is itself multi-threaded, so a few parallel jobs saturate most machines;
    consumer NVIDIA cards also cap concurrent NVENC sessions (5-8)."""
    return max(1, min(4, (os.cpu_count() or 4) // 4))


class JobQueue:
    def __init__(self, workers: int | None = None,
                 on_change: Callable[[Job], None] | None = None) -> None:
        self.workers = workers or default_workers()
        self.jobs: list[Job] = []
        self._on_change = on_change or (lambda j: None)
        self._pending: collections.deque[Job] = collections.deque()
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._running = 0

    def add(self, job: Job) -> Job:
        job._notify = self._on_change
        with self._lock:
            self.jobs.append(job)
            self._pending.append(job)
            self._spawn_locked()
        self._on_change(job)
        return job

    def _spawn_locked(self) -> None:
        while self._pending and self._running < self.workers:
            job = self._pending.popleft()
            if job.cancelled:
                job.state = State.CANCELLED
                continue
            self._running += 1
            threading.Thread(target=self._work, args=(job,), daemon=True,
                             name=f"job-{job.id}").start()

    def _work(self, job: Job) -> None:
        try:
            job._set(state=State.RUNNING)
            job.execute()
        except Cancelled:
            job._set(state=State.CANCELLED, message="Cancelled")
        except ToolError as e:
            log.warning("job %s failed: %s", job.title, e)
            job._set(state=State.FAILED, message=str(e), details=e.details)
        except Exception as e:  # never let one bad file kill the queue
            log.exception("job %s crashed", job.title)
            job._set(state=State.FAILED, message="Something went wrong. See Details.",
                     details=f"{type(e).__name__}: {e}")
        finally:
            with self._lock:
                self._running -= 1
                self._spawn_locked()
                self._idle.notify_all()

    def cancel_all(self) -> None:
        for j in list(self.jobs):
            if not j.state.finished:
                j.cancel()

    def wait(self) -> None:
        with self._idle:
            self._idle.wait_for(lambda: self._running == 0 and not self._pending)
