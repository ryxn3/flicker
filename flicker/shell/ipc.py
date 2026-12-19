"""Single-instance plumbing for the helper (stdlib only, so clients start fast).

The classic Explorer menu launches one helper process *per selected file*. The first
process becomes the server (it owns a named mutex and listens on a named pipe); the
others hand their request to it and exit within milliseconds, without importing Qt.
Messages are JSON (never pickle), and the pipe is per user.
"""
from __future__ import annotations

import getpass
import json
import sys
import threading
import time
from multiprocessing.connection import Client, Listener
from typing import Callable

def pipe_name(channel: str) -> str:
    """Per-user pipe for a channel ("tools" = right-click helper, "player" = the player)."""
    user = getpass.getuser()
    if sys.platform == "win32":
        return rf"\\.\pipe\flicker-{channel}-{user}"
    return str(_runtime_dir() / f"flicker-{channel}.sock")


def _runtime_dir():
    """Linux/macOS: a folder only this user can use ($XDG_RUNTIME_DIR when there is one)."""
    import os
    import tempfile
    from pathlib import Path
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base and os.path.isdir(base):
        return Path(base)
    d = Path(tempfile.gettempdir()) / f"flicker-{getpass.getuser()}"
    d.mkdir(mode=0o700, exist_ok=True)
    return d


PIPE = pipe_name("tools")
PLAYER_PIPE = pipe_name("player")
_STOP = b"__stop__"


class ServerLock:
    """A named mutex (Windows) or a locked file (Linux/macOS); whoever owns it is the
    server. The OS releases it when the owner exits, even after a crash."""

    def __init__(self, channel: str = "tools") -> None:
        self._h = None
        self._fd = None
        self._channel = channel
        if sys.platform == "win32":
            import ctypes
            self._k32 = ctypes.windll.kernel32
            self._h = self._k32.CreateMutexW(None, False,
                                             f"Local\\Flicker{channel.title()}Server")

    def try_acquire(self) -> bool:
        if sys.platform != "win32":
            return self._flock()
        WAIT_OBJECT_0, WAIT_ABANDONED = 0, 0x80
        return self._k32.WaitForSingleObject(self._h, 0) in (WAIT_OBJECT_0, WAIT_ABANDONED)

    def _flock(self) -> bool:
        import fcntl
        import os
        if self._fd is not None:
            return True
        fd = os.open(_runtime_dir() / f"flicker-{self._channel}.lock", os.O_RDWR | os.O_CREAT,
                     0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        # We're the server now: a socket file left by a crashed one is stale.
        try:
            os.unlink(pipe_name(self._channel))
        except OSError:
            pass
        return True

    def release(self) -> None:
        if self._h:
            self._k32.ReleaseMutex(self._h)
            self._k32.CloseHandle(self._h)
            self._h = None
        if self._fd is not None:
            import os
            os.close(self._fd)
            self._fd = None


def send(request: dict, timeout: float = 5.0, pipe: str | None = None) -> bool:
    """Try to hand ``request`` to a running server. False if there is none."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            with Client(pipe or PIPE) as c:
                c.send_bytes(json.dumps(request).encode("utf-8"))
            return True
        except (FileNotFoundError, ConnectionRefusedError, OSError):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


class Server:
    """Accepts requests on a background thread and calls ``handler(dict)`` there."""

    def __init__(self, pipe: str | None = None) -> None:
        self._pipe = pipe or PIPE
        self._listener = Listener(self._pipe)
        self._thread: threading.Thread | None = None

    def start(self, handler: Callable[[dict], None]) -> None:
        def loop() -> None:
            while True:
                try:
                    with self._listener.accept() as conn:
                        data = conn.recv_bytes(1 << 24)
                except (OSError, EOFError):
                    return
                if data == _STOP:
                    return
                try:
                    handler(json.loads(data.decode("utf-8")))
                except ValueError:
                    pass  # malformed message: ignore
        self._thread = threading.Thread(target=loop, daemon=True, name="ipc")
        self._thread.start()

    def stop(self) -> None:
        # accept() can't be interrupted on Windows, so wake it with a stop message.
        try:
            with Client(self._pipe) as c:
                c.send_bytes(_STOP)
        except OSError:
            pass
        if self._thread:
            self._thread.join(timeout=2)
        self._listener.close()
