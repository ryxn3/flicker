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
    return f"/tmp/flicker-{channel}-{user}.sock"


PIPE = pipe_name("tools")
PLAYER_PIPE = pipe_name("player")
_STOP = b"__stop__"


class ServerLock:
    """A named mutex; whoever owns it is the server."""

    def __init__(self, channel: str = "tools") -> None:
        self._h = None
        if sys.platform == "win32":
            import ctypes
            self._k32 = ctypes.windll.kernel32
            self._h = self._k32.CreateMutexW(None, False,
                                             f"Local\\Flicker{channel.title()}Server")

    def try_acquire(self) -> bool:
        if self._h is None:
            return True  # non-Windows: fall back to "connect first, else serve"
        WAIT_OBJECT_0, WAIT_ABANDONED = 0, 0x80
        return self._k32.WaitForSingleObject(self._h, 0) in (WAIT_OBJECT_0, WAIT_ABANDONED)

    def release(self) -> None:
        if self._h:
            self._k32.ReleaseMutex(self._h)
            self._k32.CloseHandle(self._h)
            self._h = None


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
