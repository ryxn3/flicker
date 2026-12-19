"""Playback engine layer. The UI only ever talks to :class:`PlayerBackend`."""
from flicker.engine.base import PlayerBackend


def create_backend() -> PlayerBackend:
    """Create the default backend. Imported lazily so libmpv loads after the window shows."""
    from flicker.engine.mpv_backend import MpvBackend
    return MpvBackend()


__all__ = ["PlayerBackend", "create_backend"]
