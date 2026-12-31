"""In-App Software Updater Dialog: checks GitHub Releases, verifies SHA-256, and self-updates."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.updater import UpdateCheckResult, apply_in_place_update
from core.version import APP_NAME, GITHUB_RELEASES_URL, __version__
from ui.icons import brand_logo_pixmap
from ui.table_model import format_bytes
from ui.themes.theme_manager import style_button
from ui.workers import UpdateCheckWorker, UpdateDownloadWorker, track_background_worker

MODE_DESCRIPTIONS: dict[str, str] = {
    "win_installer": "Windows Installed App (Silent In-Place Upgrade — no Setup wizard required)",
    "win_portable_exe": "Windows Portable Executable (Automatic In-Place Swap & Restart)",
    "linux_appimage": "Linux AppImage (Atomic In-Place Replacement & Restart)",
    "linux_tarball": "Linux Bundle (Automatic In-Place Extraction & Restart)",
    "git_source": "Git Source Checkout (Fast-Forward git pull)",
    "python_source": "Python Environment (Downloads Verified Release Package)",
}


class UpdateDialog(QDialog):
    """Modal window to check for FluxDM updates on GitHub and upgrade automatically in-place."""

    def __init__(
        self,
        *,
        initial_result: UpdateCheckResult | None = None,
        on_quit_for_update: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._check_result: UpdateCheckResult | None = initial_result
        self._on_quit_for_update = on_quit_for_update
        self._check_worker: UpdateCheckWorker | None = None
        self._dl_worker: UpdateDownloadWorker | None = None

        self.setWindowTitle(f"{APP_NAME} Software Update")
        self.setMinimumSize(590, 440)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel(self)
        logo.setPixmap(brand_logo_pixmap(42))
        logo.setFixedSize(44, 44)
        header.addWidget(logo)

        h_text = QVBoxLayout()
        h_text.setSpacing(2)
        self.lbl_headline = QLabel("Checking GitHub Releases for updates...", self)
        self.lbl_headline.setStyleSheet("font-size: 16px; font-weight: 800;")
        h_text.addWidget(self.lbl_headline)

        self.lbl_versions = QLabel(f"Installed Version: v{__version__}", self)
        self.lbl_versions.setObjectName("DrawerMetaLabel")
        h_text.addWidget(self.lbl_versions)
        header.addLayout(h_text, 1)

        self.lbl_badge = QLabel("CHECKING", self)
        self.lbl_badge.setObjectName("DrawerEngineChip")
        self.lbl_badge.setFixedHeight(24)
        self.lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.lbl_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        # Package & Delivery Mode Info
        self.lbl_package_info = QLabel("", self)
        self.lbl_package_info.setWordWrap(True)
        self.lbl_package_info.setObjectName("DrawerMetaLabel")
        root.addWidget(self.lbl_package_info)

        # Release Notes Card
        notes_box = QGroupBox("Release Notes && Changelog", self)
        notes_layout = QVBoxLayout(notes_box)
        notes_layout.setContentsMargins(12, 14, 12, 12)
        self.text_notes = QPlainTextEdit(notes_box)
        self.text_notes.setReadOnly(True)
        self.text_notes.setPlaceholderText("Release notes will appear here after checking GitHub...")
        notes_layout.addWidget(self.text_notes)
        root.addWidget(notes_box, 1)

        # Progress bar (shown during download & SHA-256 verification)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.hide()
        root.addWidget(self.progress)

        self.lbl_status = QLabel("", self)
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        # Footer Buttons
        btns = QHBoxLayout()
        btns.setSpacing(8)

        self.btn_install = QPushButton("Update && Restart", self)
        style_button(self.btn_install, "AccentButton")
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self._start_update_download)
        btns.addWidget(self.btn_install)

        self.btn_check_again = QPushButton("Check Again", self)
        self.btn_check_again.clicked.connect(self.start_update_check)
        btns.addWidget(self.btn_check_again)

        self.btn_open_github = QPushButton("View on GitHub", self)
        self.btn_open_github.clicked.connect(self._open_release_url)
        btns.addWidget(self.btn_open_github)

        btns.addStretch(1)

        self.btn_close = QPushButton("Close", self)
        self.btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

        if initial_result is not None:
            self._populate_result(initial_result)
        else:
            self.start_update_check()

    def start_update_check(self) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        if self._dl_worker is not None and self._dl_worker.isRunning():
            return

        self.btn_check_again.setEnabled(False)
        self.btn_install.setEnabled(False)
        self.lbl_headline.setText("Checking GitHub Releases for updates...")
        self.lbl_badge.setText("CHECKING")
        self.lbl_status.setText("Querying github.com/SPW-SL/FluxDM/releases/latest...")

        worker = UpdateCheckWorker(None)
        track_background_worker(worker)
        worker.check_finished.connect(self._on_check_finished)
        worker.check_failed.connect(self._on_check_failed)
        self._check_worker = worker
        worker.start()

    def _on_check_finished(self, result: object) -> None:
        self.btn_check_again.setEnabled(True)
        if isinstance(result, UpdateCheckResult):
            self._populate_result(result)

    def _on_check_failed(self, err_msg: str) -> None:
        self.btn_check_again.setEnabled(True)
        self.lbl_headline.setText("Could not check for updates")
        self.lbl_badge.setText("OFFLINE")
        self.lbl_status.setText(err_msg)
        self.lbl_status.setStyleSheet("color: #fb7185; font-weight: 600;")

    def _populate_result(self, res: UpdateCheckResult) -> None:
        self._check_result = res
        self.lbl_status.setStyleSheet("")
        self.lbl_versions.setText(
            f"Installed: v{res.current_version}   ·   Latest on GitHub: v{res.latest_version}"
        )
        mode_desc = MODE_DESCRIPTIONS.get(res.install_mode, res.install_mode)
        if res.matched_asset is not None:
            sz = (
                f" ({format_bytes(res.matched_asset.size_bytes)})"
                if res.matched_asset.size_bytes > 0
                else ""
            )
            self.lbl_package_info.setText(
                f"Update Mode: {mode_desc}\nPackage: {res.matched_asset.name}{sz}"
            )
        else:
            self.lbl_package_info.setText(f"Update Mode: {mode_desc}")

        self.text_notes.setPlainText(
            res.release_notes or f"FluxDM {res.tag_name} release on GitHub."
        )

        if res.update_available:
            self.lbl_headline.setText(f"FluxDM v{res.latest_version} is available!")
            self.lbl_badge.setText("UPDATE AVAILABLE")
            self.lbl_status.setText(
                "Click 'Update & Restart' to download, verify SHA-256, and upgrade automatically."
            )
            can_update = res.matched_asset is not None or res.install_mode == "git_source"
            self.btn_install.setEnabled(can_update)
        else:
            self.lbl_headline.setText(f"{APP_NAME} is up to date!")
            self.lbl_badge.setText("UP TO DATE")
            self.lbl_status.setText(
                f"You are running the latest version (v{res.current_version})."
            )
            self.btn_install.setEnabled(False)

    def _start_update_download(self) -> None:
        res = self._check_result
        if res is None:
            return

        # Git checkout fast-forward mode requires no binary download
        if res.install_mode == "git_source":
            should_quit, msg = apply_in_place_update(
                Path(__file__),
                install_mode="git_source",
            )
            QMessageBox.information(self, "FluxDM Updated", msg)
            if should_quit and self._on_quit_for_update is not None:
                self.accept()
                self._on_quit_for_update()
            return

        if res.matched_asset is None:
            self._open_release_url()
            return

        self.btn_install.setEnabled(False)
        self.btn_check_again.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()

        worker = UpdateDownloadWorker(res, parent=None)
        track_background_worker(worker)
        worker.progress_changed.connect(self._on_download_progress)
        worker.status_changed.connect(self.lbl_status.setText)
        worker.download_ready.connect(self._on_download_ready)
        worker.download_failed.connect(self._on_download_failed)
        self._dl_worker = worker
        worker.start()

    def _on_download_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = min(100, int((done / total) * 100))
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
            self.lbl_status.setText(
                f"Downloading update... {format_bytes(done)} / {format_bytes(total)} ({pct}%)"
            )
        else:
            self.progress.setRange(0, 0)
            self.lbl_status.setText(f"Downloading update... {format_bytes(done)}")

    def _on_download_ready(self, pkg_obj: object) -> None:
        if not isinstance(pkg_obj, Path) or self._check_result is None:
            return
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        try:
            should_quit, msg = apply_in_place_update(
                pkg_obj,
                install_mode=self._check_result.install_mode,
            )
            self.lbl_status.setText(msg)
            self.lbl_status.setStyleSheet("color: #34d399; font-weight: 700;")
            if should_quit:
                self.accept()
                if self._on_quit_for_update is not None:
                    self._on_quit_for_update()
            else:
                self.btn_check_again.setEnabled(True)
                QMessageBox.information(self, "Update Downloaded & Verified", msg)
        except Exception as exc:  # noqa: BLE001
            self._on_download_failed(str(exc))

    def _on_download_failed(self, err_msg: str) -> None:
        self.btn_install.setEnabled(True)
        self.btn_check_again.setEnabled(True)
        self.lbl_status.setText(f"Update failed: {err_msg}")
        self.lbl_status.setStyleSheet("color: #fb7185; font-weight: 600;")

    def _open_release_url(self) -> None:
        target = (
            self._check_result.html_url
            if (self._check_result and self._check_result.html_url)
            else GITHUB_RELEASES_URL
        )
        QDesktopServices.openUrl(QUrl(target))

    def done(self, result: int) -> None:
        if self._dl_worker is not None:
            self._dl_worker.cancel()
            for sig, slot in (
                (self._dl_worker.progress_changed, self._on_download_progress),
                (self._dl_worker.status_changed, self.lbl_status.setText),
                (self._dl_worker.download_ready, self._on_download_ready),
                (self._dl_worker.download_failed, self._on_download_failed),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._dl_worker = None
        if self._check_worker is not None:
            for sig, slot in (
                (self._check_worker.check_finished, self._on_check_finished),
                (self._check_worker.check_failed, self._on_check_failed),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._check_worker = None
        super().done(result)
