"""The plugin host process: ``python -m flicker.plugins.host``.

Protocol: one JSON object per line on stdin (player -> host) and stdout (host -> player).
Each plugin gets its own worker thread that runs its callbacks one at a time; a watchdog
reports any callback running longer than TIMEOUT so the player can disable that plugin and
restart the host (a stuck Python thread can't be killed, so the whole process goes).

Player -> host:  init, event, callback, action, settings, state, resp, quit
Host -> player:  loaded, cmd, req, error, slow, busy, idle, action_done, ready
"""
from __future__ import annotations

import contextvars
import importlib.util
import inspect
import io
import json
import logging
import logging.handlers
import os
import queue
import sys
import threading
import time
import traceback
import types
from pathlib import Path

from flicker.plugins import api as api_mod
from flicker.plugins import sandbox

TIMEOUT = 5.0                 # seconds a single callback may run
log = logging.getLogger("flicker.plugins.host")


class Worker:
    """Runs one plugin's callbacks in order on its own thread."""

    def __init__(self, host: "Host", ctx: sandbox.Context) -> None:
        self.host, self.ctx, self.id = host, ctx, ctx.plugin_id
        self.q: queue.Queue = queue.Queue()
        self.busy_since: float | None = None
        self.label = ""
        self.waiting = False          # waiting for the user (ask/input): not "slow"
        self.dead = False
        self.thread = threading.Thread(target=self._loop, daemon=True,
                                       name=f"plugin-{self.id}")
        self.thread.start()

    def _loop(self) -> None:
        sandbox.current.set(self.ctx)
        while True:
            fn, args, label = self.q.get()
            if fn is None or self.dead:
                return
            self.label, self.busy_since = label, time.monotonic()
            self.host.send({"t": "busy", "plugin": self.id, "task": label})
            try:
                fn(*args)
            except Exception as e:      # plugin bug: report, keep the plugin alive
                self.host.report(self.id, f"{label}: {type(e).__name__}: {e}",
                                 traceback.format_exc())
            finally:
                self.busy_since = None
                self.host.send({"t": "idle", "plugin": self.id})


