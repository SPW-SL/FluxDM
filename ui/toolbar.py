"""Top action toolbar for FluxDM."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QSizePolicy,
    QStyle,
    QToolBar,
    QToolButton,
    QWidget,
)


class MainToolBar(QToolBar):
    """Minimalist icon+text toolbar matching IDM-inspired workflow."""

    toggle_sidebar_requested = Signal()
    add_url_requested = Signal()
    batch_requested = Signal()
    resume_requested = Signal()
    pause_requested = Signal()
    remove_requested = Signal()
    speed_limit_toggled = Signal(bool)
    clipboard_monitor_toggled = Signal(bool)
    settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Main Toolbar", parent)
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(18, 18))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        style = self.style()

        self.btn_sidebar = self._make_button(
            "☰",
            tooltip="Collapse / Expand Sidebar",
            checkable=False,
        )
        self.btn_sidebar.clicked.connect(self.toggle_sidebar_requested.emit)
        self.addWidget(self.btn_sidebar)

        self.btn_add = self._make_button(
            "+ Add URL",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_FileDialogNewFolder),
            object_name="PrimaryActionBtn",
            tooltip="Add a direct file or video URL (Ctrl+N)",
        )
        self.btn_add.clicked.connect(self.add_url_requested.emit)
        self.addWidget(self.btn_add)

        self.btn_batch = self._make_button(
            "Batch",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_FileDialogListView),
            tooltip="Add multiple URLs or import a .txt list",
        )
        self.btn_batch.clicked.connect(self.batch_requested.emit)
        self.addWidget(self.btn_batch)

        self.addSeparator()

        self.btn_resume = self._make_button(
            "Resume",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay),
            tooltip="Resume selected (or all paused) downloads",
        )
        self.btn_resume.clicked.connect(self.resume_requested.emit)
        self.addWidget(self.btn_resume)

        self.btn_pause = self._make_button(
            "Pause",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_MediaPause),
            tooltip="Pause selected (or all active) downloads",
        )
        self.btn_pause.clicked.connect(self.pause_requested.emit)
        self.addWidget(self.btn_pause)

        self.btn_remove = self._make_button(
            "Stop/Remove",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_TrashIcon),
            tooltip="Stop and remove selected downloads",
        )
        self.btn_remove.clicked.connect(self.remove_requested.emit)
        self.addWidget(self.btn_remove)

        self.addSeparator()

        self.btn_speed_limit = self._make_button(
            "Speed Limit",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_ArrowDown),
            checkable=True,
            tooltip="Toggle global bandwidth speed limiter",
        )
        self.btn_speed_limit.toggled.connect(self.speed_limit_toggled.emit)
        self.addWidget(self.btn_speed_limit)

        self.btn_clipboard = self._make_button(
            "Clipboard Monitor",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_FileLinkIcon),
            checkable=True,
            tooltip="Watch clipboard for copied download URLs",
        )
        self.btn_clipboard.toggled.connect(self.clipboard_monitor_toggled.emit)
        self.addWidget(self.btn_clipboard)

        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addWidget(spacer)

        self.btn_settings = self._make_button(
            "Settings",
            icon=style.standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
            tooltip="Configure preferences, scheduler, categories, and engines",
        )
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        self.addWidget(self.btn_settings)

    def _make_button(
        self,
        text: str,
        *,
        icon: object | None = None,
        checkable: bool = False,
        object_name: str = "",
        tooltip: str = "",
    ) -> QToolButton:
        btn = QToolButton(self)
        btn.setText(text)
        if icon is not None:
            btn.setIcon(icon)  # type: ignore[arg-type]
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setCheckable(checkable)
        if object_name:
            btn.setObjectName(object_name)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn
