"""libmpv implementation of :class:`PlayerBackend`.

mpv runs its own threads and calls our observers from its event thread. We only emit
Qt signals from there; Qt queues them onto the GUI thread because the emitting thread
differs from the receiver's thread.
"""
from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtCore import Signal

from flicker.engine.base import EQ_BANDS, Chapter, PlayerBackend, Track
from flicker.paths import add_native_paths

add_native_paths()
import mpv  # noqa: E402  (must come after add_native_paths)

log = logging.getLogger(__name__)

VISUALIZER = ("[aid1]asplit[ao][v];[v]showwaves=s=1280x720:mode=cline:rate=30:"
              "colors=0xF5A623|0xC77F10[vo]")


def _shader_cache():
    from flicker.paths import config_dir
    d = config_dir() / "cache" / "shaders"
    d.mkdir(parents=True, exist_ok=True)
    return d


class MpvBackend(PlayerBackend):
    _ui_call = Signal(object)   # runs a callable on the UI thread

    def __init__(self) -> None:
        super().__init__()
        self._ui_call.connect(lambda fn: fn())
        self._mpv: mpv.MPV | None = None
        self._last_pos = -1.0
        self._current = ""
        self._hwdec = "auto-safe"
        self._flip = (False, False)
        self._visualizer = True
        self._bindings: dict[str, object] = {}

    # ------------------------------------------------------------------ lifecycle
    def attach(self, win_id: int) -> None:
        self._mpv = mpv.MPV(
            wid=str(win_id),
            vo="gpu-next",
            hwdec=self._hwdec,           # hardware decoding, software fallback
            keep_open="yes",             # stay on the last frame; the UI picks what's next
            idle="yes",
            osc="no",                    # Flicker draws its own controls
            input_default_bindings="no",  # no mpv defaults; Flicker's keymap is bound below
            input_vo_keyboard="yes",     # keys typed while the video has focus reach us
            volume_max="200",
            audio_pitch_correction="yes",
            sub_auto="fuzzy",            # load "Movie.en.srt" next to "Movie.mkv"
            osd_on_seek="no",            # we show our own OSD text
            osd_duration="1500",
            osd_font_size="34",
            osd_border_size="2",
            cursor_autohide="1000",
            cursor_autohide_fs_only="yes",
            screenshot_format="png",
            # Compiled shaders (live upscaling, tone mapping) are kept, so they're only
            # built the first time instead of stalling the first frames of every video.
            gpu_shader_cache_dir=str(_shader_cache()),
            ytdl="no",
            log_handler=self._on_log,
            loglevel="warn",
        )
        m = self._mpv
        m.observe_property("time-pos", self._on_time)
        m.observe_property("duration", lambda _n, v: self.duration_changed.emit(float(v or 0)))
        m.observe_property("pause", lambda _n, v: self.pause_changed.emit(bool(v)))
        m.observe_property("volume", lambda _n, v: v is not None and self.volume_changed.emit(float(v)))
        m.observe_property("mute", lambda _n, v: self.mute_changed.emit(bool(v)))
        m.observe_property("speed", lambda _n, v: v is not None and self.speed_changed.emit(float(v)))
        m.observe_property("idle-active", lambda _n, v: self.idle_changed.emit(bool(v)))
        m.observe_property("eof-reached", lambda _n, v: v and self.playback_ended.emit())
        m.observe_property("track-list", lambda _n, v: self.tracks_changed.emit(_tracks(v)))
        m.observe_property("chapter-list", lambda _n, v: self.chapters_changed.emit(
            [Chapter(float(c.get("time", 0)), c.get("title", "") or "") for c in v or []]))
        m.observe_property("media-title", lambda _n, v: self.title_changed.emit(str(v or "")))
        m.observe_property("video-params", self._on_video_params)
        m.observe_property("mouse-pos", lambda _n, _v: self.mouse_moved.emit())
        m.event_callback("file-loaded")(self._on_file_loaded)
        m.event_callback("end-file")(self._on_end_file)
        self._bind_mouse("MBTN_LEFT_DBL", self.video_double_clicked.emit)
        self._bind_mouse("MBTN_RIGHT", self.video_right_clicked.emit)
        self._bind_mouse("MBTN_BACK", self.video_back.emit)
        self._bind_mouse("MBTN_FORWARD", self.video_forward.emit)
        self._bind_mouse("WHEEL_UP", lambda: self.video_wheel.emit(1))
        self._bind_mouse("WHEEL_DOWN", lambda: self.video_wheel.emit(-1))

    def shutdown(self) -> None:
        if self._mpv is not None:
            self._mpv.terminate()
            self._mpv = None

    def _set(self, name: str, value) -> bool:
        """Set a runtime mpv property; returns False (and logs) if mpv rejects it.

        Note: python-mpv's ``m["x"]`` addresses *options* ("options/x"), while attribute
        access addresses live *properties*, which is what we want."""
        try:
            setattr(self._mpv, name.replace("-", "_"), value)
            return True
        except (mpv.ShutdownError, AttributeError, TypeError, ValueError, RuntimeError,
                SystemError) as e:
            log.warning("mpv rejected %s=%r: %s", name, value, e)
            return False

    def _get(self, name: str, default=None):
        try:
            v = getattr(self._mpv, name.replace("-", "_"))
            return default if v is None else v
        except (mpv.ShutdownError, AttributeError, RuntimeError, SystemError):
            return default

    # ------------------------------------------------------------------ input
    def _bind_mouse(self, key: str, action: Callable[[], None]) -> None:
        def handler(state, _name, _char):
            if state[0] == "d":
                action()
        self._mpv.register_key_binding(key, handler)

    def bind_key(self, key: str, callback: Callable[[], None]) -> None:
        def handler(state, _name, _char):
            if state[0] in ("d", "r", "p"):   # down, auto-repeat, press
                self._key_relay(callback)
        self.unbind_key(key)
        try:
            self._mpv.register_key_binding(key, handler)
            self._bindings[key] = handler
        except (TypeError, ValueError, RuntimeError) as e:
            log.warning("mpv can't bind %s: %s", key, e)

    def _key_relay(self, callback) -> None:
        # Key callbacks run on mpv's thread; hop to the UI thread via a queued signal.
        self._ui_call.emit(callback)

    def unbind_key(self, key: str) -> None:
        if key in self._bindings:
            try:
                self._mpv.unregister_key_binding(key)
            except (KeyError, RuntimeError):
                pass
            del self._bindings[key]

    # ------------------------------------------------------------------ transport
    def load(self, path: str, start: float = 0.0) -> None:
        self._current = path
        self._last_pos = -1.0
        self._set("lavfi-complex", "")    # the visualizer graph must not leak into videos
        opts = {"start": f"{start:.3f}"} if start > 0 else {}
        self._mpv.loadfile(path, "replace", **opts)
        self._mpv.pause = False

    def play(self) -> None:
        self._mpv.pause = False

    def pause(self) -> None:
        self._mpv.pause = True

    def toggle_pause(self) -> None:
        if self._get("eof-reached", False):   # at the end: Play restarts the file
            self.seek(0)
            self._mpv.pause = False
        else:
            self._mpv.cycle("pause")

    def stop(self) -> None:
        self._mpv.stop()

    def seek(self, seconds: float, absolute: bool = True) -> None:
        if self._get("idle-active", True):
            return
        # "+exact" decodes forward from the previous keyframe so we land on the requested
        # time, not on the nearest keyframe (which can be many seconds away).
        try:
            self._mpv.command("seek", seconds, ("absolute" if absolute else "relative") + "+exact")
        except SystemError:
            pass   # seeking a non-seekable stream

    def frame_step(self, forward: bool = True) -> None:
        if not self._get("idle-active", True):
            self._mpv.command("frame-step" if forward else "frame-back-step")

    def set_speed(self, speed: float) -> None:
        self._set("speed", max(0.25, min(4.0, round(speed, 2))))

    def set_loop_file(self, on: bool) -> None:
        self._set("loop-file", "inf" if on else "no")

    def set_ab_loop(self, a: float | None, b: float | None) -> None:
        self._set("ab-loop-a", "no" if a is None else a)
        self._set("ab-loop-b", "no" if b is None else b)

    def position(self) -> float:
        return float(self._get("time-pos", 0.0) or 0.0)

    def duration(self) -> float:
        return float(self._get("duration", 0.0) or 0.0)

    def is_paused(self) -> bool:
        return bool(self._get("pause", True))

    # ------------------------------------------------------------------ audio
    def set_volume(self, percent: float) -> None:
        self._set("volume", max(0.0, min(200.0, percent)))

    def set_mute(self, muted: bool) -> None:
        self._set("mute", muted)

    def set_audio_delay(self, seconds: float) -> None:
        self._set("audio-delay", round(seconds, 3))

    def audio_delay(self) -> float:
        return float(self._get("audio-delay", 0.0))

    def audio_devices(self) -> list[tuple[str, str]]:
        return [(d.get("name", ""), d.get("description", d.get("name", "")))
                for d in self._get("audio-device-list", []) or []]

    def set_audio_device(self, name: str) -> None:
        self._set("audio-device", name or "auto")

    def set_audio_filters(self, eq_gains: list[float] | None, normalize: bool) -> None:
        chain = []
        if eq_gains and any(abs(g) > 0.05 for g in eq_gains):
            bands = ",".join(f"equalizer=f={f}:t=o:w=1:g={g:.1f}"
                             for f, g in zip(EQ_BANDS, eq_gains))
            chain.append(f"lavfi=[{bands}]")
        if normalize:
            chain.append("lavfi=[dynaudnorm=f=250:g=15]")   # gentle live levelling
        self._set("af", ",".join(chain))

    def set_visualizer(self, on: bool) -> None:
        self._visualizer = on
        self._apply_visualizer()

    def _apply_visualizer(self) -> None:
        tracks = self.tracks()
        audio_only = (any(t.type == "audio" for t in tracks)
                      and not any(t.type == "video" for t in tracks))
        want = VISUALIZER if (self._visualizer and audio_only) else ""
        if self._get("lavfi-complex", "") != want:
            self._set("lavfi-complex", want)

    # ------------------------------------------------------------------ tracks / subs
    def tracks(self) -> list[Track]:
        return _tracks(self._get("track-list", []))

    def select_track(self, kind: str, track_id: int | None) -> None:
        prop = {"audio": "aid", "sub": "sid", "video": "vid"}[kind]
        self._set(prop, "no" if track_id is None else track_id)

    def set_secondary_sub(self, track_id: int | None) -> None:
        self._set("secondary-sid", "no" if track_id is None else track_id)

    def add_subtitle(self, path: str) -> None:
        self._mpv.command("sub-add", path, "select")

    def add_audio(self, path: str) -> None:
        self._mpv.command("audio-add", path, "select")

    def set_sub_delay(self, seconds: float) -> None:
        self._set("sub-delay", round(seconds, 3))

    def sub_delay(self) -> float:
        return float(self._get("sub-delay", 0.0))

    def set_sub_visible(self, on: bool) -> None:
        self._set("sub-visibility", on)

    def set_sub_style(self, font: str, scale: float, color: str, outline_color: str,
                      outline: float, position: int) -> None:
        if font:
            self._set("sub-font", font)
        self._set("sub-scale", max(0.1, min(5.0, scale)))
        self._set("sub-color", color)
        self._set("sub-border-color", outline_color)
        self._set("sub-border-size", max(0.0, outline))
        self._set("sub-pos", max(0, min(150, int(position))))

    def set_sub_auto_load(self, on: bool) -> None:
        self._set("sub-auto", "fuzzy" if on else "no")

    # ------------------------------------------------------------------ video
    def set_aspect(self, ratio: str | None) -> None:
        self._set("video-aspect-override", ratio or "no")

    def set_crop(self, ratio: float | None) -> None:
        if not ratio:
            self._set("video-crop", "")
            return
        p = self._get("video-params", {}) or {}
        w, h = int(p.get("w", 0)), int(p.get("h", 0))
        if not w or not h:
            return
        if w / h > ratio:      # too wide: crop the sides
            nw = int(h * ratio) // 2 * 2
            self._set("video-crop", f"{nw}x{h}+{(w - nw) // 2}+0")
        else:                  # too tall: crop top and bottom
            nh = int(w / ratio) // 2 * 2
            self._set("video-crop", f"{w}x{nh}+0+{(h - nh) // 2}")

    def set_zoom(self, zoom: float) -> None:
        self._set("video-zoom", zoom)          # log2 scale: 1 = 2x

    def set_pan(self, x: float, y: float) -> None:
        self._set("video-pan-x", x)
        self._set("video-pan-y", y)

    def set_rotation(self, degrees: int) -> None:
        self._set("video-rotate", degrees % 360)

    def set_flip(self, horizontal: bool, vertical: bool) -> None:
        self._flip = (horizontal, vertical)
        filters = [f for f, on in (("hflip", horizontal), ("vflip", vertical)) if on]
        # CPU filters need frames in system memory: switch to copy-back decoding.
        self._set("hwdec", self._hwdec_value())
        self._set("vf", ",".join(filters))

    def _hwdec_value(self) -> str:
        if self._hwdec == "no":
            return "no"
        return "auto-copy-safe" if any(self._flip) else "auto-safe"

    def set_deinterlace(self, mode: str) -> None:
        if not self._set("deinterlace", mode) and mode == "auto":
            self._set("deinterlace", "no")     # older mpv without "auto"

    def set_video_eq(self, brightness: int, contrast: int, saturation: int, gamma: int,
                     hue: int) -> None:
        for name, v in (("brightness", brightness), ("contrast", contrast),
                        ("saturation", saturation), ("gamma", gamma), ("hue", hue)):
            self._set(name, max(-100, min(100, int(v))))

    def set_hwdec(self, on: bool) -> None:
        self._hwdec = "auto-safe" if on else "no"
        if self._mpv:
            self._set("hwdec", self._hwdec_value())

    def hwdec_in_use(self) -> str:
        return str(self._get("hwdec-current", "no") or "no")

    def set_hdr_mode(self, mode: str) -> None:
        """"tonemap" (map HDR to the display) or "passthrough" (send HDR to an HDR screen)."""
        self._set("target-colorspace-hint", mode == "passthrough")
        self._set("tone-mapping", "auto")

    # Live upscaling: Anime4K GLSL shaders run in mpv's GPU renderer each frame, so a
    # 480p-1080p anime source is redrawn sharp at the window size. Nothing is rendered
    # ahead; the cost is a few milliseconds of GPU time per frame.
    def set_live_upscale(self, on: bool) -> str:
        self._upscale = on
        return self._apply_upscale()

    def _apply_upscale(self) -> str:
        if self._mpv is None:
            return ""
        mode = ""
        if getattr(self, "_upscale", False):
            from flicker.tools import ai
            params = self._get("video-params") or {}
            h = int(params.get("h") or 0) if isinstance(params, dict) else 0
            if h and h < 2160 and ai.available().get("anime4k"):
                try:
                    mode = ai.anime4k_mode(h)
                    shaders = [str(ai.anime4k_shader(mode))]
                except (OSError, ValueError) as e:
                    log.warning("live upscaling unavailable: %s", e)
                    mode, shaders = "", []
            else:
                shaders = []
        else:
            shaders = []
        if shaders != getattr(self, "_shaders", []):
            if self._set("glsl-shaders", shaders):
                self._shaders = shaders
        return mode

    def set_smooth_motion(self, on: bool) -> None:
        """Retime video to the display's refresh rate and blend frames on the GPU, so
        24/30 fps footage pans without judder on 60-240 Hz screens (no frames invented)."""
        self._set("video-sync", "display-resample" if on else "audio")
        self._set("interpolation", bool(on))
        if on:
            self._set("tscale", "oversample")

    def screenshot(self, path: str, subtitles: bool = True) -> None:
        self._mpv.command("screenshot-to-file", path, "subtitles" if subtitles else "video")

    # ------------------------------------------------------------------ chapters / OSD
    def chapters(self) -> list[Chapter]:
        return [Chapter(float(c.get("time", 0)), c.get("title", "") or "")
                for c in self._get("chapter-list", []) or []]

    def set_chapter(self, index: int) -> None:
        self._set("chapter", index)

    def current_chapter(self) -> int:
        return int(self._get("chapter", -1) if self._get("chapter", -1) is not None else -1)

    def show_osd(self, text: str, ms: int = 1500) -> None:
        if self._mpv:
            try:
                self._mpv.command("show-text", text, ms)
            except (mpv.ShutdownError, SystemError):
                pass

    def set_languages(self, audio: str, subs: str) -> None:
        self._set("alang", audio or "")
        self._set("slang", subs or "")

    def versions(self) -> dict[str, str]:
        return {"libmpv": str(self._get("mpv-version", "?")),
                "FFmpeg (playback)": str(self._get("ffmpeg-version", "?"))}

    def set_raw(self, name: str, value: str) -> bool:
        return self._set(name.strip(), value.strip())

    # ------------------------------------------------------------------ mpv callbacks
    def _on_time(self, _name, value) -> None:
        # time-pos fires every frame; only forward changes the seek bar can show.
        if value is None:
            return
        if abs(value - self._last_pos) >= 0.2:
            self._last_pos = value
            self.position_changed.emit(float(value))

    def _on_video_params(self, _name, value) -> None:
        if value:
            self.video_size_changed.emit(int(value.get("dw", 0)), int(value.get("dh", 0)))
            if getattr(self, "_upscale", False):
                self._ui_call.emit(self._apply_upscale)   # pick the mode for this source

    def _on_file_loaded(self, _event) -> None:
        self._apply_visualizer()
        self.file_loaded.emit(self._current)

    def _on_end_file(self, event) -> None:
        data = event.data
        if data is not None and data.reason == mpv.MpvEventEndFile.ERROR:
            log.warning("failed to play %s (mpv error %s)", self._current, data.error)
            self.error.emit(
                "Flicker couldn't play this file. It may be damaged, or not a media file.")

    @staticmethod
    def _on_log(level: str, prefix: str, text: str) -> None:
        log.log(logging.ERROR if level in ("fatal", "error") else logging.WARNING,
                "mpv[%s] %s", prefix, text.rstrip())


def _tracks(raw) -> list[Track]:
    out = []
    for t in raw or []:
        out.append(Track(
            id=int(t.get("id", 0)), type=t.get("type", ""), title=t.get("title", "") or "",
            lang=t.get("lang", "") or "", codec=t.get("codec", "") or "",
            external=bool(t.get("external")), selected=bool(t.get("selected")),
            album_art=bool(t.get("albumart")), channels=int(t.get("demux-channel-count", 0) or 0),
            path=str(t.get("external-filename") or "")))
    return out
