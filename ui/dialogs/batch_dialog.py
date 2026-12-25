"""Batch Download Modal supporting multi-line URL paste and .txt file import."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.models import AppSettings
from core.torrent_utils import is_magnet_uri
from ui.themes.theme_manager import style_button


def parse_url_lines(raw_text: str) -> list[str]:
    """Extract unique HTTP/HTTPS and magnet:? URLs from multi-line text while preserving order."""
    seen: set[str] = set()
    urls: list[str] = []
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        is_valid = cleaned.startswith(("http://", "https://")) or is_magnet_uri(cleaned)
        if is_valid and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


class BatchDownloadDialog(QDialog):
    """Modal for pasting a list of URLs / magnets or importing a .txt URL list."""

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle("Batch Download")
        self.setMinimumSize(550, 390)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Paste HTTP/HTTPS or magnet:? links (one per line):", self), 1)
        self.btn_import = QPushButton("Import .txt List...", self)
        self.btn_import.clicked.connect(self._import_txt_file)
        top_row.addWidget(self.btn_import)
        root.addLayout(top_row)

        self.text_urls = QPlainTextEdit(self)
        self.text_urls.setPlaceholderText(
            "https://example.com/archive-part1.zip\n"
            "https://example.com/archive-part2.zip\n"
            "magnet:?xt=urn:btih:..."
        )
        self.text_urls.textChanged.connect(self._update_count_label)
        root.addWidget(self.text_urls, 1)

        self.lbl_count = QLabel("0 valid URLs detected", self)
        root.addWidget(self.lbl_count)

        form = QFormLayout()
        dir_row = QHBoxLayout()
        self.edit_save_dir = QLineEdit(settings.default_download_dir, self)
        dir_row.addWidget(self.edit_save_dir, 1)
        btn_browse = QPushButton("Browse...", self)
        btn_browse.clicked.connect(self._browse_dir)
        dir_row.addWidget(btn_browse)
        form.addRow("Save Folder:", dir_row)

        self.spin_connections = QSpinBox(self)
        self.spin_connections.setRange(1, 16)
        self.spin_connections.setValue(settings.default_connections)
        form.addRow("Connections per File:", self.spin_connections)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Queue All")
            style_button(ok_btn, "AccentButton")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _import_txt_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import URL List (.txt)",
            "",
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return
        try:
            content = Path(file_path).read_text(encoding="utf-8", errors="replace")
            existing = self.text_urls.toPlainText().strip()
            combined = f"{existing}\n{content}".strip() if existing else content
            self.text_urls.setPlainText(combined)
        except OSError:
            pass

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Destination Folder",
            self.edit_save_dir.text(),
        )
        if chosen:
            self.edit_save_dir.setText(chosen)

    def _update_count_label(self) -> None:
        cnt = len(self.urls())
        self.lbl_count.setText(f"{cnt} valid URL{'s' if cnt != 1 else ''} detected")

    def _on_accept(self) -> None:
        if not self.urls():
            self.lbl_count.setText("Please enter at least one valid http:// or https:// URL.")
            return
        self.accept()

    def urls(self) -> list[str]:
        return parse_url_lines(self.text_urls.toPlainText())

    def custom_save_dir(self) -> Path | None:
        val = self.edit_save_dir.text().strip()
        if val and val != self._settings.default_download_dir.strip():
            return Path(val)
        return None

    def connections(self) -> int:
        return int(self.spin_connections.value())
