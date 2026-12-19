"""Program viewer preview: the timeline rendered in short chunks, played as one file.

The timeline is cut into chunks of :data:`CHUNK_SECONDS`. Each chunk is rendered with
the export renderer (:func:`reel.render.preview_args`) at a small size into a cache
folder, named after a hash of its exact FFmpeg command, so after an edit only chunks
whose content changed are rendered again (undo brings old ones straight back). mpv plays
the chunks back to back through an EDL file; chunks that aren't ready yet play as black
until they are.

UI-free: the window passes a callback that is called (from worker threads) whenever a
chunk is finished.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from flicker.tools import ffbin
from reel import render
from reel.model import Project, fps_rational

log = logging.getLogger(__name__)
CHUNK_SECONDS = 4.0


@dataclass
class Chunk:
    index: int
    a: int                       # frames [a, b)
    b: int
    key: str
    path: str
    ready: bool = False


def chunk_frames(project: Project) -> int:
    return max(1, round(CHUNK_SECONDS * project.fps))


def _media_stamp(project: Project) -> str:
    out = []
    for m in project.media:
        try:
            out.append(f"{m.path}|{os.stat(m.path).st_mtime_ns}")
        except OSError:
            out.append(f"{m.path}|missing")
    return "\n".join(out)


class PreviewEngine:
    def __init__(self, folder: str | Path, on_ready: Callable[[Chunk], None] | None = None,
                 workers: int = 2) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.on_ready = on_ready or (lambda c: None)
        self.workers = workers
        self.chunks: list[Chunk] = []
        self.size = (640, 360)
        self.rate = "30"
        self.n = 120
        self._queue: list[tuple[Chunk, list[str], render.Graph]] = []
        self._running: dict[str, subprocess.Popen | None] = {}
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._stop = False
        self._threads = [threading.Thread(target=self._work, daemon=True,
                                          name=f"reel-preview-{i}") for i in range(workers)]
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------------ public
    def update(self, project: Project, playhead: int = 0, height: int = 360) -> list[Chunk]:
        """Work out the chunks for ``project`` and queue the ones not rendered yet
        (nearest the playhead first). Returns the chunk list."""
        project = project.copy()
        self.size = render.preview_size(project, height)
        self.rate = fps_rational(project.fps)
        self.n = n = chunk_frames(project)
        dur = project.duration()
        stamp = _media_stamp(project)
        chunks, todo = [], []
        for i, a in enumerate(range(0, dur, n)):
            b = min(dur, a + n)
            args, _g = render.preview_args(project, a, b, "@OUT@", "@WORK@", height)
            text = json.dumps([args, sorted(_g.files.values()), stamp, self.size])
            key = hashlib.sha1(text.encode("utf-8")).hexdigest()[:24]
            path = self.folder / f"{key}.mkv"
            c = Chunk(i, a, b, key, str(path), ready=path.is_file())
            chunks.append(c)
            if not c.ready:
                work = self.folder / "work" / key
                real_args, g = render.preview_args(project, a, b, str(path) + ".part.mkv",
                                                   str(work), height)
                todo.append((c, real_args, g))
        here = playhead // n if n else 0
        todo.sort(key=lambda t: (t[0].index < here, abs(t[0].index - here)))
        with self._lock:
            self.chunks = chunks
            wanted = {c.key for c, _a, _g in todo}
            for key, p in list(self._running.items()):
                if key not in wanted and p is not None and p.poll() is None:
                    p.kill()                         # no longer needed
            self._queue = [t for t in todo if t[0].key not in self._running]
            self._wake.notify_all()
        return chunks

    def pending(self) -> int:
        with self._lock:
            return len(self._queue) + len(self._running)

    def ready_count(self) -> int:
        return sum(1 for c in self.chunks if c.ready)

    def blank_path(self) -> Path:
        w, h = self.size
        return self.folder / f"blank-{w}x{h}-{self.rate.replace('/', '_')}-{self.n}.mkv"

    def ensure_blank(self) -> Path:
        """A black, silent chunk standing in for chunks still rendering."""
        p = self.blank_path()
        if p.is_file():
            return p
        w, h = self.size
        secs = self.n / eval_rate(self.rate)
        tmp = p.with_name(p.name + ".part.mkv")
        cmd = [ffbin.ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", "-y",
               "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={self.rate}:d={secs:.4f}",
               "-f", "lavfi", "-i", f"anullsrc=r={render.RATE}:cl=stereo",
               "-t", f"{secs:.4f}", "-c:v", "libx264", "-preset", "ultrafast", "-g", "12",
               "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(tmp)]
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                       creationflags=ffbin.NO_WINDOW)
        if tmp.is_file():
            os.replace(tmp, p)
        return p

    def write_edl(self, path: str | Path | None = None) -> str | None:
        """An mpv EDL playing every chunk in order (None when the timeline is empty)."""
        if not self.chunks:
            return None
        blank = str(self.ensure_blank())
        fps = eval_rate(self.rate)
        lines = ["# mpv EDL v0"]
        for c in self.chunks:
            f = c.path if c.ready and Path(c.path).is_file() else blank
            length = (c.b - c.a) / fps
            lines.append(f"%{len(f.encode('utf-8'))}%{f},0,{length:.6f}")
        path = Path(path) if path else self.folder / "timeline.edl"
        path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))   # mpv wants LF only
        return str(path)

    def shutdown(self) -> None:
        with self._lock:
            self._stop = True
            self._queue = []
            for p in self._running.values():
                if p is not None and p.poll() is None:
                    p.kill()
            self._wake.notify_all()

    def clear_cache(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    # ------------------------------------------------------------------ worker
    def _work(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._stop:
                    self._wake.wait()
                if self._stop:
                    return
                chunk, args, graph = self._queue.pop(0)
                self._running[chunk.key] = None
            ok = False
            try:
                ok = self._render(chunk, args, graph)
            except Exception:
                log.exception("preview chunk failed")
            finally:
                with self._lock:
                    self._running.pop(chunk.key, None)
            if ok:
                chunk.ready = True
                for c in self.chunks:
                    if c.key == chunk.key:
                        c.ready = True
                self.on_ready(chunk)

    def _render(self, chunk: Chunk, args: list[str], graph: render.Graph) -> bool:
        work = self.folder / "work" / chunk.key
        work.mkdir(parents=True, exist_ok=True)
        graph.write_files()
        part = Path(chunk.path + ".part.mkv")
        p = subprocess.Popen([ffbin.ffmpeg(), *args], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             creationflags=ffbin.NO_WINDOW)
        with self._lock:
            if self._stop:
                p.kill()
            self._running[chunk.key] = p
        _out, err = p.communicate()
        shutil.rmtree(work, ignore_errors=True)
        if p.returncode != 0 or not part.is_file():
            if p.returncode not in (0, 1) or err:
                log.warning("preview chunk %s failed: %s", chunk.index,
                            err.decode("utf-8", "replace")[-800:])
            part.unlink(missing_ok=True)
            return False
        os.replace(part, chunk.path)
        return True


def eval_rate(rate: str) -> float:
    num, _, den = rate.partition("/")
    return float(num) / float(den or 1)
