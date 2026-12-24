"""Theme Manager: syncs QPalette + QSS for Midnight Obsidian (Dark) and Alabaster Porcelain (Light)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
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


def build_theme_palette(effective_theme: str) -> QPalette:
    """Build a calibrated QPalette so custom QPainter delegates match QSS surfaces 100%."""
    pal = QPalette()
    if effective_theme == "dark":
        pal.setColor(QPalette.ColorRole.Window, QColor("#0B0F19"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#E2E8F0"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#131C2E"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#E2E8F0"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#182235"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#E2E8F0"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#4F46E5"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#64748B"))
    else:
        pal.setColor(QPalette.ColorRole.Window, QColor("#EEF2F6"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#0F172A"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#F8FAFC"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#0F172A"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#0F172A"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#4F46E5"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#94A3B8"))
    return pal


_ACTIVE_THEME_IS_DARK: bool = True


def is_dark_theme_active() -> bool:
    """Return True when the active application theme is Dark ('Midnight Obsidian')."""
    return _ACTIVE_THEME_IS_DARK


class ThemeManager:
    """Loads and switches between System, Midnight Obsidian (Dark), and Alabaster (Light)."""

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
        global _ACTIVE_THEME_IS_DARK
        mode = (theme_mode or "system").strip().lower()
        if mode not in {"system", "dark", "light"}:
            mode = "system"
        self._current_mode = mode
        effective = detect_system_theme() if mode == "system" else mode
        self._effective_theme = effective
        _ACTIVE_THEME_IS_DARK = effective == "dark"

        qss_file = _resolve_qss_path("dark.qss" if effective == "dark" else "light.qss")
        if qss_file.is_file():
            return qss_file.read_text(encoding="utf-8")
        return ""

    def apply(self, app_or_widget: QApplication, theme_mode: str = "system") -> str:
        """Apply calibrated QPalette and QSS stylesheet to the QApplication."""
        stylesheet = self.load_stylesheet(theme_mode)
        app_or_widget.setPalette(build_theme_palette(self._effective_theme))
        app_or_widget.setStyleSheet(stylesheet)
        return self._effective_theme
