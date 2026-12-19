"""Reel - a timeline video editor (Flicker's sister app for editing).

Reel is a non-linear editor: a media pool, a source viewer, a timeline (program)
viewer, an inspector and a multi-track timeline. It shares Flicker's conversion engine
(``flicker.tools``: FFmpeg, GPU encoders, the job queue), playback engine (libmpv) and
themes. Exports are a single FFmpeg filtergraph built from the timeline.
"""

__version__ = "0.1.0"
APP_NAME = "Reel"
