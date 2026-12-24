"""Theme Manager: detects OS dark/light preference and applies Fluent QSS stylesheets."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

THEMES_DIR = Path(__file__).resolve().parent


def _resolve_qss_path(filename: str) -> Path:
    direct = THEMES_DIR / filename
    if direct.is_file():
        return direct
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "ui" / "themes" / filename
        if bundled.is_file():
            return bundled
    return direct


def detect_system_theme() -> str:
    """Detect whether the host OS prefers 'dark' or 'light' theme."""
    hints = QGuiApplication.styleHints()
    if hasattr(hints, "colorScheme"):
        scheme = hints.colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
        if scheme == Qt.ColorScheme.Light:
            return "light"

    palette = QGuiApplication.palette()
    bg_lightness = palette.color(QPalette.ColorRole.Window).lightness()
    return "dark" if bg_lightness < 128 else "light"


class ThemeManager:
    """Loads and switches between System, Dark, and Light QSS themes."""

    def __init__(self) -> None:
        self._current_mode = "system"
        self._effective_theme = "dark"

    @property
    def current_mode(self) -> str:
        return self._current_mode

    @property
    def is_dark(self) -> bool:
        return self._effective_theme == "dark"

    def load_stylesheet(self, theme_mode: str = "system") -> str:
        mode = (theme_mode or "system").strip().lower()
        if mode not in {"system", "dark", "light"}:
            mode = "system"
        self._current_mode = mode
        effective = detect_system_theme() if mode == "system" else mode
        self._effective_theme = effective

        qss_file = _resolve_qss_path("dark.qss" if effective == "dark" else "light.qss")
        if qss_file.is_file():
            return qss_file.read_text(encoding="utf-8")
        return ""

    def apply(self, app_or_widget: QApplication, theme_mode: str = "system") -> str:
        """Apply the resolved QSS stylesheet to the QApplication and return effective theme."""
        stylesheet = self.load_stylesheet(theme_mode)
        app_or_widget.setStyleSheet(stylesheet)
        return self._effective_theme
