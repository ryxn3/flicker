"""Flicker Tools: local conversion, compression and metadata tools (no Qt, no network).

Everything here is UI-agnostic so the CLI, the right-click helper and the player all
share one implementation.
"""

# CLI sub-commands; kept here so the player can check argv without importing the tools.
# Photo-only commands (resize, remove-location, slideshow) moved to ``shutter cli``.
COMMANDS = ("convert", "compress", "strip-metadata", "info", "frames",
            "formats", "encoders", "tag", "trim", "rotate", "normalize", "merge", "thumbs",
            "rename", "upscale", "motion-blur")
