"""Confirmation modal for removing downloads: Task Only vs. Task + Downloaded File(s)."""

from __future__ import annotations

from enum import StrEnum

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask
from ui.themes.theme_manager import style_button


class RemoveChoice(StrEnum):
    CANCEL = "cancel"
    TASK_ONLY = "task_only"
    TASK_AND_FILES = "task_and_files"


class RemoveDownloadDialog(QDialog):
    """Prompts 'Are you sure?' with explicit 'Remove Task Only' and 'Remove Task & File(s)' actions."""

    def __init__(
        self,
        tasks: list[DownloadTask],
        *,
        default_delete_files: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._choice = RemoveChoice.CANCEL
        self.setWindowTitle("Confirm Remove Download")
        self.setMinimumWidth(470)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        count = len(tasks)
        if count == 1:
            headline = f'Remove "{tasks[0].file_name}"?'
        else:
            headline = f"Remove {count} selected downloads?"

        lbl_title = QLabel(headline, self)
        lbl_title.setWordWrap(True)
        lbl_title.setStyleSheet("font-size: 15px; font-weight: 800;")
        root.addWidget(lbl_title)

        active_cnt = sum(1 for t in tasks if t.status == DownloadStatus.DOWNLOADING)
        active_note = (
            f"\n\nWarning: {active_cnt} active transfer(s) will be stopped immediately."
            if active_cnt > 0
            else ""
        )
        desc = QLabel(
            "Choose whether to remove only the task entry from FluxDM (keeping any completed "
            "file on your disk) or permanently delete both the task and downloaded file(s)."
            f"{active_note}",
            self,
        )
        desc.setWordWrap(True)
        desc.setObjectName("DrawerMetaLabel")
        root.addWidget(desc)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_task_only = QPushButton("Remove Task Only", self)
        style_button(self.btn_task_only, "AccentButton")
        self.btn_task_only.setToolTip("Remove from FluxDM queue but keep completed file(s) on disk")
        self.btn_task_only.clicked.connect(self._choose_task_only)
        btn_row.addWidget(self.btn_task_only)

        self.btn_task_and_files = QPushButton("Remove Task && File(s)", self)
        style_button(self.btn_task_and_files, "DangerButton")
        self.btn_task_and_files.setToolTip("Remove from queue AND permanently delete file(s) from disk")
        self.btn_task_and_files.clicked.connect(self._choose_task_and_files)
        btn_row.addWidget(self.btn_task_and_files)

        btn_row.addStretch(1)

        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        root.addLayout(btn_row)

        if default_delete_files:
            self.btn_task_and_files.setFocus()
        else:
            self.btn_task_only.setFocus()

    @property
    def choice(self) -> RemoveChoice:
        return self._choice

    def _choose_task_only(self) -> None:
        self._choice = RemoveChoice.TASK_ONLY
        self.accept()

    def _choose_task_and_files(self) -> None:
        self._choice = RemoveChoice.TASK_AND_FILES
        self.accept()
