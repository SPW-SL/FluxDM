"""Modern navigation rail with live transfer sparkline telemetry and color-coded category badges."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QModelIndex, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask
from ui.icons import (
    CATEGORY_PALETTE,
    CATEGORY_PALETTE_LIGHT,
    category_glyph_name,
    vector_icon,
)
from ui.themes.theme_manager import is_dark_theme_active

STATUS_FILTERS: tuple[tuple[str, str, str], ...] = (
    ("all", "All Downloads", "layers"),
    ("downloading", "Active", "download"),
    ("queued", "Queued", "pause"),
    ("completed", "Completed", "check"),
)

CATEGORY_FILTERS: tuple[str, ...] = (
    "Videos",
    "Music",
    "Documents",
    "Compressed",
    "Programs",
    "Other",
)

ROLE_FILTER = Qt.ItemDataRole.UserRole
ROLE_BASE_TITLE = Qt.ItemDataRole.UserRole + 1
ROLE_COUNT = Qt.ItemDataRole.UserRole + 2


class SpeedSparklineWidget(QWidget):
    """Paints a smooth real-time bandwidth sparkline with an Iris-to-Sky-Cyan gradient fill."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(42)
        self._samples: deque[float] = deque([0.0] * 32, maxlen=32)

    def push_speed(self, speed_bps: float) -> None:
        val = max(0.0, float(speed_bps))
        was_idle = max(self._samples, default=0.0) <= 0.0
        self._samples.append(val)
        if not (was_idle and val <= 0.0):
            self.update()

    def seed_demo_curve(self, peak_bps: float) -> None:
        """Populate a smooth realistic ramp curve when rendering previews or active bursts."""
        weights = [
            0.22, 0.28, 0.35, 0.31, 0.44, 0.52, 0.49, 0.61,
            0.68, 0.64, 0.74, 0.81, 0.77, 0.86, 0.91, 0.84,
            0.89, 0.94, 0.90, 0.96, 0.92, 0.88, 0.93, 0.97,
            0.95, 0.91, 0.94, 0.98, 0.96, 0.99, 0.97, 1.00,
        ]
        self._samples.clear()
        for w in weights:
            self._samples.append(peak_bps * w)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        is_dark = is_dark_theme_active()

        # Subtle baseline grid line
        base_color = QColor("#223049") if is_dark else QColor("#CBD5E1")
        painter.setPen(QPen(base_color, 1.0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(2.0, h - 4.0), QPointF(w - 2.0, h - 4.0))

        pts_raw = list(self._samples)
        peak = max(pts_raw) if pts_raw else 0.0
        if peak <= 0.0 or len(pts_raw) < 2:
            painter.end()
            return

        step_x = (w - 6.0) / (len(pts_raw) - 1)
        points: list[QPointF] = []
        for idx, val in enumerate(pts_raw):
            norm = min(1.0, val / (peak * 1.12))
            px = 3.0 + idx * step_x
            py = (h - 5.0) - norm * (h - 10.0)
            points.append(QPointF(px, py))

        line_path = QPainterPath(points[0])
        for i in range(1, len(points)):
            prev = points[i - 1]
            curr = points[i]
            mid_x = (prev.x() + curr.x()) * 0.5
            line_path.cubicTo(QPointF(mid_x, prev.y()), QPointF(mid_x, curr.y()), curr)

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(QPointF(points[-1].x(), h - 3.0))
        fill_path.lineTo(QPointF(points[0].x(), h - 3.0))
        fill_path.closeSubpath()

        grad = QLinearGradient(0.0, 0.0, 0.0, h)
        top_fill = QColor("#38BDF8" if is_dark else "#4F46E5")
        top_fill.setAlpha(95 if is_dark else 65)
        bot_fill = QColor("#6366F1")
        bot_fill.setAlpha(6)
        grad.setColorAt(0.0, top_fill)
        grad.setColorAt(1.0, bot_fill)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawPath(fill_path)

        stroke_color = QColor("#38BDF8" if is_dark else "#4F46E5")
        painter.setPen(QPen(stroke_color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)

        # Glowing tip dot on latest sample
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(stroke_color)
        painter.drawEllipse(points[-1], 3.0, 3.0)
        painter.end()


class SidebarItemDelegate(QStyledItemDelegate):
    """Paints navigation row with icon, label, left accent indicator, and right pill count badge."""

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        del option, index
        return QSize(180, 34)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        is_dark = is_dark_theme_active()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        rect = QRectF(option.rect).adjusted(6.0, 1.5, -6.0, -1.5)

        if selected:
            bg = QColor("#1D2B45") if is_dark else QColor("#E0E7FF")
            border = QColor("#3B4F78") if is_dark else QColor("#C7D2FE")
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, 8.0, 8.0)

            # Left luminous accent bar
            bar = QRectF(rect.left() + 2.0, rect.top() + 7.0, 3.0, rect.height() - 14.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#38BDF8" if is_dark else "#4F46E5"))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        elif hovered:
            bg = QColor("#172033") if is_dark else QColor("#E2E8F0")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, 8.0, 8.0)

        icon = index.data(Qt.ItemDataRole.DecorationRole)
        text_left = rect.left() + 12.0
        if icon is not None and not icon.isNull():
            icon_rect = QRectF(rect.left() + 11.0, rect.center().y() - 8.0, 16.0, 16.0)
            icon.paint(painter, icon_rect.toRect())
            text_left = rect.left() + 34.0

        title = str(index.data(ROLE_BASE_TITLE) or index.data(Qt.ItemDataRole.DisplayRole) or "")
        count = int(index.data(ROLE_COUNT) or 0)

        font = QFont(option.font)
        font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Medium)
        painter.setFont(font)

        fg = (
            QColor("#F8FAFC" if is_dark else "#1E1B4B")
            if selected
            else QColor("#CBD5E1" if is_dark else "#334155")
        )
        painter.setPen(fg)
        title_rect = QRectF(text_left, rect.top(), rect.width() - 68.0, rect.height())
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)

        if count > 0:
            badge_txt = str(count)
            badge_w = max(22.0, float(len(badge_txt) * 8 + 10))
            badge_rect = QRectF(
                rect.right() - badge_w - 8.0,
                rect.center().y() - 9.0,
                badge_w,
                18.0,
            )
            pill_bg = (
                QColor("#4F46E5")
                if selected
                else (QColor("#1E293B") if is_dark else QColor("#E2E8F0"))
            )
            pill_fg = (
                QColor("#FFFFFF")
                if selected
                else (QColor("#94A3B8") if is_dark else QColor("#475569"))
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pill_bg)
            painter.drawRoundedRect(badge_rect, 9.0, 9.0)

            small_font = QFont(option.font)
            small_font.setPointSizeF(max(8.5, option.font.pointSizeF() - 1.5))
            small_font.setWeight(QFont.Weight.Bold)
            painter.setFont(small_font)
            painter.setPen(pill_fg)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)

        painter.restore()


