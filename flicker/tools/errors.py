"""Turn raw FFmpeg output into short, human-readable reasons."""
from __future__ import annotations

import re


class ToolError(Exception):
    """A failure with a friendly message (``str(e)``) and optional raw ``details``."""

    def __init__(self, message: str, details: str = "") -> None:
        super().__init__(message)
        self.details = details


# (pattern in ffmpeg stderr, friendly message); first match wins, so order matters.
_RULES: list[tuple[str, str]] = [
    (r"No space left on device", "The disk is full."),
    (r"Permission denied|Access is denied",
     "Flicker isn't allowed to write there. Pick another output folder."),
    (r"No such file or directory", "The file doesn't exist (it may have been moved or deleted)."),
    (r"Invalid data found when processing input|moov atom not found|EBML header parsing failed",
     "The file is damaged or isn't a media file."),
    (r"(?i)nvenc|nvcuda|cuda|_qsv|MFX|_amf|AMF|videotoolbox",
     "The hardware encoder failed."),
    (r"Unknown encoder|Encoder not found|encoder .* not found",
     "This FFmpeg build doesn't include the needed encoder."),
    (r"Could not find tag for codec|codec not currently supported in container|"
     r"Only .* supported|does not support|not supported by",
     "The chosen format can't hold one of the streams in this file."),
    (r"Discarding|Output file is empty|Output file #0 does not contain any stream",
     "There was nothing to convert (no matching audio or video streams)."),
]


def friendly_error(stderr: str) -> str:
    for pattern, message in _RULES:
        if re.search(pattern, stderr):
            return message
    return "The conversion failed. Open Details to see FFmpeg's output."


def is_hw_failure(stderr: str) -> bool:
    return friendly_error(stderr) == "The hardware encoder failed."
