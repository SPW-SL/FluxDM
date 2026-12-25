"""Modern unified command header bar with HiDPI vector icons, live search, and theme switcher."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QWidget,
)

from ui.icons import brand_logo_pixmap, vector_icon
from ui.themes.theme_manager import style_button


class MainToolBar(QToolBar):
    """Unified header command bar with brand mark, capsule actions, instant search, and theme toggle."""

    toggle_sidebar_requested = Signal()
    add_url_requested = Signal()
    batch_requested = Signal()
    resume_requested = Signal()
    pause_requested = Signal()
    remove_requested = Signal()
    speed_limit_toggled = Signal(bool)
    clipboard_monitor_toggled = Signal(bool)
    search_text_changed = Signal(str)
    theme_cycle_requested = Signal()
    update_requested = Signal()
    settings_requested = Signal()
    about_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Main Toolbar", parent)
        self.setObjectName("HeaderToolBar")
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(17, 17))
        self._has_update_badge = False
        self._is_dark = True

        container = QWidget(self)
        row = QHBoxLayout(container)
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(6)

        # Sidebar toggle + Brand mark
        self.btn_sidebar = self._make_button(
            "",
            tooltip="Collapse / Expand Navigation Rail",
            icon_only=True,
        )
        self.btn_sidebar.setFixedSize(32, 32)
        self.btn_sidebar.clicked.connect(self.toggle_sidebar_requested.emit)
        row.addWidget(self.btn_sidebar)

        brand_wrap = QWidget(container)
        brand_layout = QHBoxLayout(brand_wrap)
        brand_layout.setContentsMargins(2, 0, 8, 0)
        brand_layout.setSpacing(7)

        self.lbl_logo = QLabel(brand_wrap)
        self.lbl_logo.setPixmap(brand_logo_pixmap(26))
        self.lbl_logo.setFixedSize(26, 26)
        brand_layout.addWidget(self.lbl_logo)

        self.lbl_brand = QLabel("FluxDM", brand_wrap)
        self.lbl_brand.setObjectName("BrandWordmark")
        brand_layout.addWidget(self.lbl_brand)
        row.addWidget(brand_wrap)

        # Primary creation actions
        self.btn_add = self._make_button(
            "New Download",
            object_name="PrimaryActionBtn",
            tooltip="Add a direct file, video stream, magnet link, or .torrent (Ctrl+N)",
        )
        self.btn_add.clicked.connect(self.add_url_requested.emit)
        row.addWidget(self.btn_add)

        self.btn_batch = self._make_button(
            "Batch",
            tooltip="Queue multiple URLs / magnet links or import a .txt list",
        )
        self.btn_batch.clicked.connect(self.batch_requested.emit)
        row.addWidget(self.btn_batch)

        row.addWidget(self._make_divider(container))

        # Queue playback controls
        self.btn_resume = self._make_button(
            "Resume",
            tooltip="Resume selected (or all paused) downloads",
        )
        self.btn_resume.clicked.connect(self.resume_requested.emit)
        row.addWidget(self.btn_resume)

        self.btn_pause = self._make_button(
            "Pause",
            tooltip="Pause selected (or all active) downloads",
        )
        self.btn_pause.clicked.connect(self.pause_requested.emit)
        row.addWidget(self.btn_pause)

        self.btn_remove = self._make_button(
            "Remove",
            object_name="DangerHoverBtn",
            tooltip="Remove selected download tasks or files (Del)",
        )
        self.btn_remove.clicked.connect(self.remove_requested.emit)
        row.addWidget(self.btn_remove)

        row.addWidget(self._make_divider(container))

        # Feature pill toggles
        self.btn_speed_limit = self._make_button(
            "Speed Cap",
            checkable=True,
            tooltip="Toggle global bandwidth speed limiter",
        )
        self.btn_speed_limit.toggled.connect(self.speed_limit_toggled.emit)
        row.addWidget(self.btn_speed_limit)

        self.btn_clipboard = self._make_button(
            "Clipboard",
            checkable=True,
            tooltip="Monitor clipboard for copied HTTP/HTTPS & magnet links",
        )
        self.btn_clipboard.toggled.connect(self.clipboard_monitor_toggled.emit)
        row.addWidget(self.btn_clipboard)

        spacer = QWidget(container)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(spacer, 1)

        # Instant Live Search pill input
        self.search_edit = QLineEdit(container)
        self.search_edit.setObjectName("HeaderSearchInput")
        self.search_edit.setPlaceholderText("Search files, torrents, categories... (Ctrl+F)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(200)
        self.search_edit.setMaximumWidth(270)
        self.search_edit.textChanged.connect(self.search_text_changed.emit)
        row.addWidget(self.search_edit)

        # Software Update button
        self.btn_update = self._make_button(
            "Update",
            tooltip="Check for FluxDM Software Updates from GitHub",
        )
        self.btn_update.clicked.connect(self.update_requested.emit)
        row.addWidget(self.btn_update)

        # Quick Theme Switcher button
        self.btn_theme = self._make_button(
            "",
            tooltip="Switch Dark / Light theme",
            icon_only=True,
        )
        self.btn_theme.setFixedSize(34, 34)
        self.btn_theme.clicked.connect(self.theme_cycle_requested.emit)
        row.addWidget(self.btn_theme)

        # Settings button
        self.btn_settings = self._make_button(
            "Settings",
            tooltip="Configure preferences, media cookies, scheduler, and engines",
        )
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        row.addWidget(self.btn_settings)

        # About button
        self.btn_about = self._make_button(
            "",
            tooltip="About FluxDM — Version, Developer & License (F1)",
            icon_only=True,
        )
        self.btn_about.setFixedSize(34, 34)
        self.btn_about.clicked.connect(self.about_requested.emit)
        row.addWidget(self.btn_about)

        self.addWidget(container)
        self._search_action = None
        self.refresh_icons(is_dark=True)

    @staticmethod
    def _make_divider(parent: QWidget) -> QFrame:
        line = QFrame(parent)
        line.setObjectName("ToolbarDivider")
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFixedWidth(1)
        line.setFixedHeight(22)
        return line

    def _make_button(
        self,
        text: str,
        *,
        checkable: bool = False,
        object_name: str = "",
        tooltip: str = "",
        icon_only: bool = False,
    ) -> QToolButton:
        btn = QToolButton(self)
        btn.setText(text)
        btn.setIconSize(QSize(16, 16))
        btn.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if icon_only
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        btn.setCheckable(checkable)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if object_name:
            btn.setObjectName(object_name)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def set_update_available(self, latest_version: str | None) -> None:
        """Highlight the header Update pill when a newer GitHub release is available."""
        if latest_version:
            self._has_update_badge = True
            self.btn_update.setText(f"Update v{latest_version}")
            self.btn_update.setToolTip(f"FluxDM v{latest_version} is ready to install!")
            style_button(self.btn_update, "UpdateBadgeBtn")
        else:
            self._has_update_badge = False
            self.btn_update.setText("Update")
            style_button(self.btn_update, "")
        self.refresh_icons(is_dark=self._is_dark)

    def refresh_icons(self, *, is_dark: bool) -> None:
        """Re-tint all vector toolbar glyphs to match active Dark or Light surface palette."""
        self._is_dark = is_dark
        fg = "#CBD5E1" if is_dark else "#334155"
        muted = "#64748B"

        self.btn_sidebar.setIcon(vector_icon("sidebar", fg, 17))
        self.btn_add.setIcon(vector_icon("plus", "#FFFFFF", 16))
        self.btn_batch.setIcon(vector_icon("layers", fg, 16))
        self.btn_resume.setIcon(vector_icon("play", "#34D399" if is_dark else "#059669", 16))
        self.btn_pause.setIcon(vector_icon("pause", "#FBBF24" if is_dark else "#D97706", 16))
        self.btn_remove.setIcon(vector_icon("trash", "#FB7185" if is_dark else "#E11D48", 16))
        self.btn_speed_limit.setIcon(vector_icon("gauge", fg, 16))
        self.btn_clipboard.setIcon(vector_icon("clipboard", fg, 16))

        upd_color = ("#34D399" if is_dark else "#065F46") if self._has_update_badge else ("#38BDF8" if is_dark else "#0284C7")
        self.btn_update.setIcon(vector_icon("update", upd_color, 16))

        self.btn_theme.setIcon(
            vector_icon("sun" if is_dark else "moon", "#FBBF24" if is_dark else "#4F46E5", 17)
        )
        self.btn_settings.setIcon(vector_icon("settings", fg, 16))
        self.btn_about.setIcon(vector_icon("info", fg, 17))

        if self._search_action is not None:
            self.search_edit.removeAction(self._search_action)
        self._search_action = self.search_edit.addAction(
            vector_icon("search", muted, 15),
            QLineEdit.ActionPosition.LeadingPosition,
        )
