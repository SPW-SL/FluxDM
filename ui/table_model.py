"""High-performance virtualized QAbstractTableModel, filter proxy, and progress bar delegate."""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QRectF,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from core.models import DownloadStatus, DownloadTask

COLUMNS: tuple[str, ...] = (
    "File Name",
    "Size",
    "Progress",
    "Speed",
    "ETA",
    "Connections",
    "Status",
)

COL_NAME = 0
COL_SIZE = 1
COL_PROGRESS = 2
COL_SPEED = 3
COL_ETA = 4
COL_CONNECTIONS = 5
COL_STATUS = 6

ROLE_TASK = Qt.ItemDataRole.UserRole + 10
ROLE_PROGRESS = Qt.ItemDataRole.UserRole + 11
ROLE_STATUS = Qt.ItemDataRole.UserRole + 12
ROLE_CATEGORY = Qt.ItemDataRole.UserRole + 13


def format_bytes(num_bytes: int | float) -> str:
    val = float(max(0, num_bytes))
    if val == 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def format_speed(bps: float) -> str:
    if bps <= 0:
        return "—"
    return f"{format_bytes(bps)}/s"


def format_eta(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return "—"
    if seconds == 0:
        return "00:00"
    hrs, rem = divmod(int(seconds), 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


class DownloadTableModel(QAbstractTableModel):
    """Table model backing the main download queue view."""

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._tasks: list[DownloadTask] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._tasks)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(COLUMNS):
                return COLUMNS[section]
        return None

    def update_tasks(self, new_tasks: list[DownloadTask]) -> None:
        """Synchronize task rows without losing selection when task count is unchanged."""
        old_ids = [t.id for t in self._tasks]
        new_ids = [t.id for t in new_tasks]

        if old_ids != new_ids:
            self.beginResetModel()
            self._tasks = list(new_tasks)
            self.endResetModel()
            return

        self._tasks = list(new_tasks)
        if self._tasks:
            top_left = self.index(0, 0)
            bottom_right = self.index(len(self._tasks) - 1, len(COLUMNS) - 1)
            self.dataChanged.emit(top_left, bottom_right)

    def task_at(self, row: int) -> DownloadTask | None:
        if 0 <= row < len(self._tasks):
            return self._tasks[row]
        return None

    def task_by_id(self, task_id: str) -> DownloadTask | None:
        for t in self._tasks:
            if t.id == task_id:
                return t
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        if not (0 <= row < len(self._tasks)):
            return None
        task = self._tasks[row]

        if role == ROLE_TASK:
            return task
        if role == ROLE_PROGRESS:
            return task.progress_percent
        if role == ROLE_STATUS:
            return task.status.value
        if role == ROLE_CATEGORY:
            return task.category

        if role == Qt.ItemDataRole.DecorationRole and col == COL_NAME:
            style = QApplication.style()
            icon_map = {
                "Videos": QStyle.StandardPixmap.SP_MediaPlay,
                "Music": QStyle.StandardPixmap.SP_MediaVolume,
                "Documents": QStyle.StandardPixmap.SP_FileIcon,
                "Compressed": QStyle.StandardPixmap.SP_DirLinkIcon,
                "Programs": QStyle.StandardPixmap.SP_ComputerIcon,
            }
            pixmap = icon_map.get(task.category, QStyle.StandardPixmap.SP_FileIcon)
            return style.standardIcon(pixmap)

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in {COL_SIZE, COL_SPEED, COL_ETA, COL_CONNECTIONS}:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if col in {COL_PROGRESS, COL_STATUS}:
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                return task.file_name
            if col == COL_SIZE:
                if task.total_bytes > 0 and task.status != DownloadStatus.COMPLETED:
                    return f"{format_bytes(task.downloaded_bytes)} / {format_bytes(task.total_bytes)}"
                if task.total_bytes > 0:
                    return format_bytes(task.total_bytes)
                return format_bytes(task.downloaded_bytes) if task.downloaded_bytes > 0 else "—"
            if col == COL_PROGRESS:
                return f"{task.progress_percent:.1f}%"
            if col == COL_SPEED:
                return format_speed(task.speed_bps) if task.status == DownloadStatus.DOWNLOADING else "—"
            if col == COL_ETA:
                return format_eta(task.eta_seconds) if task.status == DownloadStatus.DOWNLOADING else "—"
            if col == COL_CONNECTIONS:
                if task.status == DownloadStatus.DOWNLOADING:
                    return f"{task.active_connections} / {task.connections}"
                return str(task.connections)
            if col == COL_STATUS:
                return task.status.value.capitalize()

        if role == Qt.ItemDataRole.ToolTipRole:
            if task.error_message:
                return f"{task.url}\nError: {task.error_message}"
            return f"{task.file_name}\n{task.url}\nSave folder: {task.save_dir}"

        return None


class DownloadFilterProxyModel(QSortFilterProxyModel):
    """Filters download rows by Sidebar status or category without mutating underlying tasks."""

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._filter_kind = "status"
        self._filter_value = "all"

    def set_sidebar_filter(self, kind: str, value: str) -> None:
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            self._filter_kind = kind
            self._filter_value = value
            self.endFilterChange()
        else:
            self._filter_kind = kind
            self._filter_value = value
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        src = self.sourceModel()
        if src is None:
            return True
        idx = src.index(source_row, 0, source_parent)
        status_val = str(src.data(idx, ROLE_STATUS) or "")
        cat_val = str(src.data(idx, ROLE_CATEGORY) or "")

        if self._filter_kind == "status":
            if self._filter_value == "all":
                return True
            if self._filter_value == "queued":
                return status_val in {
                    DownloadStatus.QUEUED.value,
                    DownloadStatus.PAUSED.value,
                }
            return status_val == self._filter_value

        if self._filter_kind == "category":
            return cat_val.lower() == self._filter_value.lower()

        return True


class ProgressBarDelegate(QStyledItemDelegate):
    """Paints a sleek rounded progress bar with percentage text inside table cells."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        pct = float(index.data(ROLE_PROGRESS) or 0.0)
        status = str(index.data(ROLE_STATUS) or "queued")

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())

        rect = QRectF(option.rect).adjusted(8.0, 7.0, -8.0, -7.0)
        radius = min(7.0, rect.height() / 2.0)

        # Track background
        track_color = QColor("#262d3d") if option.palette.window().color().lightness() < 128 else QColor("#e2e8f0")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(rect, radius, radius)

        # Fill bar
        fill_colors = {
            DownloadStatus.DOWNLOADING.value: QColor("#3b82f6"),
            DownloadStatus.COMPLETED.value: QColor("#10b981"),
            DownloadStatus.PAUSED.value: QColor("#f59e0b"),
            DownloadStatus.FAILED.value: QColor("#ef4444"),
            DownloadStatus.QUEUED.value: QColor("#64748b"),
        }
        fill_color = fill_colors.get(status, QColor("#3b82f6"))
        ratio = min(1.0, max(0.0, pct / 100.0))
        if ratio > 0.0:
            fill_rect = QRectF(rect.left(), rect.top(), max(radius * 2, rect.width() * ratio), rect.height())
            painter.setBrush(fill_color)
            painter.drawRoundedRect(fill_rect, radius, radius)

        # Text overlay
        text_color = (
            QColor("#f8fafc")
            if option.palette.window().color().lightness() < 128 or ratio > 0.52
            else QColor("#0f172a")
        )
        painter.setPen(QPen(text_color))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{pct:.1f}%")
        painter.restore()
