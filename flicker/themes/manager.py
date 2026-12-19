"""Applies themes to the running app and follows the system light/dark mode."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle

from flicker import themes
from flicker.themes import icons

log = logging.getLogger(__name__)


class FlickerStyle(QProxyStyle):
    """Fusion, minus always-underlined menu shortcuts (Windows only shows those
    when Alt is held, and they look noisy otherwise)."""

    def __init__(self) -> None:
        super().__init__("Fusion")

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return 0
        return super().styleHint(hint, option, widget, returnData)


class ThemeManager(QObject):
    changed = Signal(object)           # Theme

    def __init__(self) -> None:
        super().__init__()
        self.registered: dict[str, str] = {}     # plugin themes: id -> TOML text
        self.themes: dict[str, themes.Theme] = {}
        self.problems: list[str] = []
        self.current: themes.Theme | None = None
        self._icon_cache: dict[str, QIcon] = {}
        self._follow = False
        self._pair = (themes.DEFAULT_LIGHT, themes.DEFAULT_THEME)
        self.reload()
        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda _s: self._system_changed())

    # ------------------------------------------------------------------ catalogue
    def reload(self) -> None:
        self.themes, self.problems = themes.discover(registered=self.registered)
        if self.current and self.current.id in self.themes:
            self.current = self.themes[self.current.id]

    def register(self, theme_id: str, toml_text: str, folder: str | None = None) -> None:
        """Add a theme from code (used by plugins). ``folder`` holds its icons/QSS."""
        self.registered[theme_id] = (toml_text, folder)
        self.reload()
        from flicker.settings import settings
        if settings().get("ui.theme") == theme_id and (not self.current
                                                      or self.current.id != theme_id):
            self.apply(theme_id)        # the saved choice was a plugin theme: use it now

    def get(self, theme_id: str) -> themes.Theme:
        return self.themes.get(theme_id) or self.themes[themes.DEFAULT_THEME]

    # ------------------------------------------------------------------ applying
    @staticmethod
    def system_is_dark() -> bool:
        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorScheme"):
            return hints.colorScheme() == Qt.ColorScheme.Dark
        return True

    def configure(self, theme_id: str, follow_system: bool, light_id: str, dark_id: str) -> None:
        """Apply settings: either a fixed theme, or a light/dark pair following Windows."""
        self._follow = follow_system
        self._pair = (light_id or themes.DEFAULT_LIGHT, dark_id or themes.DEFAULT_THEME)
        if follow_system:
            self.apply(self._pair[1] if self.system_is_dark() else self._pair[0])
        else:
            self.apply(theme_id)

    def _system_changed(self) -> None:
        if self._follow:
            self.apply(self._pair[1] if self.system_is_dark() else self._pair[0])

    def apply(self, theme_id: str) -> themes.Theme:
        t = self.get(theme_id)
        app = QApplication.instance()
        if app is None:
            return t
        if not isinstance(app.style(), FlickerStyle):
            app.setStyle(FlickerStyle())   # consistent look everywhere; the palette colours it
        app.setPalette(themes.palette(t))
        try:
            qss = themes.stylesheet(t)
        except OSError as e:
            log.warning("theme %s stylesheet: %s", t.id, e)
            qss = ""
        app.setStyleSheet(qss)
        self.current = t
        self._icon_cache.clear()
        self.changed.emit(t)
        return t

    def icon(self, icon_id: str) -> QIcon:
        """Icon in the current theme's set and colour (cached)."""
        if icon_id in self._icon_cache:
            return self._icon_cache[icon_id]
        t = self.current or self.get(themes.DEFAULT_THEME)
        ic = t.data["icons"]
        color = ic.get("color") or t.color("text")
        icon = icons.qicon(icon_id, color, t.color("text_muted"), ic.get("set", "rounded"),
                           t.folder, int(ic.get("size", 20)))
        self._icon_cache[icon_id] = icon
        return icon


_manager: ThemeManager | None = None


def manager() -> ThemeManager:
    global _manager
    if _manager is None:
        _manager = ThemeManager()
    return _manager


def apply_from_settings() -> ThemeManager:
    """Apply the theme chosen in settings (call once a QApplication exists)."""
    from flicker.settings import settings
    c = settings()
    m = manager()
    m.configure(c.get("ui.theme", themes.DEFAULT_THEME), bool(c.get("ui.theme_follow_system")),
                c.get("ui.theme_light", themes.DEFAULT_LIGHT),
                c.get("ui.theme_dark", themes.DEFAULT_THEME))
    return m
