"""Docked Transfer Inspector Card featuring gradient multi-connection segment progress bars."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask, SegmentInfo
from ui.icons import paint_category_badge, vector_icon
from ui.themes.theme_manager import is_dark_theme_active
from utils.desktop import open_file_natively, reveal_in_file_manager


class SegmentBarWidget(QWidget):
    """Paints parallel connection byte-range progress chunks with Iris-Cyan and Emerald gradients."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(18)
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
        is_dark = is_dark_theme_active()
        track_bg = QColor("#1D283A") if is_dark else QColor("#E2E8F0")
        track_border = QColor("#29374F") if is_dark else QColor("#CBD5E1")

        segs = self._segments
        if not segs:
            rect = QRectF(0.5, 2.0, max(4.0, w - 1.0), h - 4.0)
            painter.setPen(QPen(track_border, 1.0))
            painter.setBrush(track_bg)
            painter.drawRoundedRect(rect, 4.5, 4.5)
            if self._overall_ratio > 0:
                grad = QLinearGradient(rect.topLeft(), rect.topRight())
                grad.setColorAt(0.0, QColor("#6366F1"))
                grad.setColorAt(1.0, QColor("#38BDF8"))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(grad)
                painter.drawRoundedRect(
                    QRectF(0.5, 2.0, max(6.0, (w - 1.0) * self._overall_ratio), h - 4.0),
                    4.5,
                    4.5,
                )
            painter.end()
            return

        gap = 4.0
        count = len(segs)
        slot_w = max(4.0, (w - gap * (count - 1)) / count)

        for idx, seg in enumerate(segs):
            x = idx * (slot_w + gap)
            slot_rect = QRectF(x, 2.0, slot_w, h - 4.0)
            painter.setPen(QPen(track_border, 1.0))
            painter.setBrush(track_bg)
            painter.drawRoundedRect(slot_rect, 4.0, 4.0)

            ratio = seg.progress_ratio
            if ratio > 0:
                fill_rect = QRectF(x, 2.0, max(3.0, slot_w * ratio), h - 4.0)
                grad = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
                if seg.status == "completed":
                    grad.setColorAt(0.0, QColor("#059669"))
                    grad.setColorAt(1.0, QColor("#34D399"))
                else:
                    grad.setColorAt(0.0, QColor("#6366F1"))
                    grad.setColorAt(1.0, QColor("#38BDF8"))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(grad)
                painter.drawRoundedRect(fill_rect, 4.0, 4.0)

        painter.end()


