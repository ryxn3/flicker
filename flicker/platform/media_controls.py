"""OS media controls: Windows SMTC (System Media Transport Controls).

This puts Flicker in the volume flyout / lock screen with title, artist and cover, and
makes the keyboard's media keys work even when Flicker isn't focused. Setup takes
~250 ms (WinRT), so it runs on a background thread after the window is up.

macOS (Now Playing) and Linux (MPRIS) implement the same interface later; until then
:class:`MediaControls` is a harmless no-op there.
"""
from __future__ import annotations

import logging
import sys
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class MediaControls(QObject):
    play = Signal()
    pause = Signal()
    toggle = Signal()
    stop = Signal()
    next = Signal()
    previous = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._smtc = None
        self._ready = threading.Event()
        self._pending: dict | None = None
        self._lock = threading.Lock()
        self._cover_file = Path(tempfile.gettempdir()) / "flicker-nowplaying-cover"

    def start(self) -> None:
        """Set up the OS integration once (safe to call again)."""
        if getattr(self, "_started", False):
            return
        self._started = True
        if sys.platform == "win32":
            threading.Thread(target=self._init_windows, daemon=True, name="smtc").start()
        else:
            self._ready.set()

    # ------------------------------------------------------------------ windows
    def _init_windows(self) -> None:
        try:
            from winrt.windows.media import SystemMediaTransportControlsButton as B
            from winrt.windows.media.playback import MediaPlayer
            # A MediaPlayer gives a desktop app its own SMTC session; we disable the
            # player's built-in command handling and drive the controls ourselves.
            self._player = MediaPlayer()
            self._player.command_manager.is_enabled = False
            s = self._player.system_media_transport_controls
            s.is_enabled = True
            s.is_play_enabled = s.is_pause_enabled = s.is_stop_enabled = True
            s.is_next_enabled = s.is_previous_enabled = True
            mapping = {B.PLAY: self.play, B.PAUSE: self.pause, B.STOP: self.stop,
                       B.NEXT: self.next, B.PREVIOUS: self.previous}

            def pressed(_sender, args) -> None:
                sig = mapping.get(args.button)
                if sig is not None:
                    sig.emit()     # queued onto the UI thread
            self._token = s.add_button_pressed(pressed)
            self._smtc = s
        except Exception:  # missing WinRT packages or an old Windows: just skip
            log.info("Windows media controls unavailable", exc_info=True)
        finally:
            self._ready.set()
        with self._lock:
            pending, self._pending = self._pending, None
        if pending:
            self._apply(**pending)

    def update(self, state: str, title: str = "", artist: str = "", album: str = "",
               video: bool = False, cover: bytes | None = None) -> None:
        """state: "playing" | "paused" | "stopped"."""
        args = dict(state=state, title=title, artist=artist, album=album, video=video,
                    cover=cover)
        if not self._ready.is_set():
            with self._lock:
                self._pending = args
            return
        threading.Thread(target=self._apply, kwargs=args, daemon=True).start()

    def _apply(self, state: str, title: str, artist: str, album: str, video: bool,
               cover: bytes | None) -> None:
        s = self._smtc
        if s is None:
            return
        try:
            from winrt.windows.media import MediaPlaybackStatus as S, MediaPlaybackType as T
            s.playback_status = {"playing": S.PLAYING, "paused": S.PAUSED}.get(state, S.STOPPED)
            u = s.display_updater
            u.clear_all()
            if state != "stopped":
                if video:
                    u.type = T.VIDEO
                    u.video_properties.title = title
                    u.video_properties.subtitle = artist
                else:
                    u.type = T.MUSIC
                    u.music_properties.title = title
                    u.music_properties.artist = artist
                    u.music_properties.album_title = album
                if cover:
                    self._set_cover(u, cover)
            u.update()
        except Exception:
            log.debug("SMTC update failed", exc_info=True)

    def _set_cover(self, updater, cover: bytes) -> None:
        from winrt.windows.foundation import Uri
        from winrt.windows.storage.streams import RandomAccessStreamReference
        ext = ".png" if cover[:4] == b"\x89PNG" else ".jpg"
        path = self._cover_file.with_suffix(ext)
        path.write_bytes(cover)
        updater.thumbnail = RandomAccessStreamReference.create_from_uri(Uri(path.as_uri()))