class CollapsibleSidebar(QFrame):
    """Left navigation rail with live bandwidth telemetry card, queue views, and library filters."""

    filter_changed = Signal(str, str)  # (filter_type: 'status' | 'category', value)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarFrame")
        self.setFixedWidth(234)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(6)

        # Live Bandwidth Telemetry Card
        self.telemetry_card = QFrame(self)
        self.telemetry_card.setObjectName("TelemetryCard")
        t_layout = QVBoxLayout(self.telemetry_card)
        t_layout.setContentsMargins(12, 10, 12, 10)
        t_layout.setSpacing(4)

        t_top = QHBoxLayout()
        lbl_live_tag = QLabel("THROUGHPUT", self.telemetry_card)
        lbl_live_tag.setObjectName("TelemetryCaption")
        t_top.addWidget(lbl_live_tag)
        t_top.addStretch(1)
        self.lbl_active_pill = QLabel("Idle", self.telemetry_card)
        self.lbl_active_pill.setObjectName("TelemetryActiveBadge")
        t_top.addWidget(self.lbl_active_pill)
        t_layout.addLayout(t_top)

        self.lbl_speed_hero = QLabel("0 B/s", self.telemetry_card)
        self.lbl_speed_hero.setObjectName("TelemetrySpeedValue")
        t_layout.addWidget(self.lbl_speed_hero)

        self.sparkline = SpeedSparklineWidget(self.telemetry_card)
        t_layout.addWidget(self.sparkline)
        layout.addWidget(self.telemetry_card)

        # Queue status section
        lbl_status = QLabel("QUEUE", self)
        lbl_status.setObjectName("SidebarSectionLabel")
        layout.addWidget(lbl_status)

        self.status_list = QListWidget(self)
        self.status_list.setObjectName("SidebarList")
        self.status_list.setItemDelegate(SidebarItemDelegate(self.status_list))
        self.status_list.setMouseTracking(True)
        self.status_list.setFixedHeight(144)
        for key, title, _glyph in STATUS_FILTERS:
            item = QListWidgetItem(title)
            item.setData(ROLE_FILTER, ("status", key))
            item.setData(ROLE_BASE_TITLE, title)
            item.setData(ROLE_COUNT, 0)
            self.status_list.addItem(item)
        layout.addWidget(self.status_list)

        # Categories section
        lbl_cat = QLabel("LIBRARY", self)
        lbl_cat.setObjectName("SidebarSectionLabel")
        layout.addWidget(lbl_cat)

        self.category_list = QListWidget(self)
        self.category_list.setObjectName("SidebarList")
        self.category_list.setItemDelegate(SidebarItemDelegate(self.category_list))
        self.category_list.setMouseTracking(True)
        for cat in CATEGORY_FILTERS:
            item = QListWidgetItem(cat)
            item.setData(ROLE_FILTER, ("category", cat))
            item.setData(ROLE_BASE_TITLE, cat)
            item.setData(ROLE_COUNT, 0)
            self.category_list.addItem(item)
        layout.addWidget(self.category_list, 1)

        self._last_status_counts: dict[str, int] = {}
        self._last_cat_counts: dict[str, int] = {}

        self.status_list.setCurrentRow(0)
        self.status_list.itemClicked.connect(self._on_status_clicked)
        self.category_list.itemClicked.connect(self._on_category_clicked)
        self.refresh_icons(is_dark=True)

    def refresh_icons(self, *, is_dark: bool) -> None:
        fg = "#94A3B8" if is_dark else "#475569"
        for idx, (_key, _title, glyph) in enumerate(STATUS_FILTERS):
            item = self.status_list.item(idx)
            if item is not None:
                item.setIcon(vector_icon(glyph, fg, 16))

        cat_palette = CATEGORY_PALETTE if is_dark else CATEGORY_PALETTE_LIGHT
        for idx, cat in enumerate(CATEGORY_FILTERS):
            item = self.category_list.item(idx)
            if item is not None:
                cat_fg, _ = cat_palette.get(cat, cat_palette["Other"])
                item.setIcon(vector_icon(category_glyph_name(cat), cat_fg, 16))

        self.status_list.viewport().update()
        self.category_list.viewport().update()
        self.sparkline.update()

    def update_telemetry(self, speed_text: str, total_speed_bps: float, active_count: int) -> None:
        if self.lbl_speed_hero.text() != speed_text:
            self.lbl_speed_hero.setText(speed_text)
        pill_text = f"{active_count} active" if active_count > 0 else "Idle"
        if self.lbl_active_pill.text() != pill_text:
            self.lbl_active_pill.setText(pill_text)
        self.sparkline.push_speed(total_speed_bps)

    def toggle_collapsed(self) -> None:
        self.setVisible(not self.isVisible())

    def _on_status_clicked(self, item: QListWidgetItem) -> None:
        self.category_list.clearSelection()
        kind, val = item.data(ROLE_FILTER)
        self.filter_changed.emit(kind, val)

    def _on_category_clicked(self, item: QListWidgetItem) -> None:
        self.status_list.clearSelection()
        kind, val = item.data(ROLE_FILTER)
        self.filter_changed.emit(kind, val)

    def update_counts(self, tasks: list[DownloadTask]) -> None:
        """Refresh live task counts on status and category rail items only when counts change."""
        counts_by_status = {
            "all": len(tasks),
            "downloading": sum(1 for t in tasks if t.status == DownloadStatus.DOWNLOADING),
            "queued": sum(
                1 for t in tasks if t.status in {DownloadStatus.QUEUED, DownloadStatus.PAUSED}
            ),
            "completed": sum(1 for t in tasks if t.status == DownloadStatus.COMPLETED),
        }

        raw_cat: dict[str, int] = {}
        for t in tasks:
            raw_cat[t.category] = raw_cat.get(t.category, 0) + 1
        counts_by_cat = {cat: raw_cat.get(cat, 0) for cat in CATEGORY_FILTERS}

        status_changed = counts_by_status != self._last_status_counts
        cat_changed = counts_by_cat != self._last_cat_counts
        if not status_changed and not cat_changed:
            return

        if status_changed:
            self._last_status_counts = counts_by_status
            for idx in range(self.status_list.count()):
                item = self.status_list.item(idx)
                _, key = item.data(ROLE_FILTER)
                base_title = item.data(ROLE_BASE_TITLE)
                cnt = counts_by_status.get(key, 0)
                item.setData(ROLE_COUNT, cnt)
                item.setText(f"{base_title} ({cnt})" if cnt > 0 else base_title)
            self.status_list.viewport().update()

        if cat_changed:
            self._last_cat_counts = counts_by_cat
            for idx in range(self.category_list.count()):
                item = self.category_list.item(idx)
                _, cat = item.data(ROLE_FILTER)
                base_title = item.data(ROLE_BASE_TITLE)
                cnt = counts_by_cat.get(cat, 0)
                item.setData(ROLE_COUNT, cnt)
                item.setText(f"{base_title} ({cnt})" if cnt > 0 else base_title)
            self.category_list.viewport().update()
