"""Checksum Verification Modal computing SHA-256 and MD5 off-thread and comparing hashes."""

from __future__ import annotations

import hmac
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.workers import ChecksumWorker, track_background_worker


class ChecksumDialog(QDialog):
    """Computes streaming SHA-256 & MD5 hashes off-thread and verifies expected digests."""

    def __init__(
        self,
        file_path: Path,
        *,
        on_sha256_computed: object | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._file_path = Path(file_path)
        self._on_sha256 = on_sha256_computed
        self._sha256 = ""
        self._md5 = ""

        self.setWindowTitle(f"Verify Checksum — {self._file_path.name}")
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.lbl_file = QLabel(f"File: {self._file_path}", self)
        self.lbl_file.setWordWrap(True)
        root.addWidget(self.lbl_file)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)

        form = QFormLayout()

        sha_row = QHBoxLayout()
        self.edit_sha256 = QLineEdit("Computing...", self)
        self.edit_sha256.setReadOnly(True)
        sha_row.addWidget(self.edit_sha256, 1)
        btn_copy_sha = QPushButton("Copy", self)
        btn_copy_sha.clicked.connect(lambda: self._copy_text(self.edit_sha256.text()))
        sha_row.addWidget(btn_copy_sha)
        form.addRow("SHA-256:", sha_row)

        md5_row = QHBoxLayout()
        self.edit_md5 = QLineEdit("Computing...", self)
        self.edit_md5.setReadOnly(True)
        md5_row.addWidget(self.edit_md5, 1)
        btn_copy_md5 = QPushButton("Copy", self)
        btn_copy_md5.clicked.connect(lambda: self._copy_text(self.edit_md5.text()))
        md5_row.addWidget(btn_copy_md5)
        form.addRow("MD5:", md5_row)

        self.edit_expected = QLineEdit(self)
        self.edit_expected.setPlaceholderText("Paste expected SHA-256 or MD5 hash here to verify")
        self.edit_expected.textChanged.connect(self._compare_expected)
        form.addRow("Compare Hash:", self.edit_expected)

        root.addLayout(form)

        self.lbl_verdict = QLabel("Computing file digests...", self)
        self.lbl_verdict.setStyleSheet("font-weight: 600;")
        root.addWidget(self.lbl_verdict)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._worker = ChecksumWorker(self._file_path, parent=None)
        track_background_worker(self._worker)
        self._worker.progress_changed.connect(self.progress.setValue)
        self._worker.checksum_ready.connect(self._on_ready)
        self._worker.checksum_failed.connect(self._on_failed)
        self._worker.start()

    @staticmethod
    def _copy_text(text: str) -> None:
        clip = QApplication.clipboard()
        if clip is not None and text:
            clip.setText(text)

    def _on_ready(self, sha256_hex: str, md5_hex: str) -> None:
        self._sha256 = sha256_hex.lower()
        self._md5 = md5_hex.lower()
        self.edit_sha256.setText(self._sha256)
        self.edit_md5.setText(self._md5)
        if callable(self._on_sha256):
            self._on_sha256(self._sha256)
        self._compare_expected()

    def _on_failed(self, err: str) -> None:
        self.edit_sha256.setText("Error")
        self.edit_md5.setText("Error")
        self.lbl_verdict.setText(f"Failed to compute checksum: {err}")
        self.lbl_verdict.setStyleSheet("color: #ef4444; font-weight: 600;")

    def _compare_expected(self) -> None:
        if not self._sha256:
            return
        expected = self.edit_expected.text().strip().lower()
        if expected.startswith("0x"):
            expected = expected[2:]
        if not expected:
            self.lbl_verdict.setText("Digests ready. Paste an expected hash above to compare.")
            self.lbl_verdict.setStyleSheet("font-weight: 600;")
            return

        if hmac.compare_digest(expected, self._sha256):
            self.lbl_verdict.setText("MATCH — Verified identical SHA-256 digest.")
            self.lbl_verdict.setStyleSheet("color: #10b981; font-weight: 700;")
        elif hmac.compare_digest(expected, self._md5):
            self.lbl_verdict.setText("MATCH — Verified identical MD5 digest.")
            self.lbl_verdict.setStyleSheet("color: #10b981; font-weight: 700;")
        else:
            self.lbl_verdict.setText("MISMATCH — Hash does NOT match SHA-256 or MD5!")
            self.lbl_verdict.setStyleSheet("color: #ef4444; font-weight: 700;")

    def done(self, result: int) -> None:
        self._worker.cancel()
        for sig, slot in (
            (self._worker.progress_changed, self.progress.setValue),
            (self._worker.checksum_ready, self._on_ready),
            (self._worker.checksum_failed, self._on_failed),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(result)
