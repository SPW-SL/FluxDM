"""Collapsible left sidebar for status filters and auto-categorization folders."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask

STATUS_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "All Downloads"),
    ("downloading", "Downloading"),
    ("queued", "Queued"),
    ("completed", "Completed"),
)

CATEGORY_FILTERS: tuple[str, ...] = (
    "Videos",
    "Music",
    "Documents",
    "Compressed",
    "Programs",
    "Other",
)


class CollapsibleSidebar(QFrame):
    """Left navigation rail filtering downloads by Status or Category."""

    filter_changed = Signal(str, str)  # (filter_type: 'status' | 'category', value)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarFrame")
        self.setFixedWidth(200)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(2)

        lbl_status = QLabel("STATUS", self)
        lbl_status.setObjectName("SidebarSectionLabel")
        layout.addWidget(lbl_status)

        self.status_list = QListWidget(self)
        self.status_list.setObjectName("SidebarList")
        self.status_list.setFixedHeight(152)
        for key, title in STATUS_FILTERS:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, ("status", key))
            item.setData(Qt.ItemDataRole.UserRole + 1, title)
            self.status_list.addItem(item)
        layout.addWidget(self.status_list)

        lbl_cat = QLabel("CATEGORIES", self)
        lbl_cat.setObjectName("SidebarSectionLabel")
        layout.addWidget(lbl_cat)

        self.category_list = QListWidget(self)
        self.category_list.setObjectName("SidebarList")
        for cat in CATEGORY_FILTERS:
            item = QListWidgetItem(cat)
            item.setData(Qt.ItemDataRole.UserRole, ("category", cat))
            item.setData(Qt.ItemDataRole.UserRole + 1, cat)
            self.category_list.addItem(item)
        layout.addWidget(self.category_list, 1)

        self.status_list.setCurrentRow(0)
        self.status_list.itemClicked.connect(self._on_status_clicked)
        self.category_list.itemClicked.connect(self._on_category_clicked)

    def toggle_collapsed(self) -> None:
        self.setVisible(not self.isVisible())

    def _on_status_clicked(self, item: QListWidgetItem) -> None:
        self.category_list.clearSelection()
        kind, val = item.data(Qt.ItemDataRole.UserRole)
        self.filter_changed.emit(kind, val)

    def _on_category_clicked(self, item: QListWidgetItem) -> None:
        self.status_list.clearSelection()
        kind, val = item.data(Qt.ItemDataRole.UserRole)
        self.filter_changed.emit(kind, val)

    def update_counts(self, tasks: list[DownloadTask]) -> None:
        """Refresh live task counts next to each sidebar filter entry."""
        counts_by_status = {
            "all": len(tasks),
            "downloading": sum(1 for t in tasks if t.status == DownloadStatus.DOWNLOADING),
            "queued": sum(
                1 for t in tasks if t.status in {DownloadStatus.QUEUED, DownloadStatus.PAUSED}
            ),
            "completed": sum(1 for t in tasks if t.status == DownloadStatus.COMPLETED),
        }
        for idx in range(self.status_list.count()):
            item = self.status_list.item(idx)
            _, key = item.data(Qt.ItemDataRole.UserRole)
            base_title = item.data(Qt.ItemDataRole.UserRole + 1)
            cnt = counts_by_status.get(key, 0)
            item.setText(f"{base_title} ({cnt})" if cnt > 0 else base_title)

        counts_by_cat: dict[str, int] = {}
        for t in tasks:
            counts_by_cat[t.category] = counts_by_cat.get(t.category, 0) + 1

        for idx in range(self.category_list.count()):
            item = self.category_list.item(idx)
            _, cat = item.data(Qt.ItemDataRole.UserRole)
            base_title = item.data(Qt.ItemDataRole.UserRole + 1)
            cnt = counts_by_cat.get(cat, 0)
            item.setText(f"{base_title} ({cnt})" if cnt > 0 else base_title)
