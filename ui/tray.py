"""System tray icon, live transfer speed tooltip, and native OS desktop notifications."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QStyle,
    QSystemTrayIcon,
    QWidget,
)

from ui.table_model import format_speed
from utils.paths import get_asset_path


class TrayController(QObject):
    """Wraps QSystemTrayIcon safely with graceful fallback on headless displays."""

    show_window_requested = Signal()
    resume_all_requested = Signal()
    pause_all_requested = Signal()
    check_updates_requested = Signal()
    about_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent_window: QWidget) -> None:
        super().__init__(parent_window)
        self._window = parent_window
        self._tray: QSystemTrayIcon | None = None

        if QSystemTrayIcon.isSystemTrayAvailable():
            icon_file = get_asset_path("fluxdm.png")
            icon = (
                QIcon(str(icon_file))
                if icon_file is not None
                else QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown)
            )
            tray = QSystemTrayIcon(icon, parent_window)
            tray.setToolTip("FluxDM — Idle")

            menu = QMenu(parent_window)
            act_show = menu.addAction("Show / Restore FluxDM")
            act_show.triggered.connect(self.show_window_requested.emit)
            menu.addSeparator()

            act_resume = menu.addAction("Resume All")
            act_resume.triggered.connect(self.resume_all_requested.emit)

            act_pause = menu.addAction("Pause All")
            act_pause.triggered.connect(self.pause_all_requested.emit)
            menu.addSeparator()

            act_updates = menu.addAction("Check for Updates...")
            act_updates.triggered.connect(self.check_updates_requested.emit)

            act_about = menu.addAction("About FluxDM")
            act_about.triggered.connect(self.about_requested.emit)
            menu.addSeparator()

            act_quit = menu.addAction("Quit FluxDM")
            act_quit.triggered.connect(self.quit_requested.emit)

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_activated)
            tray.show()
            self._tray = tray

    @property
    def is_available(self) -> bool:
        return self._tray is not None and self._tray.isVisible()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            self.show_window_requested.emit()

    def update_transfer_speed(self, total_speed_bps: float, active_count: int) -> None:
        if self._tray is None:
            return
        if active_count > 0:
            self._tray.setToolTip(
                f"FluxDM — {format_speed(total_speed_bps)} ({active_count} active)"
            )
        else:
            self._tray.setToolTip("FluxDM — Idle")

    def notify(self, title: str, message: str) -> None:
        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            self._tray.showMessage(
                title,
                message,
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def hide(self) -> None:
        if self._tray is not None:
            self._tray.hide()
