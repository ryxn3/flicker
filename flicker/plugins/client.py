"""Player side of the plugin system: starts the host process, routes its messages to a
*bridge* (the player window, or the right-click helper), and recovers from failures.

Failure handling:
  * exception in a plugin callback  -> error shown, plugin keeps running
  * callback runs > 5 s ("slow")     -> plugin disabled, host restarted without it
  * host process dies                -> plugins that were busy get disabled, host restarted
                                        (at most MAX_RESTARTS times per session)
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from flicker.plugins import registry
from flicker.plugins.manifest import SENSITIVE
from flicker.settings import settings
from flicker.tools import ffbin

log = logging.getLogger(__name__)
MAX_RESTARTS = 3
# Requests/commands that need a permission. Checked here, in the player process, so a
# plugin can't get around it however it's written.
REQUIRES = {"paste": "clipboard"}


def host_command() -> list[str]:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, "--plugin-host"]
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    return [str(py if py.exists() else exe), "-m", "flicker.plugins.host"]


class PluginManager(QObject):
    changed = Signal()                        # status/list changed (refresh UI)
    _incoming = Signal(object)                # message from host thread -> UI thread
    _exited = Signal(int)

    def __init__(self, bridge, only: list[str] | None = None) -> None:
        super().__init__()
        self.bridge = bridge
        self.only = only                      # helper: run just these plugins
        self.cfg = settings()
        self.installed: dict[str, registry.Installed] = {}
        self.status: dict[str, dict] = {}     # id -> {"state", "error", "details"}
        self.pages: dict[str, list[dict]] = {}  # settings page schemas
        self._proc: subprocess.Popen | None = None
        self._write_lock = threading.Lock()
        self._busy: set[str] = set()
        self._restarts = 0
        self._stopping = False
        self._running: list[str] = []
        self._contrib: dict[str, tuple[list, list]] = {}
        self.wants_position = False
        self._incoming.connect(self._handle)
        self._exited.connect(self._on_exit)
        self.rediscover()

    # ------------------------------------------------------------------ state
    def rediscover(self) -> None:
        self.installed = registry.discover()
        for pid, inst in self.installed.items():
            st = self.status.setdefault(pid, {"state": "off", "error": ""})
            if inst.error:
                st.update(state="invalid", error=inst.error)
            elif not inst.manifest.compatible():
                st.update(state="incompatible", error=(
                    f"needs Flicker {inst.manifest.min_flicker_version} or newer"))
            elif not self.is_enabled(pid) and st["state"] in ("running", "starting"):
                st.update(state="off")
        for pid in list(self.status):
            if pid not in self.installed:
                del self.status[pid]
        self.changed.emit()

    def is_enabled(self, pid: str) -> bool:
        return bool((self.cfg.get("plugins.enabled", {}) or {}).get(pid, False))

    def needs_approval(self, pid: str) -> list[str]:
        """Sensitive permissions the user hasn't approved yet."""
        inst = self.installed.get(pid)
        if not inst or not inst.manifest:
            return []
        approved = set((self.cfg.get("plugins.approved", {}) or {}).get(pid, []))
        return [p for p in inst.manifest.sensitive if p not in approved]

    def set_enabled(self, pid: str, on: bool, approved: list[str] | None = None) -> None:
        enabled = dict(self.cfg.get("plugins.enabled", {}) or {})
        enabled[pid] = on
        self.cfg.set("plugins.enabled", enabled)
        if approved:
            ap = dict(self.cfg.get("plugins.approved", {}) or {})
            ap[pid] = sorted(set(ap.get(pid, [])) | set(approved))
            self.cfg.set("plugins.approved", ap)
        self.cfg.save()
        self.status.setdefault(pid, {})["error"] = ""
        if not on:
            self._drop_contributions(pid)
        self.restart(reset_count=True)

    def has_permission(self, pid: str, perm: str) -> bool:
        inst = self.installed.get(pid)
        return bool(inst and inst.manifest and perm in inst.manifest.permissions
                    and perm not in self.needs_approval(pid))

    def plugin_folder(self, pid: str) -> Path | None:
        inst = self.installed.get(pid)
        return inst.manifest.folder if inst and inst.manifest else None

    def plugin_settings(self, pid: str) -> dict:
        return dict((self.cfg.get("plugins.settings", {}) or {}).get(pid, {}))

    def save_plugin_settings(self, pid: str, values: dict, notify: bool = True) -> None:
        all_s = dict(self.cfg.get("plugins.settings", {}) or {})
        all_s[pid] = values
        self.cfg.set("plugins.settings", all_s)
        self.cfg.save()
        if notify:
            self.send({"t": "settings", "plugin": pid, "values": values})

    def _runnable(self) -> list[str]:
        ids = []
        for pid, inst in self.installed.items():
            if self.only is not None and pid not in self.only:
                continue
            if inst.error or not inst.manifest.compatible():
                continue
            if (self.only is None and not self.is_enabled(pid)) or self.needs_approval(pid):
                continue
            ids.append(pid)
        return ids

    # ------------------------------------------------------------------ process
    def start(self, state: dict | None = None) -> None:
        ids = self._runnable()
        self._running = ids
        for pid in ids:
            self.status[pid].update(state="starting", error="", details="")
        if not ids:
            self.changed.emit()
            return
        try:
            self._proc = subprocess.Popen(
                host_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=ffbin.NO_WINDOW)
        except OSError as e:
            log.exception("can't start plugin host")
            for pid in ids:
                self.status[pid].update(state="error", error=f"plugin host failed: {e}")
            self.changed.emit()
            return
        proc = self._proc
        threading.Thread(target=self._reader, args=(proc,), daemon=True,
                         name="plugin-host-reader").start()
        specs = []
        for pid in ids:
            m = self.installed[pid].manifest
            specs.append({"id": pid, "folder": str(m.folder), "entry": m.entry,
                          "permissions": m.permissions,
                          "data_dir": str(registry.data_dir(pid)),
                          "settings": self.plugin_settings(pid)})
        self.send({"t": "init", "plugins": specs, "state": state or {}})
        self.changed.emit()

    def _reader(self, proc: subprocess.Popen) -> None:
        for raw in proc.stdout:
            try:
                self._incoming.emit(json.loads(raw.decode("utf-8")))
            except ValueError:
                continue
        code = proc.wait()
        if proc is self._proc:
            self._exited.emit(code)

    def send(self, msg: dict) -> None:
        proc = self._proc
        if not proc or proc.poll() is not None:
            return
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (OSError, ValueError):
                pass

    def stop(self, grace: float = 2.0) -> None:
        self._stopping = True
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            try:
                proc.stdin.write(b'{"t": "quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=grace)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                proc.kill()
        for pid in self._running:
            if self.status.get(pid, {}).get("state") in ("running", "starting"):
                self.status[pid]["state"] = "off"
        for pid in list(self._running):
            self.bridge.clear_plugin(pid)
        self._running = []
        self._busy.clear()
        self._stopping = False

    def restart(self, reset_count: bool = False, state: dict | None = None) -> None:
        if reset_count:
            self._restarts = 0
        self.stop()
        self.rediscover()
        self.start(state if state is not None else self.bridge.player_state())

    def _on_exit(self, code: int) -> None:
        if self._stopping:
            return
        self._proc = None
        culprits = set(self._busy) or (set(self._running) if len(self._running) == 1 else set())
        log.warning("plugin host exited (%s); busy: %s", code, culprits)
        for pid in culprits:
            self._disable(pid, "crashed", "The plugin crashed Flicker's plugin host.")
        for pid in self._running:
            self.bridge.clear_plugin(pid)
        self._running = []
        self._busy.clear()
        if self._restarts < MAX_RESTARTS:
            self._restarts += 1
            QTimer.singleShot(500, lambda: (self.rediscover(),
                                            self.start(self.bridge.player_state())))
        else:
            for pid, st in self.status.items():
                if st.get("state") in ("running", "starting"):
                    st.update(state="error", error="the plugin host keeps stopping")
        self.changed.emit()

    def _disable(self, pid: str, state: str, error: str, details: str = "") -> None:
        enabled = dict(self.cfg.get("plugins.enabled", {}) or {})
        if self.only is None:
            enabled[pid] = False
            self.cfg.set("plugins.enabled", enabled)
            self.cfg.save()
        self.status.setdefault(pid, {}).update(state=state, error=error, details=details)
        self._drop_contributions(pid)
        self.bridge.plugin_failed(pid, self.name(pid), error)

    def name(self, pid: str) -> str:
        inst = self.installed.get(pid)
        return inst.manifest.name if inst and inst.manifest else pid

    # ------------------------------------------------------------------ contributions
    def _store_contributions(self, pid: str, presets: list, actions: list) -> None:
        if self.only is not None:
            return                      # helper runs: don't rewrite the menu registry
        if registry.set_contributions(pid, presets, actions):
            self.bridge.contributions_changed()

    def _drop_contributions(self, pid: str) -> None:
        if self.only is None and registry.clear_contributions(pid):
            self.bridge.contributions_changed()

    # ------------------------------------------------------------------ messages
    def _handle(self, msg: dict) -> None:
        t, pid = msg.get("t"), msg.get("plugin", "")
        if t == "loaded":
            if msg.get("ok"):
                # (start() cleared old errors; keep any reported while activate() ran)
                self.status[pid].update(state="running")
                self._store_contributions(pid, msg.get("presets", []), msg.get("actions", []))
                self.bridge.plugin_loaded(pid)
            else:
                self.status[pid].update(state="error", error=msg.get("error", ""),
                                        details=msg.get("details", ""))
                self.bridge.plugin_failed(pid, self.name(pid), msg.get("error", ""))
            self.changed.emit()
        elif t == "busy":
            self._busy.add(pid)
        elif t == "idle":
            self._busy.discard(pid)
        elif t == "error":
            self.status.setdefault(pid, {}).update(error=msg.get("message", ""),
                                                  details=msg.get("details", ""))
            self.bridge.plugin_error(pid, self.name(pid), msg.get("message", ""))
            self.changed.emit()
        elif t == "slow":
            self._disable(pid, "disabled", (
                f"stopped responding ({msg.get('task', 'a task')} ran over "
                f"{msg.get('seconds', 5)} s) and was turned off"))
            # The stuck thread can't be stopped; restart the host without this plugin.
            QTimer.singleShot(0, lambda: self.restart())
            self.changed.emit()
        elif t == "cmd":
            name, args = msg.get("name", ""), msg.get("args", {})
            if name == "settings_page":
                self.pages[pid] = args.get("fields", [])
                self.changed.emit()
            elif name == "subscribe_position":
                self.wants_position = True
            elif name == "settings_set":
                values = args.get("values")
                if isinstance(values, dict):
                    self.save_plugin_settings(pid, {**self.plugin_settings(pid), **values},
                                              notify=False)
            elif REQUIRES.get(name) and not self.has_permission(pid, REQUIRES[name]):
                self._denied(pid, name)
            else:
                try:
                    self.bridge.command(pid, name, args)
                except ValueError as e:     # invalid UI description etc.: tell the author
                    log.warning("plugin %s command %s: %s", pid, name, e)
                    self.status.setdefault(pid, {}).update(error=f"{name}: {e}", details="")
                    self.bridge.plugin_error(pid, self.name(pid), f"{name}: {e}")
                    self.changed.emit()
                except Exception:   # a bad request must never take the player down
                    log.exception("plugin %s command %s failed", pid, name)
        elif t == "req":
            rid = msg.get("id")

            def reply(value, rid=rid) -> None:
                self.send({"t": "resp", "id": rid, "value": value})
            name = msg.get("name", "")
            if REQUIRES.get(name) and not self.has_permission(pid, REQUIRES[name]):
                self._denied(pid, name)
                reply(None)
            else:
                self.bridge.request(pid, name, msg.get("args", {}), reply)
        elif t == "action_done":
            self.bridge.action_done(pid, msg.get("action", ""), bool(msg.get("ok")))
        elif t == "ready":
            # Queued behind each plugin's activate(), so every plugin sees it after loading.
            state = self.bridge.player_state()
            self.emit_event("app_start", state)
            # Plugins load in the background, often after a file already started: replay
            # that so they don't have to special-case startup.
            if state.get("path"):
                self.emit_event("file_loaded", state)
                if state.get("playing"):
                    self.emit_event("playback_started", state)

    def _denied(self, pid: str, name: str) -> None:
        perm = REQUIRES[name]
        text = f"{name} needs the \"{perm}\" permission"
        self.status.setdefault(pid, {}).update(error=text, details="")
        self.bridge.plugin_error(pid, self.name(pid), text)
        self.changed.emit()

    # ------------------------------------------------------------------ to plugins
    def emit_event(self, name: str, data: dict | None = None) -> None:
        if self._proc:
            self.send({"t": "event", "name": name, "data": data or {}})

    def callback(self, cb: int, data=None, label: str = "") -> None:
        if cb:
            self.send({"t": "callback", "cb": cb, "data": data, "label": label})

    def run_action(self, pid: str, action: str, files: list[str]) -> None:
        self.send({"t": "action", "plugin": pid, "action": action, "files": files})

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None
