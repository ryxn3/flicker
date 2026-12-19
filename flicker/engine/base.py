"""Backend-neutral player interface.

Every backend (mpv today) implements this class, and the UI uses nothing else, so the
backend could be swapped later. Signals are delivered on the Qt GUI thread.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Signal


@dataclass
class Track:
    id: int
    type: str              # "video" | "audio" | "sub"
    title: str = ""
    lang: str = ""
    codec: str = ""
    external: bool = False
    selected: bool = False
    album_art: bool = False
    channels: int = 0
    path: str = ""          # external tracks: the file they were loaded from

    @property
    def label(self) -> str:
        parts = [p for p in (self.title, f"[{self.lang}]" if self.lang else "") if p]
        name = " ".join(parts) or f"Track {self.id}"
        extra = [self.codec] if self.codec else []
        if self.channels:
            extra.append(f"{self.channels} ch")
        if self.external:
            extra.append("external")
        return f"{name} ({', '.join(extra)})" if extra else name


@dataclass
class Chapter:
    time: float
    title: str


EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)   # Hz


class PlayerBackend(QObject):
    position_changed = Signal(float)   # seconds
    duration_changed = Signal(float)   # seconds (0 if unknown, e.g. live streams)
    pause_changed = Signal(bool)       # True when paused
    volume_changed = Signal(float)     # 0-200 (%)
    mute_changed = Signal(bool)
    speed_changed = Signal(float)
    file_loaded = Signal(str)          # path or URL
    playback_ended = Signal()          # reached end of file
    idle_changed = Signal(bool)        # True when nothing is loaded
    error = Signal(str)                # human-readable message
    tracks_changed = Signal(list)      # list[Track]
    chapters_changed = Signal(list)    # list[Chapter]
    title_changed = Signal(str)        # media title (tags, or stream title)
    video_size_changed = Signal(int, int)
    # Mouse input on the native video surface (which Qt can't see directly).
    video_double_clicked = Signal()
    video_wheel = Signal(int)          # +1 up, -1 down
    video_right_clicked = Signal()
    video_back = Signal()              # mouse "back" button
    video_forward = Signal()
    mouse_moved = Signal()

    # --- lifecycle
    def attach(self, win_id: int) -> None: raise NotImplementedError
    def shutdown(self) -> None: raise NotImplementedError

    # --- transport
    def load(self, path: str, start: float = 0.0) -> None: raise NotImplementedError
    def play(self) -> None: raise NotImplementedError
    def pause(self) -> None: raise NotImplementedError
    def toggle_pause(self) -> None: raise NotImplementedError
    def stop(self) -> None: raise NotImplementedError
    def seek(self, seconds: float, absolute: bool = True) -> None: raise NotImplementedError
    def frame_step(self, forward: bool = True) -> None: raise NotImplementedError
    def set_speed(self, speed: float) -> None: raise NotImplementedError
    def set_loop_file(self, on: bool) -> None: raise NotImplementedError
    def set_ab_loop(self, a: float | None, b: float | None) -> None: raise NotImplementedError
    def position(self) -> float: raise NotImplementedError
    def duration(self) -> float: raise NotImplementedError
    def is_paused(self) -> bool: raise NotImplementedError

    # --- audio
    def set_volume(self, percent: float) -> None: raise NotImplementedError
    def set_mute(self, muted: bool) -> None: raise NotImplementedError
    def set_audio_delay(self, seconds: float) -> None: raise NotImplementedError
    def audio_delay(self) -> float: raise NotImplementedError
    def audio_devices(self) -> list[tuple[str, str]]: raise NotImplementedError
    def set_audio_device(self, name: str) -> None: raise NotImplementedError
    def set_audio_filters(self, eq_gains: list[float] | None, normalize: bool) -> None:
        raise NotImplementedError
    def set_visualizer(self, on: bool) -> None: raise NotImplementedError

    # --- tracks / subtitles
    def tracks(self) -> list[Track]: raise NotImplementedError
    def select_track(self, kind: str, track_id: int | None) -> None: raise NotImplementedError
    def set_secondary_sub(self, track_id: int | None) -> None: raise NotImplementedError
    def add_subtitle(self, path: str) -> None: raise NotImplementedError
    def add_audio(self, path: str) -> None: raise NotImplementedError
    def set_sub_delay(self, seconds: float) -> None: raise NotImplementedError
    def sub_delay(self) -> float: raise NotImplementedError
    def set_sub_visible(self, on: bool) -> None: raise NotImplementedError
    def set_sub_style(self, font: str, scale: float, color: str, outline_color: str,
                      outline: float, position: int) -> None: raise NotImplementedError
    def set_sub_auto_load(self, on: bool) -> None: raise NotImplementedError

    # --- video
    def set_aspect(self, ratio: str | None) -> None: raise NotImplementedError
    def set_crop(self, ratio: float | None) -> None: raise NotImplementedError
    def set_zoom(self, zoom: float) -> None: raise NotImplementedError
    def set_pan(self, x: float, y: float) -> None: raise NotImplementedError
    def set_rotation(self, degrees: int) -> None: raise NotImplementedError
    def set_flip(self, horizontal: bool, vertical: bool) -> None: raise NotImplementedError
    def set_deinterlace(self, mode: str) -> None: raise NotImplementedError
    def set_video_eq(self, brightness: int, contrast: int, saturation: int, gamma: int,
                     hue: int) -> None: raise NotImplementedError
    def set_hwdec(self, on: bool) -> None: raise NotImplementedError
    def hwdec_in_use(self) -> str: raise NotImplementedError
    def set_hdr_mode(self, mode: str) -> None: raise NotImplementedError
    def set_live_upscale(self, on: bool) -> str:
        """Anime4K shaders while playing; returns the mode in use ("" = off/unavailable)."""
        return ""
    def set_smooth_motion(self, on: bool) -> None:
        """Smooth out judder by resampling to the display's refresh rate."""
    def screenshot(self, path: str, subtitles: bool = True) -> None: raise NotImplementedError

    # --- chapters, OSD, input
    def chapters(self) -> list[Chapter]: raise NotImplementedError
    def set_chapter(self, index: int) -> None: raise NotImplementedError
    def current_chapter(self) -> int: raise NotImplementedError
    def show_osd(self, text: str, ms: int = 1500) -> None: raise NotImplementedError
    def set_languages(self, audio: str, subs: str) -> None:
        """Comma-separated preferred languages, e.g. "en,eng" ("" = file default)."""
        raise NotImplementedError
    def versions(self) -> dict[str, str]:
        """Backend component versions for the About dialog's debug info."""
        return {}

    def set_raw(self, name: str, value: str) -> bool:
        """Expert escape hatch: set a backend-specific option by name."""
        raise NotImplementedError
    def bind_key(self, key: str, callback: Callable[[], None]) -> None: raise NotImplementedError
    def unbind_key(self, key: str) -> None: raise NotImplementedError