class Host:
    def __init__(self, out) -> None:
        self._out = out
        self._out_lock = threading.Lock()
        self.workers: dict[str, Worker] = {}
        self.apis: dict[str, api_mod.PluginAPI] = {}
        self.callbacks: dict[int, tuple[str, object]] = {}
        self.actions: dict[tuple[str, str], object] = {}
        self.state: dict = {}
        self._pending: dict[int, list] = {}
        self._req_ids = iter(range(1, 10 ** 9))

    # ------------------------------------------------------------------ output
    def send(self, msg: dict) -> None:
        line = json.dumps(msg, ensure_ascii=False, default=str) + "\n"
        with self._out_lock:
            try:
                self._out.write(line)
                self._out.flush()
            except (OSError, ValueError):
                pass                      # player went away; we'll exit on stdin EOF

    def report(self, plugin_id: str, message: str, details: str = "") -> None:
        log.warning("plugin %s: %s\n%s", plugin_id, message, details)
        self.send({"t": "error", "plugin": plugin_id, "message": message, "details": details})

    # ------------------------------------------------------------------ for the API
    def enqueue(self, plugin_id: str, fn, *args, label: str = "") -> None:
        w = self.workers.get(plugin_id)
        if w and not w.dead:
            w.q.put((fn, args, label or getattr(fn, "__name__", "callback")))

    def spawn(self, plugin_id: str, fn, *args) -> threading.Thread:
        ctx = contextvars.copy_context()
        w = self.workers.get(plugin_id)

        def run() -> None:
            sandbox.current.set(w.ctx if w else sandbox.UNKNOWN)
            try:
                fn(*args)
            except Exception as e:
                self.report(plugin_id, f"background task: {type(e).__name__}: {e}",
                            traceback.format_exc())
        t = threading.Thread(target=lambda: ctx.run(run), daemon=True,
                             name=f"plugin-{plugin_id}-bg")
        t.start()
        return t

    def grant(self, plugin_id: str, path: str, write: bool, tree: bool) -> None:
        """The user picked ``path`` in one of this plugin's file dialogs."""
        w = self.workers.get(plugin_id)
        if w:
            sandbox.grant(w.ctx, path, write, tree)

    def request(self, plugin_id: str, name: str, args: dict):
        """Ask the player something and wait for the reply (dialogs)."""
        rid = next(self._req_ids)
        slot = [threading.Event(), None]
        self._pending[rid] = slot
        w = self.workers.get(plugin_id)
        if w:
            w.waiting = True
        self.send({"t": "req", "id": rid, "plugin": plugin_id, "name": name, "args": args})
        try:
            slot[0].wait(timeout=3600)
            return slot[1]
        finally:
            self._pending.pop(rid, None)
            if w:
                w.waiting = False
                if w.busy_since is not None:
                    w.busy_since = time.monotonic()   # restart the clock after the dialog

    # ------------------------------------------------------------------ loading
    def load(self, spec: dict) -> None:
        pid = spec["id"]
        folder = Path(spec["folder"])
        data = Path(spec["data_dir"])
        ctx = sandbox.Context(pid, frozenset(spec.get("permissions", [])), str(folder),
                              str(data))
        worker = Worker(self, ctx)
        self.workers[pid] = worker
        api = api_mod.PluginAPI(self, pid, folder, data, spec.get("settings", {}),
                                spec.get("permissions", []))
        self.apis[pid] = api

        def activate() -> None:
            try:
                module = _import_plugin(pid, folder, spec.get("entry", "main.py"))
                if not hasattr(module, "activate"):
                    raise AttributeError("the entry file has no activate(api) function")
                api._module = module
                module.activate(api)
            except Exception as e:
                self.send({"t": "loaded", "plugin": pid, "ok": False,
                           "error": f"{type(e).__name__}: {e}",
                           "details": traceback.format_exc()})
                worker.dead = True
                return
            self.send({"t": "loaded", "plugin": pid, "ok": True,
                       "presets": api._presets, "actions": api._actions})
        worker.q.put((activate, (), "activate"))

    # ------------------------------------------------------------------ dispatch
    def handle(self, msg: dict) -> bool:
        """Returns False when the host should exit."""
        t = msg.get("t")
        if t == "init":
            self.state.update(msg.get("state", {}))
            for spec in msg.get("plugins", []):
                self.load(spec)
            self.send({"t": "ready"})
        elif t == "event":
            name, data = msg.get("name", ""), msg.get("data", {})
            if isinstance(data, dict):
                # Events carry the player state; keep api.player.state() current.
                self.state.update({k: v for k, v in data.items()
                                   if k not in ("kind", "id") or name != "track_changed"})
            # Look the handlers up on the plugin's own thread, *after* anything queued
            # before (e.g. activate() registering them), so no event is lost.
            for pid, api in self.apis.items():
                self.enqueue(pid, self._dispatch, pid, api, name, data, label=f"on {name}")
        elif t == "state":
            self.state.update(msg.get("data", {}))
        elif t == "callback":
            entry = self.callbacks.get(int(msg.get("cb", 0)))
            if entry:
                pid, fn = entry
                args = (msg["data"],) if msg.get("data") is not None else ()
                self.enqueue(pid, fn, *fit_args(fn, args), label=msg.get("label", "callback"))
        elif t == "action":
            pid, aid = msg.get("plugin", ""), msg.get("action", "")
            fn = self.actions.get((pid, aid))
            if fn is None:
                self.send({"t": "action_done", "plugin": pid, "action": aid,
                           "ok": False, "error": "unknown action"})
            else:
                def run(files=msg.get("files", [])) -> None:
                    # Tools may legitimately take minutes (processing files), so the
                    # watchdog leaves them alone; the user can still close the helper.
                    w = self.workers.get(pid)
                    ok = True
                    if w:
                        w.waiting = True
                    try:
                        fn(files)
                    except Exception:
                        ok = False
                        raise
                    finally:
                        if w:
                            w.waiting = False
                        self.send({"t": "action_done", "plugin": pid, "action": aid, "ok": ok})
                self.enqueue(pid, run, label=f"tool {aid}")
        elif t == "settings":
            pid = msg.get("plugin", "")
            api = self.apis.get(pid)
            if api:
                values = msg.get("values", {})

                def apply(api=api, values=values) -> None:
                    api.settings._update(values)
                    self._dispatch(pid, api, "settings_changed", values)
                self.enqueue(pid, apply, label="on settings_changed")
        elif t == "resp":
            slot = self._pending.get(int(msg.get("id", 0)))
            if slot:
                slot[1] = msg.get("value")
                slot[0].set()
        elif t == "quit":
            self.shutdown()
            return False
        return True

    def _dispatch(self, pid: str, api, name: str, data) -> None:
        """Runs on the plugin's thread: call each handler; one failing doesn't stop the rest."""
        for h in list(api._handlers.get(name, [])):
            try:
                h(data)
            except Exception as e:
                self.report(pid, f"on {name}: {type(e).__name__}: {e}", traceback.format_exc())

    def shutdown(self, grace: float = 1.5) -> None:
        for pid, api in self.apis.items():
            module = getattr(api, "_module", None)
            if module is not None and hasattr(module, "deactivate"):
                self.enqueue(pid, module.deactivate, label="deactivate")
        for w in self.workers.values():
            w.q.put((None, (), ""))
        end = time.monotonic() + grace
        for w in self.workers.values():
            w.thread.join(timeout=max(0.0, end - time.monotonic()))

    # ------------------------------------------------------------------ watchdog
    def watchdog(self) -> None:
        sandbox.mark_host_thread()
        while True:
            time.sleep(0.25)
            now = time.monotonic()
            for w in list(self.workers.values()):
                if (w.busy_since is not None and not w.waiting and not w.dead
                        and now - w.busy_since > TIMEOUT):
                    w.dead = True
                    self.send({"t": "slow", "plugin": w.id, "task": w.label,
                               "seconds": round(now - w.busy_since, 1)})


