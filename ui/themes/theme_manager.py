"""Theme Manager: syncs QPalette + QSS + HiDPI control glyphs for Dark and Light themes."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ui.icons import draw_glyph
from utils.paths import get_cache_dir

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


def _ensure_qss_control_icons() -> Path:
    """Materialize crisp 2x HiDPI PNG chevrons & checkmarks for QSS url(...) subcontrols."""
    icons_dir = get_cache_dir(ensure_exists=True) / "qss_icons_v22"
    icons_dir.mkdir(parents=True, exist_ok=True)

    specs: tuple[tuple[str, str, str, int, float], ...] = (
        ("chevron_down_dark.png", "chevron_down", "#94A3B8", 24, 2.5),
        ("chevron_down_dark_disabled.png", "chevron_down", "#475569", 24, 2.4),
        ("chevron_up_dark.png", "chevron_up", "#94A3B8", 20, 2.4),
        ("chevron_down_spin_dark.png", "chevron_down", "#94A3B8", 20, 2.4),
        ("chevron_down_light.png", "chevron_down", "#475569", 24, 2.5),
        ("chevron_down_light_disabled.png", "chevron_down", "#94A3B8", 24, 2.4),
        ("chevron_up_light.png", "chevron_up", "#475569", 20, 2.4),
        ("chevron_down_spin_light.png", "chevron_down", "#475569", 20, 2.4),
        ("check_white.png", "check", "#FFFFFF", 24, 3.0),
    )

    for filename, glyph_name, color_hex, px_size, stroke in specs:
        out_path = icons_dir / filename
        if out_path.is_file() and out_path.stat().st_size > 0:
            continue
        px = QPixmap(px_size, px_size)
        px.fill(Qt.GlobalColor.transparent)
        painter = QPainter(px)
        draw_glyph(
            painter,
            glyph_name,
            QRectF(1.0, 1.0, float(px_size - 2), float(px_size - 2)),
            color_hex,
            stroke=stroke,
        )
        painter.end()
        px.save(str(out_path), "PNG")

    return icons_dir


def style_button(button: QWidget | None, object_name: str = "AccentButton") -> None:
    """Assign QSS objectName and immediately re-polish widget style."""
    if button is None:
        return
    button.setObjectName(object_name)
    st = button.style()
    if st is not None:
        st.unpolish(button)
        st.polish(button)
    button.updateGeometry()
    button.update()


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
            raw_qss = qss_file.read_text(encoding="utf-8")
            icons_posix = _ensure_qss_control_icons().as_posix()
            return raw_qss.replace("{{QSS_ICONS}}", icons_posix)
        return ""

    def apply(self, app_or_widget: QApplication, theme_mode: str = "system") -> str:
        """Apply calibrated QPalette and QSS stylesheet to the QApplication."""
        stylesheet = self.load_stylesheet(theme_mode)
        app_or_widget.setPalette(build_theme_palette(self._effective_theme))
        app_or_widget.setStyleSheet(stylesheet)
        return self._effective_theme
