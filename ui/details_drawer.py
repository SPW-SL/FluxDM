"""Slim bottom details drawer featuring visual multi-connection segment progress bars."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask, SegmentInfo
from utils.desktop import open_file_natively, reveal_in_file_manager


class SegmentBarWidget(QWidget):
    """Paints parallel connection byte-range progress chunks side-by-side."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(20)
        self.setMaximumHeight(24)
        self._segments: list[SegmentInfo] = []
        self._overall_ratio: float = 0.0

    def set_segments(self, segments: list[SegmentInfo], overall_percent: float = 0.0) -> None:
        self._segments = list(segments)
        self._overall_ratio = min(1.0, max(0.0, overall_percent / 100.0))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        is_dark = self.palette().window().color().lightness() < 128
        track_bg = QColor("#242b3a") if is_dark else QColor("#cbd5e1")

        segs = self._segments
        if not segs:
            rect = QRectF(0.0, 2.0, w, h - 4.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track_bg)
            painter.drawRoundedRect(rect, 4.0, 4.0)
            if self._overall_ratio > 0:
                painter.setBrush(QColor("#3b82f6"))
                painter.drawRoundedRect(
                    QRectF(0.0, 2.0, w * self._overall_ratio, h - 4.0), 4.0, 4.0
                )
            painter.end()
            return

        gap = 3.0
        count = len(segs)
        slot_w = max(4.0, (w - gap * (count - 1)) / count)

        for idx, seg in enumerate(segs):
            x = idx * (slot_w + gap)
            slot_rect = QRectF(x, 2.0, slot_w, h - 4.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track_bg)
            painter.drawRoundedRect(slot_rect, 3.0, 3.0)

            ratio = seg.progress_ratio
            if ratio > 0:
                color = QColor("#10b981") if seg.status == "completed" else QColor("#3b82f6")
                fill_rect = QRectF(x, 2.0, max(2.0, slot_w * ratio), h - 4.0)
                painter.setBrush(color)
                painter.drawRoundedRect(fill_rect, 3.0, 3.0)

        painter.end()


class DetailsDrawer(QFrame):
    """Slim collapsible bottom inspector displaying URL, save path, segments, and quick actions."""

    task_speed_limit_changed = Signal(str, int)  # (task_id, kbps)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DetailsDrawer")
        self._current_task: DownloadTask | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        header_row = QHBoxLayout()
        self.lbl_title = QLabel("Select a download to inspect segments", self)
        self.lbl_title.setStyleSheet("font-weight: 600; font-size: 13px;")
        header_row.addWidget(self.lbl_title, 1)

        header_row.addWidget(QLabel("Task Limit:", self))
        self.spin_task_limit = QSpinBox(self)
        self.spin_task_limit.setRange(0, 1_000_000)
        self.spin_task_limit.setSingleStep(128)
        self.spin_task_limit.setSpecialValueText("Unlimited")
        self.spin_task_limit.setSuffix(" KB/s")
        header_row.addWidget(self.spin_task_limit)

        self.btn_apply_limit = QPushButton("Apply", self)
        self.btn_apply_limit.clicked.connect(self._on_apply_limit)
        header_row.addWidget(self.btn_apply_limit)

        self.btn_open_file = QPushButton("Open File", self)
        self.btn_open_file.clicked.connect(self._on_open_file)
        header_row.addWidget(self.btn_open_file)

        self.btn_open_folder = QPushButton("Open Folder", self)
        self.btn_open_folder.clicked.connect(self._on_open_folder)
        header_row.addWidget(self.btn_open_folder)

        self.btn_close = QPushButton("×", self)
        self.btn_close.setFixedWidth(30)
        self.btn_close.setStyleSheet("padding: 4px 0px; font-weight: 700;")
        self.btn_close.setToolTip("Hide details drawer")
        self.btn_close.clicked.connect(self.hide)
        header_row.addWidget(self.btn_close)

        root.addLayout(header_row)

        meta_row = QHBoxLayout()
        self.lbl_url = QLabel("URL: —", self)
        self.lbl_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        meta_row.addWidget(self.lbl_url, 1)

        self.lbl_path = QLabel("Save Path: —", self)
        self.lbl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        meta_row.addWidget(self.lbl_path, 1)
        root.addLayout(meta_row)

        self.segment_bar = SegmentBarWidget(self)
        root.addWidget(self.segment_bar)

        self.lbl_status_note = QLabel("", self)
        root.addWidget(self.lbl_status_note)

        self.hide()

    @property
    def current_task_id(self) -> str | None:
        return self._current_task.id if self._current_task else None

    def show_task(self, task: DownloadTask) -> None:
        is_new_selection = self._current_task is None or self._current_task.id != task.id
        self._current_task = task

        self.lbl_title.setText(
            f"{task.file_name}  [{task.engine_type.value.upper()} · {task.category}]"
        )
        url_preview = task.url if len(task.url) <= 90 else f"{task.url[:87]}..."
        self.lbl_url.setText(f"URL: {url_preview}")
        self.lbl_url.setToolTip(task.url)
        self.lbl_path.setText(f"Save Path: {task.target_path}")
        self.segment_bar.set_segments(task.segments, task.progress_percent)

        if is_new_selection:
            self.spin_task_limit.setValue(task.speed_limit_kbps)

        self.btn_open_file.setEnabled(
            task.status == DownloadStatus.COMPLETED and task.target_path.exists()
        )

        if task.error_message:
            self.lbl_status_note.setText(f"Error: {task.error_message}")
            self.lbl_status_note.setStyleSheet("color: #ef4444;")
            self.lbl_status_note.show()
        elif task.checksum_sha256:
            self.lbl_status_note.setText(f"Verified SHA-256: {task.checksum_sha256}")
            self.lbl_status_note.setStyleSheet("color: #10b981;")
            self.lbl_status_note.show()
        else:
            seg_cnt = len(task.segments) or task.connections
            self.lbl_status_note.setText(
                f"Segments: {seg_cnt}  |  Status: {task.status.value.capitalize()}"
            )
            self.lbl_status_note.setStyleSheet("")
            self.lbl_status_note.show()

        self.show()

    def _on_apply_limit(self) -> None:
        if self._current_task is not None:
            self.task_speed_limit_changed.emit(
                self._current_task.id, int(self.spin_task_limit.value())
            )

    def _on_open_file(self) -> None:
        if self._current_task is not None:
            open_file_natively(self._current_task.target_path)

    def _on_open_folder(self) -> None:
        if self._current_task is not None:
            target = (
                self._current_task.target_path
                if self._current_task.target_path.exists()
                else Path(self._current_task.save_dir)
            )
            reveal_in_file_manager(target)
