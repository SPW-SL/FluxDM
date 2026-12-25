"""About FluxDM Window showing software version, developer, architecture, license, and links."""

from __future__ import annotations

import platform
import sys

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.version import (
    APP_DEVELOPER,
    APP_DEVELOPER_URL,
    APP_LICENSE,
    APP_NAME,
    APP_TAGLINE,
    GITHUB_ISSUES_URL,
    GITHUB_REPO_URL,
    __version__,
)
from ui.icons import brand_logo_pixmap
from ui.themes.theme_manager import style_button


class AboutDialog(QDialog):
    """Clean modern About modal displaying version, developer, tech stack, and quick actions."""

    check_updates_requested = Signal()

    def __init__(self, *, bridge_port: int = 16888, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bridge_port = bridge_port
        self.setWindowTitle(f"About {APP_NAME}")
        self.setMinimumWidth(600)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        # Hero Brand Header
        hero = QHBoxLayout()
        hero.setSpacing(14)

        logo_lbl = QLabel(self)
        logo_lbl.setPixmap(brand_logo_pixmap(54))
        logo_lbl.setFixedSize(56, 56)
        hero.addWidget(logo_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)

        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        lbl_name = QLabel(APP_NAME, self)
        lbl_name.setStyleSheet("font-size: 20px; font-weight: 800;")
        name_row.addWidget(lbl_name)

        lbl_ver_pill = QLabel(f"v{__version__}", self)
        lbl_ver_pill.setObjectName("DrawerEngineChip")
        lbl_ver_pill.setFixedHeight(24)
        name_row.addWidget(lbl_ver_pill)
        name_row.addStretch(1)
        title_col.addLayout(name_row)

        lbl_tagline = QLabel(APP_TAGLINE, self)
        lbl_tagline.setWordWrap(True)
        lbl_tagline.setObjectName("DrawerMetaLabel")
        title_col.addWidget(lbl_tagline)

        hero.addLayout(title_col, 1)
        root.addLayout(hero)

        # Software & Developer Information Card
        info_box = QGroupBox("Software && Developer Information", self)
        form = QFormLayout(info_box)
        form.setContentsMargins(14, 16, 14, 14)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)

        os_summary = f"{platform.system()} {platform.release()} ({platform.machine()})"
        runtime_summary = f"Python {sys.version.split()[0]}  ·  PySide6 (Qt) {pyside_version}"

        self._sys_info_text = (
            f"{APP_NAME} v{__version__}\n"
            f"Developer: {APP_DEVELOPER} ({APP_DEVELOPER_URL})\n"
            f"Repository: {GITHUB_REPO_URL}\n"
            f"License: {APP_LICENSE}\n"
            f"OS: {os_summary}\n"
            f"Runtime: {runtime_summary}\n"
            f"Browser Bridge: 127.0.0.1:{bridge_port}"
        )

        form.addRow("Version:", QLabel(f"{__version__} (64-bit Cross-Platform Release)", info_box))

        dev_lbl = QLabel(
            f'<a href="{APP_DEVELOPER_URL}" style="color: #818cf8; text-decoration: none; font-weight: 700;">'
            f"{APP_DEVELOPER}</a>  ·  Open-Source Maintainer",
            info_box,
        )
        dev_lbl.setOpenExternalLinks(True)
        form.addRow("Developer:", dev_lbl)

        form.addRow("License:", QLabel(f"{APP_LICENSE} (Free & Open Source)", info_box))
        form.addRow(
            "Engines:",
            QLabel("aria2c RPC (HTTP + BitTorrent/Magnet) · yt-dlp · FFmpeg", info_box),
        )
        form.addRow("Platform:", QLabel(os_summary, info_box))
        form.addRow("Runtime:", QLabel(runtime_summary, info_box))

        repo_lbl = QLabel(
            f'<a href="{GITHUB_REPO_URL}" style="color: #38bdf8; text-decoration: none;">{GITHUB_REPO_URL}</a>',
            info_box,
        )
        repo_lbl.setOpenExternalLinks(True)
        form.addRow("GitHub:", repo_lbl)

        root.addWidget(info_box)

        # Action Row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_check_updates = QPushButton("Check Updates", self)
        style_button(self.btn_check_updates, "AccentButton")
        self.btn_check_updates.clicked.connect(self._on_check_updates)
        btn_row.addWidget(self.btn_check_updates)

        self.btn_github = QPushButton("GitHub", self)
        self.btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL))
        )
        btn_row.addWidget(self.btn_github)

        self.btn_issues = QPushButton("Report Issue", self)
        self.btn_issues.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL))
        )
        btn_row.addWidget(self.btn_issues)

        self.btn_copy_info = QPushButton("Copy Info", self)
        self.btn_copy_info.clicked.connect(self._copy_info)
        btn_row.addWidget(self.btn_copy_info)

        btn_row.addStretch(1)

        btn_close = QPushButton("Close", self)
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)

        root.addLayout(btn_row)

    def _copy_info(self) -> None:
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self._sys_info_text)
        self.btn_copy_info.setText("Copied!")

    def _on_check_updates(self) -> None:
        self.check_updates_requested.emit()
        self.accept()
