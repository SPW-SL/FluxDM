"""Video Quality, Container, Audio-Only, Subtitle, and Playlist Picker Modal."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import MediaMetadata, MediaOptions
from core.router import sanitize_filename
from ui.table_model import format_eta
from ui.themes.theme_manager import style_button


@dataclass(slots=True)
class SelectedMediaItem:
    """Resolved media download entry returned by VideoPickerDialog."""

    url: str
    file_name: str
    options: MediaOptions


class VideoPickerDialog(QDialog):
    """Modal allowing selection of video resolution, MP4/MKV, MP3/M4A, subtitles, and playlist items."""

    def __init__(
        self,
        metadata: MediaMetadata,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._meta = metadata
        self.setWindowTitle("Video & Audio Stream Options")
        self.setMinimumWidth(530)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # Header info
        title_lbl = QLabel(metadata.title, self)
        title_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
        title_lbl.setWordWrap(True)
        root.addWidget(title_lbl)

        sub_parts: list[str] = []
        if metadata.uploader:
            sub_parts.append(f"Channel: {metadata.uploader}")
        if metadata.duration:
            sub_parts.append(f"Duration: {format_eta(metadata.duration)}")
        if metadata.is_playlist:
            sub_parts.append(f"Playlist ({len(metadata.playlist_entries)} items)")
        if sub_parts:
            meta_lbl = QLabel("  ·  ".join(sub_parts), self)
            root.addWidget(meta_lbl)

        # Stream quality & format options (use '&&' so Qt QGroupBox does not eat '&' as a mnemonic)
        form_box = QGroupBox("Stream Format && Quality", self)
        form = QFormLayout(form_box)
        form.setContentsMargins(14, 16, 14, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.chk_audio_only = QCheckBox("Extract Audio Only (MP3 / M4A)", self)
        self.chk_audio_only.toggled.connect(self._sync_mode_widgets)
        form.addRow("Mode:", self.chk_audio_only)

        self.combo_resolution = QComboBox(self)
        resolutions = metadata.available_resolutions or ["best", "1080p", "720p", "480p", "360p"]
        for res in resolutions:
            display = "Best Available" if res == "best" else res
            self.combo_resolution.addItem(display, res)
        form.addRow("Video Resolution:", self.combo_resolution)

        self.combo_container = QComboBox(self)
        self.combo_container.addItem("MP4 (Universal)", "mp4")
        self.combo_container.addItem("MKV (Matroska)", "mkv")
        self.combo_container.addItem("WebM", "webm")
        form.addRow("Video Container:", self.combo_container)

        self.combo_audio_format = QComboBox(self)
        self.combo_audio_format.addItem("MP3 (192 kbps)", "mp3")
        self.combo_audio_format.addItem("M4A (AAC)", "m4a")
        form.addRow("Audio Format:", self.combo_audio_format)

        sub_row = QHBoxLayout()
        sub_row.setSpacing(10)
        self.chk_subtitles = QCheckBox("Embed Subtitles", self)
        self.chk_subtitles.toggled.connect(
            lambda _: self._sync_mode_widgets(self.chk_audio_only.isChecked())
        )
        sub_row.addWidget(self.chk_subtitles)
        self.combo_sub_lang = QComboBox(self)
        langs = metadata.subtitle_langs or ["en"]
        for lang in langs:
            self.combo_sub_lang.addItem(lang, lang)
        sub_row.addWidget(self.combo_sub_lang, 1)
        form.addRow("Subtitles:", sub_row)

        root.addWidget(form_box)

        # Playlist item checklist (shown only for playlists)
        self.playlist_box = QGroupBox("Playlist Items", self)
        pl_layout = QVBoxLayout(self.playlist_box)

        pl_btns = QHBoxLayout()
        btn_all = QPushButton("Select All", self)
        btn_all.clicked.connect(lambda: self._set_all_playlist_checks(Qt.CheckState.Checked))
        btn_none = QPushButton("Select None", self)
        btn_none.clicked.connect(lambda: self._set_all_playlist_checks(Qt.CheckState.Unchecked))
        pl_btns.addWidget(btn_all)
        pl_btns.addWidget(btn_none)
        pl_btns.addStretch(1)
        pl_layout.addLayout(pl_btns)

        self.playlist_list = QListWidget(self)
        self.playlist_list.setMinimumHeight(170)
        for entry in metadata.playlist_entries:
            dur = f" [{format_eta(entry.duration)}]" if entry.duration else ""
            item = QListWidgetItem(f"{entry.index}. {entry.title}{dur}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.playlist_list.addItem(item)
        pl_layout.addWidget(self.playlist_list)

        root.addWidget(self.playlist_box)
        if not metadata.is_playlist or not metadata.playlist_entries:
            self.playlist_box.hide()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Download Selected")
            style_button(ok_btn, "AccentButton")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._sync_mode_widgets(False)

    def _sync_mode_widgets(self, audio_only: bool) -> None:
        self.combo_resolution.setEnabled(not audio_only)
        self.combo_container.setEnabled(not audio_only)
        self.chk_subtitles.setEnabled(not audio_only)
        self.combo_sub_lang.setEnabled((not audio_only) and self.chk_subtitles.isChecked())
        self.combo_audio_format.setEnabled(audio_only)

    def _set_all_playlist_checks(self, state: Qt.CheckState) -> None:
        for idx in range(self.playlist_list.count()):
            self.playlist_list.item(idx).setCheckState(state)

    def build_base_media_options(self) -> MediaOptions:
        audio_only = self.chk_audio_only.isChecked()
        sub_lang = str(self.combo_sub_lang.currentData() or "en")
        return MediaOptions(
            format_id="best",
            resolution=str(self.combo_resolution.currentData() or "best"),
            container=str(self.combo_container.currentData() or "mp4"),
            audio_only=audio_only,
            audio_format=str(self.combo_audio_format.currentData() or "mp3"),
            embed_subtitles=self.chk_subtitles.isChecked() and not audio_only,
            subtitle_langs=[sub_lang],
        )

    def selected_items(self) -> list[SelectedMediaItem]:
        base = self.build_base_media_options()
        ext = base.audio_format if base.audio_only else base.container

        if self._meta.is_playlist and self._meta.playlist_entries:
            results: list[SelectedMediaItem] = []
            for idx in range(self.playlist_list.count()):
                item = self.playlist_list.item(idx)
                if item.checkState() != Qt.CheckState.Checked:
                    continue
                entry = item.data(Qt.ItemDataRole.UserRole)
                pl_idx = entry.index if entry.url == self._meta.url else None
                opts = MediaOptions(
                    format_id=base.format_id,
                    resolution=base.resolution,
                    container=base.container,
                    audio_only=base.audio_only,
                    audio_format=base.audio_format,
                    embed_subtitles=base.embed_subtitles,
                    subtitle_langs=list(base.subtitle_langs),
                    playlist_index=pl_idx,
                    playlist_title=self._meta.title,
                )
                fname = sanitize_filename(f"{entry.index:02d} - {entry.title}.{ext}")
                results.append(SelectedMediaItem(url=entry.url, file_name=fname, options=opts))
            return results

        fname = sanitize_filename(f"{self._meta.title}.{ext}")
        return [SelectedMediaItem(url=self._meta.url, file_name=fname, options=base)]