def fit_args(fn, args: tuple) -> tuple:
    """Drop arguments a callback doesn't take, so ``lambda: ...`` works where the player
    sends a value (checked state, menu entry id) and ``def cb(checked)`` gets it.
    Only parameters *without* a default count, so the closure idiom ``lambda m=m: ...``
    never receives the value by accident."""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return args
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return args
    n = sum(1 for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            and p.default is p.empty)
    return args[:n]


def _import_plugin(pid: str, folder: Path, entry: str):
    """Import the entry file as a module of a per-plugin package, so plugins can use
    relative imports ("from . import helpers") without clashing with each other."""
    pkg_name = "flicker_plugin_" + "".join(c if c.isalnum() else "_" for c in pid)
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(folder)]
    sys.modules[pkg_name] = pkg
    mod_name = f"{pkg_name}.{Path(entry).stem}"
    spec = importlib.util.spec_from_file_location(mod_name, folder / entry)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    # The protocol owns the real stdout; anything plugins print goes to the log instead.
    proto_out = io.TextIOWrapper(os.fdopen(os.dup(sys.stdout.fileno()), "wb"),
                                 encoding="utf-8", newline="\n")
    proto_in = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    from flicker.paths import app_root, config_dir
    handler = logging.handlers.RotatingFileHandler(
        config_dir() / "plugins.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    sys.stdout = sys.stderr = _LogWriter(logging.getLogger("plugin.print"))

    sandbox.install(extra_trusted=[app_root()])
    host = Host(proto_out)
    threading.Thread(target=host.watchdog, daemon=True, name="flicker-host-watchdog").start()
    for line in proto_in:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not host.handle(msg):
            break
    else:
        host.shutdown(grace=0.5)        # player vanished (stdin closed)
    return 0


class _LogWriter(io.TextIOBase):
    def __init__(self, logger: logging.Logger) -> None:
        self._log = logger

    def write(self, s: str) -> int:
        if s.strip():
            self._log.info(s.rstrip())
        return len(s)


if __name__ == "__main__":
    sys.exit(main())
