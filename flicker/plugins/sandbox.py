"""Permission checks for plugin code, using Python audit hooks (PEP 578).

Every plugin call runs with a context naming the plugin. Before Python opens a file,
makes a network connection or starts a program, the hook checks that plugin's declared
permissions and raises PermissionError if it lacks them.

Honest limits: in-process Python can't be fully sandboxed (determined code can get
around audit hooks). This guards against accidents and makes intent visible: install
plugins you trust. Crashes and hangs are handled separately, by running plugins in their
own process with a watchdog.
"""
from __future__ import annotations

import contextvars
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Context:
    plugin_id: str
    permissions: frozenset = field(default_factory=frozenset)
    folder: str = ""          # plugin's own folder (read)
    data: str = ""            # plugin's data folder (read/write)
    # Files/folders the user picked in one of the plugin's file dialogs (api.ui.choose_*):
    # [(normalized path, writable, whole folder)]. Mutable on purpose: grants are added
    # while the plugin runs and last until the host stops.
    grants: list = field(default_factory=list, compare=False, hash=False)


def grant(ctx: Context, path, write: bool, tree: bool) -> None:
    """Let the plugin use a path the user chose for it (a file, or a folder and its
    contents), even without the "files" permission."""
    p = _norm(path)
    if p:
        ctx.grants.append((p, write, tree))


UNKNOWN = Context("<unknown thread>")   # threads a plugin started itself (not via api)
current: contextvars.ContextVar[Context | None] = contextvars.ContextVar("flicker_plugin",
                                                                         default=None)
_trusted: list[str] = []      # Python install + Flicker itself: readable by everyone
_installed = False
_host_threads: set[int] = set()

_NETWORK = ("socket.", "urllib.Request", "http.client.connect", "ftplib.connect",
            "smtplib.connect", "poplib.connect", "imaplib.open", "nntplib.connect",
            "telnetlib.Telnet.open")
_PROGRAMS = ("subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn",
             "os.startfile", "os.fork", "os.kill", "ctypes.", "_winapi.CreateProcess",
             "winreg.", "sys.addaudithook", "cpython.run_", "os.add_dll_directory")
_WRITE_PATH_EVENTS = {"os.remove": 0, "os.rmdir": 0, "os.mkdir": 0, "os.rename": (0, 1),
                      "os.replace": (0, 1), "os.chmod": 0, "os.truncate": 0, "os.utime": 0,
                      "os.link": (0, 1), "os.symlink": (0, 1), "shutil.rmtree": 0,
                      "shutil.move": (0, 1), "shutil.copyfile": 1, "shutil.copytree": 1,
                      "shutil.chown": 0}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def _norm(p) -> str | None:
    try:
        if isinstance(p, bytes):
            p = os.fsdecode(p)
        if not isinstance(p, (str, os.PathLike)):
            return None
        return os.path.normcase(os.path.realpath(os.fspath(p)))
    except (TypeError, ValueError, OSError):
        return None


def _under(path: str, root: str) -> bool:
    return bool(root) and (path == root or path.startswith(root.rstrip(os.sep) + os.sep))


def mark_host_thread() -> None:
    """Threads of the host itself (IPC, watchdog) are trusted."""
    _host_threads.add(threading.get_ident())


def install(extra_trusted: list[Path] | None = None) -> None:
    global _installed
    if _installed:
        return
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(sys.executable)}
    roots |= {str(p) for p in extra_trusted or []}
    _trusted.extend(sorted({_norm(r) for r in roots if r and _norm(r)}))
    sys.addaudithook(_hook)
    _installed = True


def _deny(ctx: Context, perm: str, what: str) -> None:
    raise PermissionError(f"Plugin '{ctx.plugin_id}' tried to {what} but doesn't have the "
                          f"\"{perm}\" permission (add it to plugin.json).")


def _check_path(ctx: Context, path, write: bool, event: str) -> None:
    if "files" in ctx.permissions:
        return
    p = _norm(path)
    if p is None:
        return                       # file descriptors etc.
    if ctx.data and _under(p, _norm(ctx.data) or ""):
        return                       # its own data folder: always fine
    for root, writable, tree in ctx.grants:
        if (p == root or (tree and _under(p, root))) and (writable or not write):
            return                   # the user picked this for the plugin
    if not write and (any(_under(p, r) for r in _trusted)
                      or (ctx.folder and _under(p, _norm(ctx.folder) or ""))):
        return                       # reading Python's stdlib/its own code
    _deny(ctx, "files", f"{'write' if write else 'read'} {path}")


def _hook(event: str, args: tuple) -> None:
    ctx = current.get()
    if ctx is None:
        ident = threading.get_ident()
        if ident in _host_threads or threading.current_thread() is threading.main_thread():
            return
        ctx = UNKNOWN
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if isinstance(mode, str):          # builtin open(): mode like "r", "wb", "a+"
            write = any(c in mode for c in "wax+")
        else:                              # os.open(): flags only
            write = isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
        _check_path(ctx, path, write, event)
    elif event in _WRITE_PATH_EVENTS:
        idx = _WRITE_PATH_EVENTS[event]
        for i in (idx if isinstance(idx, tuple) else (idx,)):
            if i < len(args):
                _check_path(ctx, args[i], True, event)
    elif event.startswith(_NETWORK):
        if "network" not in ctx.permissions:
            _deny(ctx, "network", "use the network")
    elif event.startswith(_PROGRAMS):
        if "programs" not in ctx.permissions:
            _deny(ctx, "programs", f"run programs or native code ({event})")