class DetailsDrawer(QFrame):
    """Docked bottom Transfer Inspector Card displaying URL, path, segment map, and quick actions."""

    task_speed_limit_changed = Signal(str, int)  # (task_id, kbps)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DetailsDrawer")
        self._current_task: DownloadTask | None = None
        self._is_dark: bool = True
        self._rendered_badge_key: tuple[str, bool] | None = None
        self._status_style_kind: str = "normal"
        self._open_check_key: tuple[str, str] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        self.lbl_badge_icon = QLabel(self)
        self.lbl_badge_icon.setFixedSize(30, 30)
        header_row.addWidget(self.lbl_badge_icon)

        self.lbl_title = QLabel("Select a download to inspect segments", self)
        self.lbl_title.setObjectName("DrawerTitle")
        header_row.addWidget(self.lbl_title)

        self.lbl_engine_chip = QLabel("ARIA2", self)
        self.lbl_engine_chip.setObjectName("DrawerEngineChip")
        header_row.addWidget(self.lbl_engine_chip)
        header_row.addStretch(1)

        lbl_cap = QLabel("Task Cap:", self)
        lbl_cap.setObjectName("DrawerMetaLabel")
        header_row.addWidget(lbl_cap)

        self.spin_task_limit = QSpinBox(self)
        self.spin_task_limit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin_task_limit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.spin_task_limit.setRange(0, 1_000_000)
        self.spin_task_limit.setSingleStep(128)
        self.spin_task_limit.setSpecialValueText("Unlimited")
        self.spin_task_limit.setSuffix(" KB/s")
        self.spin_task_limit.setFixedWidth(116)
        header_row.addWidget(self.spin_task_limit)

        self.btn_apply_limit = QPushButton("Apply", self)
        self.btn_apply_limit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_limit.clicked.connect(self._on_apply_limit)
        header_row.addWidget(self.btn_apply_limit)

        self.btn_open_file = QPushButton("Open File", self)
        self.btn_open_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_file.clicked.connect(self._on_open_file)
        header_row.addWidget(self.btn_open_file)

        self.btn_open_folder = QPushButton("Folder", self)
        self.btn_open_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_folder.clicked.connect(self._on_open_folder)
        header_row.addWidget(self.btn_open_folder)

        self.btn_close = QPushButton("✕", self)
        self.btn_close.setObjectName("DrawerCloseBtn")
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Close transfer inspector")
        self.btn_close.clicked.connect(self.hide)
        header_row.addWidget(self.btn_close)

        root.addLayout(header_row)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(18)
        self.lbl_url = QLabel("Source: —", self)
        self.lbl_url.setObjectName("DrawerMetaLabel")
        self.lbl_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        meta_row.addWidget(self.lbl_url, 1)

        self.lbl_path = QLabel("Saved To: —", self)
        self.lbl_path.setObjectName("DrawerMetaLabel")
        self.lbl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        meta_row.addWidget(self.lbl_path, 1)
        root.addLayout(meta_row)

        self.segment_bar = SegmentBarWidget(self)
        root.addWidget(self.segment_bar)

        footer_row = QHBoxLayout()
        self.lbl_status_note = QLabel("", self)
        self.lbl_status_note.setObjectName("DrawerMetaLabel")
        footer_row.addWidget(self.lbl_status_note, 1)

        self.lbl_legend = QLabel("● Completed   ● Active Stream   ○ Queued Chunk", self)
        self.lbl_legend.setObjectName("DrawerLegend")
        footer_row.addWidget(self.lbl_legend)
        root.addLayout(footer_row)

        self.refresh_icons(is_dark=True)
        self.hide()

    @property
    def current_task_id(self) -> str | None:
        return self._current_task.id if self._current_task else None

    def refresh_icons(self, *, is_dark: bool) -> None:
        self._is_dark = is_dark
        fg = "#CBD5E1" if is_dark else "#334155"
        self.btn_open_file.setIcon(vector_icon("external", fg, 15))
        self.btn_open_folder.setIcon(vector_icon("folder", fg, 15))
        if self._current_task is not None:
            self._update_category_pixmap(self._current_task.category)
        self.segment_bar.update()

    @staticmethod
    def _set_text_if_changed(label: QLabel, text: str) -> None:
        if label.text() != text:
            label.setText(text)

    def _set_status_style(self, kind: str) -> None:
        if kind == self._status_style_kind:
            return
        self._status_style_kind = kind
        if kind == "error":
            self.lbl_status_note.setStyleSheet("color: #FB7185; font-weight: 600;")
        elif kind == "verified":
            self.lbl_status_note.setStyleSheet("color: #34D399; font-weight: 600;")
        else:
            self.lbl_status_note.setStyleSheet("")

    def _update_category_pixmap(self, category: str) -> None:
        key = (category, self._is_dark)
        if self._rendered_badge_key == key:
            return
        self._rendered_badge_key = key
        scale = 2
        px = QPixmap(30 * scale, 30 * scale)
        px.setDevicePixelRatio(float(scale))
        px.fill(Qt.GlobalColor.transparent)
        painter = QPainter(px)
        paint_category_badge(painter, QRectF(0.5, 0.5, 29.0, 29.0), category, is_dark=self._is_dark)
        painter.end()
        self.lbl_badge_icon.setPixmap(px)

    def show_task(self, task: DownloadTask) -> None:
        is_new_selection = self._current_task is None or self._current_task.id != task.id
        self._current_task = task

        self._update_category_pixmap(task.category)
        self._set_text_if_changed(self.lbl_title, task.file_name)
        eng = "YT-DLP" if task.engine_type.value == "ytdlp" else task.engine_type.value.upper().replace("_", " ")
        self._set_text_if_changed(self.lbl_engine_chip, f"{eng}  ·  {task.category}")

        url_preview = task.url if len(task.url) <= 78 else f"{task.url[:75]}..."
        self._set_text_if_changed(self.lbl_url, f"Source:  {url_preview}")
        if is_new_selection or self.lbl_url.toolTip() != task.url:
            self.lbl_url.setToolTip(task.url)

        path_str = str(task.target_path)
        path_preview = path_str if len(path_str) <= 74 else f"...{path_str[-71:]}"
        self._set_text_if_changed(self.lbl_path, f"Destination:  {path_preview}")
        if is_new_selection or self.lbl_path.toolTip() != path_str:
            self.lbl_path.setToolTip(path_str)

        self.segment_bar.set_segments(task.segments, task.progress_percent)

        if is_new_selection:
            self.spin_task_limit.setValue(task.speed_limit_kbps)

        open_key = (task.id, task.status.value)
        if self._open_check_key != open_key:
            self._open_check_key = open_key
            self.btn_open_file.setEnabled(
                task.status == DownloadStatus.COMPLETED and task.target_path.exists()
            )

        if task.error_message:
            self._set_text_if_changed(self.lbl_status_note, f"Error: {task.error_message}")
            self._set_status_style("error")
        elif task.checksum_sha256:
            self._set_text_if_changed(
                self.lbl_status_note, f"Verified SHA-256: {task.checksum_sha256[:24]}..."
            )
            if self.lbl_status_note.toolTip() != task.checksum_sha256:
                self.lbl_status_note.setToolTip(task.checksum_sha256)
            self._set_status_style("verified")
        else:
            seg_cnt = len(task.segments) or task.connections
            done_segs = sum(1 for s in task.segments if s.status == "completed")
            self._set_text_if_changed(
                self.lbl_status_note,
                f"Parallel Chunks: {done_segs}/{seg_cnt} completed  ·  {task.progress_percent:.1f}%",
            )
            self._set_status_style("normal")

        if not self.isVisible():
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
