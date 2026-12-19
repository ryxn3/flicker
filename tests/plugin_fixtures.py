"""Helpers for plugin tests: write a plugin folder and talk to a real host process."""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path


def make_plugin(root: Path, pid: str, code: str, permissions: list[str] | None = None,
                **manifest) -> Path:
    folder = root / pid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.json").write_text(json.dumps({
        "id": pid, "name": manifest.pop("name", pid.title()), "version": "1.0",
        "author": "Tests", "permissions": permissions or [], **manifest}), "utf-8")
    (folder / "main.py").write_text(code, "utf-8")
    return folder


class HostProcess:
    """A real ``flicker.plugins.host`` subprocess with a message inbox."""

    def __init__(self, env: dict | None = None) -> None:
        self.p = subprocess.Popen([sys.executable, "-m", "flicker.plugins.host"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env, text=True,
                                  encoding="utf-8", bufsize=1)
        self.inbox: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.p.stdout:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                pass

    def send(self, msg: dict) -> None:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def init(self, plugins: list[tuple[str, Path, list[str]]], data_root: Path,
             settings: dict | None = None) -> None:
        self.send({"t": "init", "plugins": [
            {"id": pid, "folder": str(folder), "entry": "main.py", "permissions": perms,
             "data_dir": str(_mk(data_root / pid)), "settings": (settings or {}).get(pid, {})}
            for pid, folder, perms in plugins]})

    def wait_for(self, pred, timeout: float = 10.0) -> dict:
        end = time.monotonic() + timeout
        seen = []
        while time.monotonic() < end:
            try:
                msg = self.inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            seen.append(msg)
            if pred(msg):
                return msg
        raise AssertionError(f"timed out; saw {seen}")

    def close(self) -> None:
        try:
            self.send({"t": "quit"})
            self.p.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            self.p.kill()


def _mk(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p
