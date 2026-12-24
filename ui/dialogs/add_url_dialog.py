"""Smart Add URL Dialog with async URL routing, manual mode override, and media picker handoff."""

from __future__ import annotations

import uuid
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.models import AppSettings, MediaMetadata, ProbeResult, RouteTarget
from core.router import guess_filename_from_url, sanitize_filename
from ui.dialogs.video_picker_dialog import SelectedMediaItem, VideoPickerDialog
from ui.table_model import format_bytes
from ui.workers import EngineBridge


class AddUrlDialog(QDialog):
    """Modal for adding a single direct file or inspecting a video/playlist URL."""

    def __init__(
        self,
        bridge: EngineBridge,
        settings: AppSettings,
        *,
        initial_url: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._bridge = bridge
        self._settings = settings
        self._active_request_id = ""
        self._last_probe: ProbeResult | None = None
        self._selected_media_items: list[SelectedMediaItem] = []

        self.setWindowTitle("Add New Download")
        self.setMinimumWidth(540)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        form = QFormLayout()

        url_row = QHBoxLayout()
        self.edit_url = QLineEdit(initial_url, self)
        self.edit_url.setPlaceholderText("https://example.com/file.zip or video webpage URL")
        url_row.addWidget(self.edit_url, 1)

        self.btn_inspect = QPushButton("Inspect", self)
        self.btn_inspect.clicked.connect(self._trigger_probe)
        url_row.addWidget(self.btn_inspect)
        form.addRow("URL:", url_row)

        self.lbl_probe_status = QLabel("Paste an HTTP/HTTPS URL to auto-detect file or video.", self)
        self.lbl_probe_status.setWordWrap(True)
        form.addRow("Detected:", self.lbl_probe_status)

        self.combo_mode = QComboBox(self)
        self.combo_mode.addItem("Auto-Detect (Smart Router)", "auto")
        self.combo_mode.addItem("Direct File (Parallel Connections)", RouteTarget.DIRECT.value)
        self.combo_mode.addItem("Video / Media Stream (yt-dlp)", RouteTarget.MEDIA.value)
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("Engine Mode:", self.combo_mode)

        self.edit_filename = QLineEdit(self)
        self.edit_filename.setPlaceholderText("Auto-filled after URL inspection")
        form.addRow("Save As:", self.edit_filename)

        dir_row = QHBoxLayout()
        self.edit_save_dir = QLineEdit(settings.default_download_dir, self)
        dir_row.addWidget(self.edit_save_dir, 1)
        self.btn_browse = QPushButton("Browse...", self)
        self.btn_browse.clicked.connect(self._browse_folder)
        dir_row.addWidget(self.btn_browse)
        form.addRow("Save Folder:", dir_row)

        self.spin_connections = QSpinBox(self)
        self.spin_connections.setRange(1, 16)
        self.spin_connections.setValue(settings.default_connections)
        form.addRow("Connections:", self.spin_connections)

        self.spin_speed_limit = QSpinBox(self)
        self.spin_speed_limit.setRange(0, 1_000_000)
        self.spin_speed_limit.setSingleStep(128)
        self.spin_speed_limit.setSpecialValueText("Unlimited")
        self.spin_speed_limit.setSuffix(" KB/s")
        form.addRow("Speed Limit:", self.spin_speed_limit)

        root.addLayout(form)

        self.btn_media_options = QPushButton("Configure Video / Playlist Quality...", self)
        self.btn_media_options.clicked.connect(self._open_video_picker)
        self.btn_media_options.hide()
        root.addWidget(self.btn_media_options)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self.btn_ok is not None:
            self.btn_ok.setText("Start Download")
            self.btn_ok.setObjectName("AccentButton")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(450)
        self._debounce.timeout.connect(self._trigger_probe)
        self.edit_url.textChanged.connect(lambda _: self._debounce.start())

        self._bridge.probe_finished.connect(self._on_probe_finished)
        if initial_url.strip():
            QTimer.singleShot(50, self._trigger_probe)

    def _selected_override(self) -> RouteTarget | None:
        val = str(self.combo_mode.currentData() or "auto")
        if val == RouteTarget.DIRECT.value:
            return RouteTarget.DIRECT
        if val == RouteTarget.MEDIA.value:
            return RouteTarget.MEDIA
        return None

    def _on_mode_changed(self) -> None:
        if self.edit_url.text().strip().startswith(("http://", "https://")):
            self._trigger_probe()

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Download Folder",
            self.edit_save_dir.text(),
        )
        if chosen:
            self.edit_save_dir.setText(chosen)

    def _trigger_probe(self) -> None:
        url = self.edit_url.text().strip()
        if not url.startswith(("http://", "https://")):
            return
        req_id = str(uuid.uuid4())
        self._active_request_id = req_id
        self.lbl_probe_status.setText("Inspecting URL headers & stream metadata...")
        self._bridge.inspect_url(req_id, url, override_route=self._selected_override())

    def _on_probe_finished(self, req_id: str, result: object, error_msg: str) -> None:
        if req_id != self._active_request_id:
            return

        if error_msg or not isinstance(result, ProbeResult):
            self._last_probe = None
            self.lbl_probe_status.setText(f"Inspection warning: {error_msg or 'Unknown error'}")
            if not self.edit_filename.text().strip():
                self.edit_filename.setText(guess_filename_from_url(self.edit_url.text().strip()))
            return

        self._last_probe = result
        self._selected_media_items.clear()
        self.edit_filename.setText(result.suggested_filename)

        if result.route == RouteTarget.MEDIA:
            meta = result.media_metadata
            title_info = meta.title if meta else result.suggested_filename
            pl_note = (
                f" · Playlist ({len(meta.playlist_entries)} items)"
                if (meta and meta.is_playlist)
                else ""
            )
            self.lbl_probe_status.setText(f"Media Stream: {title_info}{pl_note}")
            self.btn_media_options.show()
        else:
            size_txt = format_bytes(result.total_bytes) if result.total_bytes else "Unknown size"
            range_txt = "Multi-connection supported" if result.accept_ranges else "Single stream"
            self.lbl_probe_status.setText(f"Direct File · {size_txt} · {range_txt}")
            self.btn_media_options.hide()

    def _open_video_picker(self) -> bool:
        meta = (
            self._last_probe.media_metadata
            if (self._last_probe and self._last_probe.media_metadata)
            else MediaMetadata(
                url=self.edit_url.text().strip(),
                title=Path(self.edit_filename.text().strip() or "Video").stem or "Video",
            )
        )
        dlg = VideoPickerDialog(meta, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._selected_media_items = dlg.selected_items()
            if len(self._selected_media_items) == 1:
                self.edit_filename.setText(self._selected_media_items[0].file_name)
            elif len(self._selected_media_items) > 1:
                self.edit_filename.setText(
                    f"[{len(self._selected_media_items)} playlist items selected]"
                )
            return True
        return False

    def effective_route(self) -> RouteTarget:
        override = self._selected_override()
        if override is not None:
            return override
        if self._last_probe is not None:
            return self._last_probe.route
        return RouteTarget.DIRECT

    def _on_accept(self) -> None:
        url = self.edit_url.text().strip()
        if not url.startswith(("http://", "https://")):
            self.lbl_probe_status.setText("Please enter a valid http:// or https:// URL.")
            return

        if self.effective_route() == RouteTarget.MEDIA and not self._selected_media_items:
            if not self._open_video_picker():
                return

        self.accept()

    def enqueue_into_bridge(self) -> None:
        """Submit configured direct or media download(s) to EngineBridge."""
        url = self.edit_url.text().strip()
        custom_dir_str = self.edit_save_dir.text().strip()
        default_dir_str = self._settings.default_download_dir.strip()
        explicit_dir = (
            Path(custom_dir_str)
            if (custom_dir_str and custom_dir_str != default_dir_str)
            else None
        )
        conns = int(self.spin_connections.value())
        limit = int(self.spin_speed_limit.value())

        if self.effective_route() == RouteTarget.MEDIA and self._selected_media_items:
            for item in self._selected_media_items:
                self._bridge.add_download(
                    url=item.url,
                    file_name=item.file_name,
                    save_dir=explicit_dir,
                    route=RouteTarget.MEDIA,
                    connections=conns,
                    speed_limit_kbps=limit,
                    media_options=item.options,
                )
            return

        fname = sanitize_filename(
            self.edit_filename.text().strip() or guess_filename_from_url(url)
        )
        self._bridge.add_download(
            url=url,
            file_name=fname,
            save_dir=explicit_dir,
            route=RouteTarget.DIRECT,
            connections=conns,
            speed_limit_kbps=limit,
            total_bytes=(self._last_probe.total_bytes or 0) if self._last_probe else 0,
            accept_ranges=self._last_probe.accept_ranges if self._last_probe else False,
        )
