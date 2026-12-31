"""Virtualized QAbstractTableModel, search/filter proxy, and modern custom cell delegates."""

from __future__ import annotations

from urllib.parse import urlparse

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QPointF,
    QRectF,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask
from ui.icons import paint_category_badge
from ui.themes.theme_manager import is_dark_theme_active

COLUMNS: tuple[str, ...] = (
    "File & Source",
    "Size",
    "Progress",
    "Speed",
    "Time Left",
    "Threads",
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


def _task_row_signature(task: DownloadTask) -> tuple[object, ...]:
    """Lightweight visual fingerprint of a row so unchanged rows are never repainted."""
    active = task.status == DownloadStatus.DOWNLOADING
    return (
        task.id,
        task.file_name,
        task.category,
        task.engine_type.value,
        task.status.value,
        task.url,
        task.total_bytes,
        task.downloaded_bytes,
        round(task.progress_percent, 1),
        format_speed(task.speed_bps) if active else "",
        format_eta(task.eta_seconds) if active else "",
        task.active_connections if active else 0,
        task.connections,
        task.error_message,
    )


class DownloadTableView(QTableView):
    """QTableView tracking the hovered row so all 7 columns highlight uniformly without cell flicker."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered_row: int = -1
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    @property
    def hovered_row(self) -> int:
        return self._hovered_row

    def _repaint_row(self, row: int) -> None:
        model = self.model()
        if model is None or row < 0 or row >= model.rowCount():
            return
        first_rect = self.visualRect(model.index(row, 0))
        last_rect = self.visualRect(model.index(row, max(0, model.columnCount() - 1)))
        row_rect = first_rect.united(last_rect)
        if row_rect.isValid():
            self.viewport().update(row_rect)

    def _set_hovered_row(self, new_row: int) -> None:
        if new_row == self._hovered_row:
            return
        old_row = self._hovered_row
        self._hovered_row = new_row
        self._repaint_row(old_row)
        self._repaint_row(new_row)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position().toPoint()
        idx = self.indexAt(pos)
        self._set_hovered_row(idx.row() if idx.isValid() else -1)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._set_hovered_row(-1)
        super().leaveEvent(event)


def _paint_row_bg(
    painter: QPainter,
    option: QStyleOptionViewItem,
    index: QModelIndex,
    is_dark: bool,
) -> None:
    if option.state & QStyle.StateFlag.State_Selected:
        sel_bg = QColor("#1B2A46") if is_dark else QColor("#E0E7FF")
        painter.fillRect(option.rect, sel_bg)
        return

    widget = option.widget
    if isinstance(widget, DownloadTableView):
        is_hovered = widget.hovered_row == index.row()
    else:
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

    if is_hovered:
        hov_bg = QColor("#162238") if is_dark else QColor("#F1F5F9")
        painter.fillRect(option.rect, hov_bg)
        return

    is_alt = (index.row() % 2) == 1
    if is_dark:
        base_bg = QColor("#131B2C") if is_alt else QColor("#111827")
    else:
        base_bg = QColor("#F9FBFD") if is_alt else QColor("#FFFFFF")
    painter.fillRect(option.rect, base_bg)


class DownloadTableModel(QAbstractTableModel):
    """Table model backing the main download queue view."""

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._tasks: list[DownloadTask] = []
        self._row_signatures: list[tuple[object, ...]] = []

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
        if role == Qt.ItemDataRole.TextAlignmentRole and orientation == Qt.Orientation.Horizontal:
            if section in {COL_SIZE, COL_SPEED, COL_ETA, COL_CONNECTIONS}:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if section == COL_STATUS:
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def update_tasks(self, new_tasks: list[DownloadTask]) -> None:
        """Synchronize task rows and emit dataChanged only for rows whose visible cells changed."""
        old_ids = [t.id for t in self._tasks]
        new_ids = [t.id for t in new_tasks]
        new_sigs = [_task_row_signature(t) for t in new_tasks]

        if old_ids != new_ids:
            self.beginResetModel()
            self._tasks = list(new_tasks)
            self._row_signatures = new_sigs
            self.endResetModel()
            return

        old_sigs = self._row_signatures
        self._tasks = list(new_tasks)
        self._row_signatures = new_sigs

        if not self._tasks:
            return

        last_col = len(COLUMNS) - 1
        span_start: int | None = None
        for row_idx, (old_s, new_s) in enumerate(zip(old_sigs, new_sigs, strict=False)):
            if old_s != new_s:
                if span_start is None:
                    span_start = row_idx
            elif span_start is not None:
                self.dataChanged.emit(
                    self.index(span_start, 0),
                    self.index(row_idx - 1, last_col),
                )
                span_start = None
        if span_start is not None:
            self.dataChanged.emit(
                self.index(span_start, 0),
                self.index(len(self._tasks) - 1, last_col),
            )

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

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in {COL_SIZE, COL_SPEED, COL_ETA, COL_CONNECTIONS}:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if col in {COL_PROGRESS, COL_STATUS}:
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.ForegroundRole and col == COL_SPEED:
            if task.status == DownloadStatus.DOWNLOADING and task.speed_bps > 0:
                return QColor("#38BDF8" if is_dark_theme_active() else "#0284C7")

        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                return task.file_name
            if col == COL_SIZE:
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
                    return f"{task.active_connections}/{task.connections}"
                return f"{task.connections}"
            if col == COL_STATUS:
                return task.status.value.capitalize()

        if role == Qt.ItemDataRole.ToolTipRole:
            if task.error_message:
                return f"{task.url}\nError: {task.error_message}"
            return f"{task.file_name}\n{task.url}\nSave folder: {task.save_dir}"

        return None


class DownloadFilterProxyModel(QSortFilterProxyModel):
    """Filters download rows by Sidebar status/category AND instant header search text."""

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._filter_kind = "status"
        self._filter_value = "all"
        self._search_query = ""

    def _apply_change(self, mutator: object) -> None:
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            mutator()  # type: ignore[operator]
            self.endFilterChange()
        else:
            mutator()  # type: ignore[operator]
            self.invalidateFilter()

    def set_sidebar_filter(self, kind: str, value: str) -> None:
        def _upd() -> None:
            self._filter_kind = kind
            self._filter_value = value

        self._apply_change(_upd)

    def set_search_query(self, query: str) -> None:
        cleaned = query.strip().lower()
        if cleaned == self._search_query:
            return

        def _upd() -> None:
            self._search_query = cleaned

        self._apply_change(_upd)

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        src = self.sourceModel()
        if src is None:
            return True
        idx = src.index(source_row, 0, source_parent)
        task = src.data(idx, ROLE_TASK)
        status_val = str(src.data(idx, ROLE_STATUS) or "")
        cat_val = str(src.data(idx, ROLE_CATEGORY) or "")

        if self._filter_kind == "status":
            if self._filter_value == "queued":
                if status_val not in {
                    DownloadStatus.QUEUED.value,
                    DownloadStatus.PAUSED.value,
                }:
                    return False
            elif self._filter_value != "all" and status_val != self._filter_value:
                return False
        elif self._filter_kind == "category":
            if cat_val.lower() != self._filter_value.lower():
                return False

        if self._search_query and isinstance(task, DownloadTask):
            haystack = (
                f"{task.file_name} {task.category} {task.status.value} "
                f"{task.engine_type.value} {task.url}"
            ).lower()
            if self._search_query not in haystack:
                return False

        return True


class FileNameItemDelegate(QStyledItemDelegate):
    """Paints a 34x34 color-coded category badge + primary filename + secondary metadata subtitle."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        task = index.data(ROLE_TASK)
        if not isinstance(task, DownloadTask):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        is_dark = is_dark_theme_active()
        _paint_row_bg(painter, option, index, is_dark)

        # Left accent stripe on selected row
        if option.state & QStyle.StateFlag.State_Selected:
            stripe = QRectF(
                float(option.rect.left()),
                float(option.rect.top() + 8),
                3.0,
                float(option.rect.height() - 16),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#38BDF8" if is_dark else "#4F46E5"))
            painter.drawRoundedRect(stripe, 1.5, 1.5)

        badge_rect = QRectF(
            float(option.rect.left() + 14),
            float(option.rect.center().y() - 17),
            34.0,
            34.0,
        )
        paint_category_badge(painter, badge_rect, task.category, is_dark=is_dark)

        text_x = badge_rect.right() + 12.0
        avail_w = max(40.0, float(option.rect.right()) - text_x - 10.0)

        # Primary filename line
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        title_fm = QFontMetrics(title_font)
        elided_name = title_fm.elidedText(task.file_name, Qt.TextElideMode.ElideMiddle, int(avail_w))

        primary_color = QColor("#F1F5F9") if is_dark else QColor("#0F172A")
        painter.setPen(primary_color)
        top_rect = QRectF(text_x, float(option.rect.top() + 8), avail_w, 20.0)
        painter.drawText(top_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_name)

        # Secondary subtitle line (Category · Engine · Domain/Swarm)
        if task.engine_type.value == "torrent" or task.url.lower().startswith("magnet:"):
            host = "BitTorrent Swarm"
            engine_label = "BITTORRENT"
        else:
            host = urlparse(task.url).netloc or "local"
            engine_label = (
                "YT-DLP"
                if task.engine_type.value == "ytdlp"
                else task.engine_type.value.upper().replace("_", " ")
            )
        subtitle = f"{task.category}  ·  {engine_label}  ·  {host}"

        sub_font = QFont(option.font)
        sub_font.setPointSizeF(max(8.5, option.font.pointSizeF() - 1.5))
        painter.setFont(sub_font)
        sub_fm = QFontMetrics(sub_font)
        elided_sub = sub_fm.elidedText(subtitle, Qt.TextElideMode.ElideRight, int(avail_w))

        sub_color = QColor("#64748B") if is_dark else QColor("#64748B")
        if option.state & QStyle.StateFlag.State_Selected:
            sub_color = QColor("#94A3B8") if is_dark else QColor("#4F46E5")
        painter.setPen(sub_color)
        bot_rect = QRectF(text_x, float(option.rect.top() + 27), avail_w, 18.0)
        painter.drawText(bot_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_sub)

        painter.restore()


class ProgressBarDelegate(QStyledItemDelegate):
    """Paints percentage + byte summary above a slim smooth gradient progress pill."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        task = index.data(ROLE_TASK)
        pct = float(index.data(ROLE_PROGRESS) or 0.0)
        status = str(index.data(ROLE_STATUS) or "queued")

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        is_dark = is_dark_theme_active()
        _paint_row_bg(painter, option, index, is_dark)

        cell = QRectF(option.rect).adjusted(10.0, 8.0, -10.0, -8.0)

        # Top caption row: percentage on left, downloaded bytes on right
        cap_font = QFont(option.font)
        cap_font.setPointSizeF(max(8.5, option.font.pointSizeF() - 1.2))
        cap_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(cap_font)

        pct_color = QColor("#E2E8F0") if is_dark else QColor("#1E293B")
        painter.setPen(pct_color)
        cap_rect = QRectF(cell.left(), cell.top() + 1.0, cell.width(), 16.0)
        painter.drawText(cap_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{pct:.1f}%")

        if isinstance(task, DownloadTask):
            if task.status == DownloadStatus.COMPLETED:
                detail_txt = "Done"
            elif task.total_bytes > 0:
                detail_txt = f"{format_bytes(task.downloaded_bytes)} / {format_bytes(task.total_bytes)}"
            else:
                detail_txt = format_bytes(task.downloaded_bytes) if task.downloaded_bytes > 0 else "Waiting"

            sub_font = QFont(option.font)
            sub_font.setPointSizeF(max(8.0, option.font.pointSizeF() - 1.8))
            painter.setFont(sub_font)
            painter.setPen(QColor("#64748B"))
            painter.drawText(cap_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, detail_txt)

        # Slim 7px rounded gradient progress track
        bar_rect = QRectF(cell.left(), cell.bottom() - 11.0, cell.width(), 7.0)
        radius = 3.5
        track_color = QColor("#1E293B") if is_dark else QColor("#E2E8F0")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(bar_rect, radius, radius)

        ratio = min(1.0, max(0.0, pct / 100.0))
        if ratio > 0.0:
            fill_w = max(radius * 2.0, bar_rect.width() * ratio)
            fill_rect = QRectF(bar_rect.left(), bar_rect.top(), fill_w, bar_rect.height())

            grad = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
            if status == DownloadStatus.COMPLETED.value:
                grad.setColorAt(0.0, QColor("#059669"))
                grad.setColorAt(1.0, QColor("#34D399"))
            elif status == DownloadStatus.PAUSED.value:
                grad.setColorAt(0.0, QColor("#D97706"))
                grad.setColorAt(1.0, QColor("#FBBF24"))
            elif status == DownloadStatus.FAILED.value:
                grad.setColorAt(0.0, QColor("#E11D48"))
                grad.setColorAt(1.0, QColor("#FB7185"))
            else:
                grad.setColorAt(0.0, QColor("#6366F1"))
                grad.setColorAt(1.0, QColor("#38BDF8"))

            painter.setBrush(grad)
            painter.drawRoundedRect(fill_rect, radius, radius)

        painter.restore()


class MetricTextDelegate(QStyledItemDelegate):
    """Paints tabular metric columns (Size, Speed, Time Left, Threads) with uniform row hover."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        painter.save()
        is_dark = is_dark_theme_active()
        _paint_row_bg(painter, option, index, is_dark)

        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if text:
            fg_data = index.data(Qt.ItemDataRole.ForegroundRole)
            if isinstance(fg_data, QColor):
                fg = fg_data
            elif option.state & QStyle.StateFlag.State_Selected:
                fg = QColor("#F8FAFC") if is_dark else QColor("#0F172A")
            else:
                fg = QColor("#CBD5E1") if is_dark else QColor("#334155")

            align_raw = index.data(Qt.ItemDataRole.TextAlignmentRole)
            align = (
                Qt.AlignmentFlag(int(align_raw))
                if isinstance(align_raw, int)
                else (Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            )
            font = QFont(option.font)
            if index.column() == COL_SPEED and isinstance(fg_data, QColor):
                font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(fg)
            txt_rect = QRectF(option.rect).adjusted(10.0, 0.0, -12.0, 0.0)
            painter.drawText(txt_rect, align, text)

        painter.restore()


class StatusBadgeDelegate(QStyledItemDelegate):
    """Paints a harmonized soft-tinted semantic status pill with indicator dot."""

    DARK_TOKENS: dict[str, tuple[str, str, str]] = {
        DownloadStatus.DOWNLOADING.value: ("Downloading", "#38BDF8", "#0C4A6E"),
        DownloadStatus.COMPLETED.value: ("Completed", "#34D399", "#064E3B"),
        DownloadStatus.PAUSED.value: ("Paused", "#FBBF24", "#451A03"),
        DownloadStatus.QUEUED.value: ("Queued", "#94A3B8", "#1E293B"),
        DownloadStatus.FAILED.value: ("Failed", "#FB7185", "#4C0519"),
        DownloadStatus.CANCELED.value: ("Canceled", "#94A3B8", "#1E293B"),
    }

    LIGHT_TOKENS: dict[str, tuple[str, str, str]] = {
        DownloadStatus.DOWNLOADING.value: ("Downloading", "#0284C7", "#E0F2FE"),
        DownloadStatus.COMPLETED.value: ("Completed", "#059669", "#D1FAE5"),
        DownloadStatus.PAUSED.value: ("Paused", "#B45309", "#FEF3C7"),
        DownloadStatus.QUEUED.value: ("Queued", "#475569", "#F1F5F9"),
        DownloadStatus.FAILED.value: ("Failed", "#E11D48", "#FFE4E6"),
        DownloadStatus.CANCELED.value: ("Canceled", "#475569", "#F1F5F9"),
    }

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        status = str(index.data(ROLE_STATUS) or "queued")
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        is_dark = is_dark_theme_active()
        _paint_row_bg(painter, option, index, is_dark)

        tokens = self.DARK_TOKENS if is_dark else self.LIGHT_TOKENS
        label, fg_hex, bg_hex = tokens.get(status, tokens[DownloadStatus.QUEUED.value])

        badge_font = QFont(option.font)
        badge_font.setPointSizeF(max(8.5, option.font.pointSizeF() - 1.2))
        badge_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(badge_font)
        fm = QFontMetrics(badge_font)

        pill_w = min(float(option.rect.width() - 12), float(fm.horizontalAdvance(label) + 28))
        pill_h = 22.0
        pill_rect = QRectF(
            float(option.rect.center().x()) - pill_w * 0.5,
            float(option.rect.center().y()) - pill_h * 0.5,
            pill_w,
            pill_h,
        )

        bg_color = QColor(bg_hex)
        if is_dark:
            bg_color.setAlpha(185)
        border_color = QColor(fg_hex)
        border_color.setAlpha(85 if is_dark else 100)

        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(bg_color)
        painter.drawRoundedRect(pill_rect, 11.0, 11.0)

        # Status dot
        dot_center = QPointF(pill_rect.left() + 10.5, pill_rect.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fg_hex))
        painter.drawEllipse(dot_center, 3.0, 3.0)

        # Status text
        painter.setPen(QColor(fg_hex))
        txt_rect = QRectF(pill_rect.left() + 17.0, pill_rect.top(), pill_rect.width() - 22.0, pill_h)
        painter.drawText(txt_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

        painter.restore()
