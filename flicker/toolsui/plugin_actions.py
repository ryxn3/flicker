"""Runs a plugin's right-click tool from the helper (the player may not be open)."""
from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtWidgets import QMessageBox, QSystemTrayIcon

from flicker.plugins.client import PluginManager

log = logging.getLogger(__name__)


class HelperBridge:
    """The subset of the player bridge that makes sense without a player."""

    def __init__(self, tray: QSystemTrayIcon, on_done: Callable[[], None]) -> None:
        self.tray = tray
        self.on_done = on_done
        self.manager: PluginManager | None = None
        self.pending: tuple[str, str, list[str]] | None = None

    def player_state(self) -> dict:
        return {}

    def clear_plugin(self, pid: str) -> None: ...

    def contributions_changed(self) -> None: ...

    def plugin_loaded(self, pid: str) -> None:
        if self.pending and self.pending[0] == pid:
            p, self.pending = self.pending, None
            self.manager.run_action(*p)

    def plugin_failed(self, pid: str, name: str, error: str) -> None:
        QMessageBox.warning(None, "Flicker Tools", f"Plugin \"{name}\" failed: {error}")
        self._finish()

    def plugin_error(self, pid: str, name: str, message: str) -> None:
        self.tray.showMessage("Flicker Tools", f"{name}: {message}",
                              QSystemTrayIcon.MessageIcon.Warning, 6000)

    def command(self, pid: str, name: str, args: dict) -> None:
        if name == "osd":
            self.tray.showMessage(self.manager.name(pid), str(args.get("text", ""))[:300],
                                  QSystemTrayIcon.MessageIcon.Information,
                                  max(2000, int(args.get("ms", 3000))))
        elif name == "message":
            QMessageBox.information(None, str(args.get("title", "")), str(args.get("text", "")))
        else:
            log.debug("plugin %s: %s ignored outside the player", pid, name)

    def request(self, pid: str, name: str, args: dict, reply: Callable) -> None:
        from flicker.app.plugin_bridge import run_request
        run_request(None, name, args, reply)

    def action_done(self, pid: str, action: str, ok: bool) -> None:
        self._finish()

    def _finish(self) -> None:
        if self.manager:
            self.manager.stop(grace=1.0)
        self.on_done()


def run_plugin_action(ref: str, files: list[str], tray: QSystemTrayIcon,
                      on_done: Callable[[], None]) -> PluginManager:
    """``ref`` is "plugin-id:action-id". Starts a host with just that plugin, waits for it
    to load, then runs the action with ``files``."""
    pid, _, action = ref.partition(":")
    bridge = HelperBridge(tray, on_done)
    manager = PluginManager(bridge, only=[pid])
    bridge.manager = manager
    if not manager.is_enabled(pid) or manager.needs_approval(pid):
        QMessageBox.warning(None, "Flicker Tools", "That plugin is turned off. Turn it on in "
                            "Flicker's Settings > Plugins.")
        on_done()
        return manager
    bridge.pending = (pid, action, files)
    manager.start({})
    return manager
