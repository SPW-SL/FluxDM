"""Main PySide6 v2.0 desktop window with floating workspace cards, live telemetry, and custom delegates."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask, PostQueueAction
from core.torrent_utils import is_magnet_uri, is_torrent_file_path
from core.updater import UpdateCheckResult
from core.version import __version__
from db.repository import DownloadRepository
from ui.clipboard_watcher import ClipboardToastBanner, ClipboardUrlWatcher, extract_first_http_url
from ui.details_drawer import DetailsDrawer
from ui.dialogs.about_dialog import AboutDialog
from ui.dialogs.add_url_dialog import AddUrlDialog
from ui.dialogs.batch_dialog import BatchDownloadDialog
from ui.dialogs.checksum_dialog import ChecksumDialog
from ui.dialogs.remove_dialog import RemoveChoice, RemoveDownloadDialog
from ui.dialogs.settings_dialog import SettingsDialog
from ui.dialogs.update_dialog import UpdateDialog
from ui.icons import brand_logo_pixmap
from ui.sidebar import CollapsibleSidebar
from ui.table_model import (
    COL_CONNECTIONS,
    COL_ETA,
    COL_NAME,
    COL_PROGRESS,
    COL_SIZE,
    COL_SPEED,
    COL_STATUS,
    ROLE_TASK,
    DownloadFilterProxyModel,
    DownloadTableModel,
    DownloadTableView,
    FileNameItemDelegate,
    MetricTextDelegate,
    ProgressBarDelegate,
    StatusBadgeDelegate,
    format_bytes,
    format_speed,
)
from ui.themes.theme_manager import ThemeManager, style_button
from ui.toolbar import MainToolBar
from ui.tray import TrayController
from ui.workers import (
    BinaryCheckWorker,
    EngineBridge,
    UpdateCheckWorker,
    shutdown_tracked_workers,
    track_background_worker,
)
from utils.binaries import BinaryManager, BinaryStatus
from utils.desktop import open_file_natively, reveal_in_file_manager
from utils.paths import get_asset_path
from utils.power import execute_post_queue_action

VIEW_TITLES: dict[str, str] = {
    "all": "All Downloads",
    "downloading": "Active Transfers",
    "queued": "Queued & Paused",
    "completed": "Completed Downloads",
}


class MainWindow(QMainWindow):
    """Modern card-layered desktop download manager window (FluxDM v2.0)."""

    def __init__(
        self,
        *,
        repository: DownloadRepository,
        binary_manager: BinaryManager | None = None,
        smoke_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._binary_manager = binary_manager or BinaryManager()
        self._smoke_mode = smoke_mode
        self._force_quit = smoke_mode
        self._theme_manager = ThemeManager()
        self._startup_bin_worker: BinaryCheckWorker | None = None
        self._startup_update_worker: UpdateCheckWorker | None = None
        self._latest_update_result: UpdateCheckResult | None = None
        self._active_add_dialog: AddUrlDialog | None = None
        self._active_view_label = "All Downloads"
        self._all_tasks_cache: list[DownloadTask] = []

        self.setWindowTitle(f"FluxDM v{__version__}")
        self.resize(1180, 700)
        self.setAcceptDrops(True)
        icon_file = get_asset_path("fluxdm.png")
        if icon_file is not None:
            self.setWindowIcon(QIcon(str(icon_file)))

        app = QApplication.instance()
        settings = self._repo.get_settings()
        if isinstance(app, QApplication):
            self._theme_manager.apply(app, settings.theme)

        # Background engine bridge (zero I/O on Qt thread)
        self.bridge = EngineBridge(
            repository=self._repo,
            binary_manager=self._binary_manager,
            enable_browser_server=not smoke_mode,
            parent=self,
        )

        # Unified Command Header Bar
        self.toolbar = MainToolBar(self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        # Central layout: Left Navigation Rail + Floating Workspace Canvas
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = CollapsibleSidebar(self)
        outer.addWidget(self.sidebar)

        right_canvas = QWidget(self)
        right_layout = QVBoxLayout(right_canvas)
        right_layout.setContentsMargins(14, 12, 14, 12)
        right_layout.setSpacing(10)

        self.clipboard_banner = ClipboardToastBanner(self)
        right_layout.addWidget(self.clipboard_banner)

        # Floating Main Workspace Card (Header Strip + Stacked Table / Empty State)
        self.workspace_card = QFrame(self)
        self.workspace_card.setObjectName("WorkspaceCard")
        card_layout = QVBoxLayout(self.workspace_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        self.workspace_header = QFrame(self.workspace_card)
        self.workspace_header.setObjectName("WorkspaceHeader")
        wh_layout = QHBoxLayout(self.workspace_header)
        wh_layout.setContentsMargins(16, 10, 16, 10)
        wh_layout.setSpacing(10)

        self.lbl_view_title = QLabel("All Downloads", self.workspace_header)
        self.lbl_view_title.setObjectName("ViewTitleLabel")
        wh_layout.addWidget(self.lbl_view_title)

        self.lbl_view_summary = QLabel("0 items", self.workspace_header)
        self.lbl_view_summary.setObjectName("ViewSummaryPill")
        wh_layout.addWidget(self.lbl_view_summary)
        wh_layout.addStretch(1)
        card_layout.addWidget(self.workspace_header)

        # Download Table & Proxy Model
        self.table_model = DownloadTableModel(self)
        self.proxy_model = DownloadFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)

        self.table_view = DownloadTableView(self.workspace_card)
        self.table_view.setModel(self.proxy_model)
        metric_delegate = MetricTextDelegate(self.table_view)
        self.table_view.setItemDelegateForColumn(COL_NAME, FileNameItemDelegate(self.table_view))
        self.table_view.setItemDelegateForColumn(COL_SIZE, metric_delegate)
        self.table_view.setItemDelegateForColumn(COL_PROGRESS, ProgressBarDelegate(self.table_view))
        self.table_view.setItemDelegateForColumn(COL_SPEED, metric_delegate)
        self.table_view.setItemDelegateForColumn(COL_ETA, metric_delegate)
        self.table_view.setItemDelegateForColumn(COL_CONNECTIONS, metric_delegate)
        self.table_view.setItemDelegateForColumn(COL_STATUS, StatusBadgeDelegate(self.table_view))
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setShowGrid(False)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.verticalHeader().setDefaultSectionSize(54)
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_SIZE, 92)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_PROGRESS, 195)
        header.setSectionResizeMode(COL_SPEED, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_SPEED, 100)
        header.setSectionResizeMode(COL_ETA, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_ETA, 96)
        header.setSectionResizeMode(COL_CONNECTIONS, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_CONNECTIONS, 88)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_STATUS, 126)

        # Welcoming Empty State Page
        self.empty_page = self._build_empty_state_widget()

        self.content_stack = QStackedWidget(self.workspace_card)
        self.content_stack.addWidget(self.table_view)
        self.content_stack.addWidget(self.empty_page)
        card_layout.addWidget(self.content_stack, 1)

        right_layout.addWidget(self.workspace_card, 1)

        # Docked Bottom Transfer Inspector Card
        self.details_drawer = DetailsDrawer(self)
        right_layout.addWidget(self.details_drawer)

        outer.addWidget(right_canvas, 1)

        self._build_status_bar()

        self.tray = TrayController(self)
        self.clipboard_watcher = ClipboardUrlWatcher(self)

        self._wire_signals()
        self._sync_toolbar_from_settings()
        self._refresh_theme_icons()

        self.bridge.start()
        if not smoke_mode:
            self._run_initial_binary_check()
            self._run_startup_update_check()

    def _build_empty_state_widget(self) -> QWidget:
        page = QWidget(self.workspace_card)
        vbox = QVBoxLayout(page)
        vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.setSpacing(10)

        logo = QLabel(page)
        logo.setPixmap(brand_logo_pixmap(48))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(logo)

        title = QLabel("Ready for high-speed downloads", page)
        title.setObjectName("EmptyStateTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(title)

        sub = QLabel(
            "Paste a direct file, video stream, magnet:? link, or drop a .torrent file to begin.",
            page,
        )
        sub.setObjectName("EmptyStateSubtitle")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.addWidget(sub)

        cta = QPushButton("+ New Download", page)
        style_button(cta, "AccentButton")
        cta.setFixedWidth(168)
        cta.setCursor(Qt.CursorShape.PointingHandCursor)
        cta.clicked.connect(lambda: self.open_add_url_dialog())

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(cta)
        btn_row.addStretch(1)
        vbox.addLayout(btn_row)
        return page

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.lbl_engine_info = QLabel("Engines: aria2c · yt-dlp · ffmpeg ready", self)
        sb.addWidget(self.lbl_engine_info)

        sb.addPermanentWidget(QLabel("Global Speed Cap:", self))
        self.spin_status_limit = QSpinBox(self)
        self.spin_status_limit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin_status_limit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.spin_status_limit.setRange(0, 1_000_000)
        self.spin_status_limit.setSingleStep(256)
        self.spin_status_limit.setSpecialValueText("Unlimited")
        self.spin_status_limit.setSuffix(" KB/s")
        self.spin_status_limit.setFixedWidth(114)
        self.spin_status_limit.setToolTip("Type a speed limit in KB/s (0 = Unlimited) or scroll mouse wheel")
        self.spin_status_limit.valueChanged.connect(self._on_status_speed_spin_changed)
        sb.addPermanentWidget(self.spin_status_limit)

        self.lbl_live_speed = QLabel("0 B/s  ·  0 active", self)
        self.lbl_live_speed.setStyleSheet("padding-left: 12px; padding-right: 8px; font-weight: 700;")
        sb.addPermanentWidget(self.lbl_live_speed)

    def _wire_signals(self) -> None:
        self.toolbar.toggle_sidebar_requested.connect(self.sidebar.toggle_collapsed)
        self.toolbar.add_url_requested.connect(lambda: self.open_add_url_dialog())
        self.toolbar.batch_requested.connect(self.open_batch_dialog)
        self.toolbar.resume_requested.connect(self._resume_selected_or_all)
        self.toolbar.pause_requested.connect(self._pause_selected_or_all)
        self.toolbar.remove_requested.connect(lambda: self._prompt_remove_tasks())
        self.toolbar.speed_limit_toggled.connect(self._on_speed_limit_toggled)
        self.toolbar.clipboard_monitor_toggled.connect(self._on_clipboard_toggled)
        self.toolbar.search_text_changed.connect(self._on_search_changed)
        self.toolbar.theme_cycle_requested.connect(self.toggle_theme_quick)
        self.toolbar.update_requested.connect(self.open_update_dialog)
        self.toolbar.settings_requested.connect(lambda: self.open_settings_dialog())
        self.toolbar.about_requested.connect(self.open_about_dialog)

        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self.open_add_url_dialog())
        QShortcut(
            QKeySequence("Ctrl+F"),
            self,
            activated=lambda: self.toolbar.search_edit.setFocus(),
        )
        QShortcut(
            QKeySequence(Qt.Key.Key_Delete),
            self,
            activated=lambda: self._prompt_remove_tasks(),
        )
        QShortcut(QKeySequence("F1"), self, activated=self.open_about_dialog)

        self.sidebar.filter_changed.connect(self._on_sidebar_filter_changed)
        self.table_view.clicked.connect(self._on_row_clicked)
        self.table_view.doubleClicked.connect(self._on_row_double_clicked)
        self.table_view.customContextMenuRequested.connect(self._show_table_context_menu)
        self.details_drawer.task_speed_limit_changed.connect(self.bridge.set_task_speed_limit)

        self.clipboard_watcher.url_detected.connect(self.clipboard_banner.offer_url)
        self.clipboard_banner.add_clicked.connect(self.open_add_url_dialog)

        self.tray.show_window_requested.connect(self._restore_from_tray)
        self.tray.resume_all_requested.connect(self.bridge.resume_all)
        self.tray.pause_all_requested.connect(self.bridge.pause_all)
        self.tray.check_updates_requested.connect(self._open_update_from_tray)
        self.tray.about_requested.connect(self._open_about_from_tray)
        self.tray.quit_requested.connect(self.quit_application)

        self.bridge.tasks_updated.connect(self._on_tasks_updated)
        self.bridge.aggregate_speed_changed.connect(self._on_aggregate_speed_changed)
        self.bridge.task_completed.connect(self._on_task_completed)
        self.bridge.queue_finished.connect(self._on_queue_finished)
        self.bridge.browser_url_caught.connect(self._on_browser_url_caught)
        self.bridge.browser_download_queued.connect(self._on_browser_download_queued)
        self.bridge.engine_error.connect(
            lambda msg: self.statusBar().showMessage(f"Engine error: {msg}", 6000)
        )

    def _on_browser_url_caught(self, url: str) -> None:
        self._restore_from_tray()
        self.open_add_url_dialog(url)

    def _on_browser_download_queued(self, label: str) -> None:
        self.statusBar().showMessage(f"Caught from Browser Extension: {label}", 5000)

    def _refresh_theme_icons(self) -> None:
        is_dark = self._theme_manager.is_dark
        self.toolbar.refresh_icons(is_dark=is_dark)
        self.sidebar.refresh_icons(is_dark=is_dark)
        self.details_drawer.refresh_icons(is_dark=is_dark)
        self.table_view.viewport().update()

    def toggle_theme_quick(self) -> None:
        """One-click header toggle switching smoothly between Midnight Obsidian and Alabaster."""
        next_mode = "light" if self._theme_manager.is_dark else "dark"
        settings = self._repo.get_settings()
        settings.theme = next_mode
        self._repo.save_settings(settings)

        app = QApplication.instance()
        if isinstance(app, QApplication):
            self._theme_manager.apply(app, next_mode)
        self._refresh_theme_icons()

    def _on_sidebar_filter_changed(self, kind: str, value: str) -> None:
        self._active_view_label = (
            VIEW_TITLES.get(value, value.capitalize()) if kind == "status" else value
        )
        self.proxy_model.set_sidebar_filter(kind, value)
        self._refresh_workspace_header()

    def _on_search_changed(self, text: str) -> None:
        self.proxy_model.set_search_query(text)
        self._refresh_workspace_header()

    def _refresh_workspace_header(self) -> None:
        visible_rows = self.proxy_model.rowCount()
        total_rows = len(self._all_tasks_cache)
        total_bytes = sum(t.total_bytes for t in self._all_tasks_cache if t.total_bytes > 0)
        done_count = sum(
            1 for t in self._all_tasks_cache if t.status == DownloadStatus.COMPLETED
        )

        if self.lbl_view_title.text() != self._active_view_label:
            self.lbl_view_title.setText(self._active_view_label)
        parts = [f"{visible_rows} item{'s' if visible_rows != 1 else ''}"]
        if total_bytes > 0:
            parts.append(f"{format_bytes(total_bytes)} total")
        if done_count > 0:
            parts.append(f"{done_count} completed")
        summary_text = "  ·  ".join(parts)
        if self.lbl_view_summary.text() != summary_text:
            self.lbl_view_summary.setText(summary_text)

        target_page = self.empty_page if (total_rows == 0 or visible_rows == 0) else self.table_view
        if self.content_stack.currentWidget() is not target_page:
            self.content_stack.setCurrentWidget(target_page)

    def _sync_toolbar_from_settings(self) -> None:
        settings = self._repo.get_settings()
        self.spin_status_limit.blockSignals(True)
        self.spin_status_limit.setValue(settings.global_speed_limit_kbps)
        self.spin_status_limit.blockSignals(False)

        self.toolbar.btn_speed_limit.blockSignals(True)
        self.toolbar.btn_speed_limit.setChecked(settings.speed_limit_enabled)
        self.toolbar.btn_speed_limit.blockSignals(False)

        self.toolbar.btn_clipboard.blockSignals(True)
        self.toolbar.btn_clipboard.setChecked(settings.clipboard_monitor)
        self.toolbar.btn_clipboard.blockSignals(False)
        self.clipboard_watcher.set_enabled(settings.clipboard_monitor)

    def _run_initial_binary_check(self) -> None:
        worker = BinaryCheckWorker(self._binary_manager, allow_network=False, parent=None)
        track_background_worker(worker)
        worker.finished_check.connect(self._on_initial_binaries_checked)
        self._startup_bin_worker = worker
        worker.start()

    def _on_initial_binaries_checked(self, statuses: dict[str, BinaryStatus]) -> None:
        parts = [
            f"{name}: {'Ready' if st.available else 'Fallback'}"
            for name, st in statuses.items()
        ]
        self.lbl_engine_info.setText("  ·  ".join(parts))

    def _run_startup_update_check(self) -> None:
        worker = UpdateCheckWorker(None)
        track_background_worker(worker)
        worker.check_finished.connect(self._on_startup_update_checked)
        self._startup_update_worker = worker
        worker.start()

    def _on_startup_update_checked(self, result: object) -> None:
        if isinstance(result, UpdateCheckResult):
            self._latest_update_result = result
            if result.update_available:
                self.toolbar.set_update_available(result.latest_version)
                self.statusBar().showMessage(
                    f"FluxDM v{result.latest_version} is available! Click 'Update' in the toolbar to upgrade.",
                    8000,
                )

    def _open_update_from_tray(self) -> None:
        self._restore_from_tray()
        self.open_update_dialog()

    def _open_about_from_tray(self) -> None:
        self._restore_from_tray()
        self.open_about_dialog()

    # ------------------------------------------------------------------
    # Drag-and-Drop (.torrent files, HTTP/HTTPS URLs, magnet:? links)
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime is not None and (mime.hasUrls() or mime.hasText()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime is None:
            return
        if mime.hasUrls():
            for qurl in mime.urls():
                if qurl.isLocalFile():
                    local_file = qurl.toLocalFile()
                    if is_torrent_file_path(local_file):
                        self.open_add_url_dialog(local_file)
                        event.acceptProposedAction()
                        return
                raw = qurl.toString()
                if raw.startswith(("http://", "https://")) or is_magnet_uri(raw):
                    self.open_add_url_dialog(raw)
                    event.acceptProposedAction()
                    return
        if mime.hasText():
            extracted = extract_first_http_url(mime.text())
            if extracted:
                self.open_add_url_dialog(extracted)
                event.acceptProposedAction()

    # ------------------------------------------------------------------
    # Dialog Workflows
    # ------------------------------------------------------------------

    def open_add_url_dialog(self, initial_url: str = "") -> None:
        if self._active_add_dialog is not None and self._active_add_dialog.isVisible():
            if initial_url.strip():
                self._active_add_dialog.set_target_url(initial_url)
            self._active_add_dialog.raise_()
            self._active_add_dialog.activateWindow()
            return

        settings = self._repo.get_settings()
        dlg = AddUrlDialog(
            self.bridge,
            settings,
            initial_url=initial_url,
            on_open_cookie_settings=lambda: self.open_settings_dialog(initial_tab="cookies"),
            parent=self,
        )
        self._active_add_dialog = dlg
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.clipboard_watcher.ignore_url(dlg.edit_url.text())
                dlg.enqueue_into_bridge()
        finally:
            self._active_add_dialog = None

    def open_batch_dialog(self) -> None:
        settings = self._repo.get_settings()
        dlg = BatchDownloadDialog(settings, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            urls = dlg.urls()
            for u in urls:
                self.clipboard_watcher.ignore_url(u)
            self.bridge.add_batch_urls(
                urls,
                save_dir=dlg.custom_save_dir(),
                connections=dlg.connections(),
            )

    def open_settings_dialog(self, *, initial_tab: str = "") -> None:
        dlg = SettingsDialog(
            self._repo,
            self._binary_manager,
            initial_tab=initial_tab,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            settings = self._repo.get_settings()
            app = QApplication.instance()
            if isinstance(app, QApplication):
                self._theme_manager.apply(app, settings.theme)
            self._sync_toolbar_from_settings()
            self._refresh_theme_icons()
            self.bridge.reload_settings_and_categories()

    def open_update_dialog(self) -> None:
        dlg = UpdateDialog(
            initial_result=self._latest_update_result,
            on_quit_for_update=self.quit_application,
            parent=self,
        )
        dlg.exec()

    def open_about_dialog(self) -> None:
        dlg = AboutDialog(
            bridge_port=self.bridge.browser_bridge_port,
            parent=self,
        )
        dlg.check_updates_requested.connect(self.open_update_dialog)
        dlg.exec()

    def open_checksum_dialog(self, task: DownloadTask) -> None:
        if not task.target_path.is_file():
            QMessageBox.warning(
                self,
                "File Not Found",
                f"Cannot compute checksum because file does not exist (or is a multi-file folder):\n{task.target_path}",
            )
            return

        def _persist_sha256(sha_hex: str) -> None:
            self._repo.update_progress(task.id, checksum_sha256=sha_hex)

        dlg = ChecksumDialog(
            task.target_path,
            on_sha256_computed=_persist_sha256,
            parent=self,
        )
        dlg.exec()

    # ------------------------------------------------------------------
    # Table Selection, Context Menu, and Speed Controls
    # ------------------------------------------------------------------

    def selected_tasks(self) -> list[DownloadTask]:
        sel_model = self.table_view.selectionModel()
        if sel_model is None:
            return []
        tasks: list[DownloadTask] = []
        for proxy_idx in sel_model.selectedRows():
            src_idx = self.proxy_model.mapToSource(proxy_idx)
            task = self.table_model.task_at(src_idx.row())
            if task is not None:
                tasks.append(task)
        return tasks

    def _resume_selected_or_all(self) -> None:
        tasks = self.selected_tasks()
        if tasks:
            self.bridge.resume_tasks([t.id for t in tasks])
        else:
            self.bridge.resume_all()

    def _pause_selected_or_all(self) -> None:
        tasks = self.selected_tasks()
        if tasks:
            self.bridge.pause_tasks([t.id for t in tasks])
        else:
            self.bridge.pause_all()

    def _execute_remove_tasks(self, tasks: list[DownloadTask], *, delete_files: bool) -> None:
        if not tasks:
            return
        ids = [t.id for t in tasks]
        if self.details_drawer.current_task_id in ids:
            self.details_drawer.hide()
        self.bridge.remove_tasks(ids, delete_files=delete_files)

    def _prompt_remove_tasks(
        self,
        explicit_tasks: list[DownloadTask] | None = None,
        *,
        default_delete_files: bool = False,
    ) -> None:
        target_tasks = explicit_tasks if explicit_tasks is not None else self.selected_tasks()
        if not target_tasks:
            self.statusBar().showMessage("Select one or more downloads to remove.", 3500)
            return

        dlg = RemoveDownloadDialog(
            target_tasks,
            default_delete_files=default_delete_files,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.choice == RemoveChoice.TASK_ONLY:
            self._execute_remove_tasks(target_tasks, delete_files=False)
        elif dlg.choice == RemoveChoice.TASK_AND_FILES:
            self._execute_remove_tasks(target_tasks, delete_files=True)

    def _on_row_clicked(self, proxy_index: object) -> None:
        src_idx = self.proxy_model.mapToSource(proxy_index)  # type: ignore[arg-type]
        task = self.table_model.task_at(src_idx.row())
        if task is not None:
            self.details_drawer.show_task(task)

    def _on_row_double_clicked(self, proxy_index: object) -> None:
        src_idx = self.proxy_model.mapToSource(proxy_index)  # type: ignore[arg-type]
        task = self.table_model.task_at(src_idx.row())
        if task is None:
            return
        if task.status == DownloadStatus.COMPLETED and task.target_path.exists():
            open_file_natively(task.target_path)
        else:
            self.details_drawer.show_task(task)

    def _show_table_context_menu(self, pos: QPoint) -> None:
        idx = self.table_view.indexAt(pos)
        if not idx.isValid():
            return
        task = idx.data(ROLE_TASK)
        if not isinstance(task, DownloadTask):
            return

        selected = self.selected_tasks()
        target_tasks = selected if any(t.id == task.id for t in selected) else [task]

        menu = QMenu(self)

        act_resume = QAction("Resume Transfer", self)
        act_resume.setEnabled(task.status in {DownloadStatus.PAUSED, DownloadStatus.FAILED})
        act_resume.triggered.connect(lambda: self.bridge.resume_tasks([t.id for t in target_tasks]))
        menu.addAction(act_resume)

        act_pause = QAction("Pause Transfer", self)
        act_pause.setEnabled(task.status in {DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED})
        act_pause.triggered.connect(lambda: self.bridge.pause_tasks([t.id for t in target_tasks]))
        menu.addAction(act_pause)

        menu.addSeparator()

        act_open = QAction("Open File / Folder", self)
        act_open.setEnabled(task.status == DownloadStatus.COMPLETED and task.target_path.exists())
        act_open.triggered.connect(lambda: open_file_natively(task.target_path))
        menu.addAction(act_open)

        act_folder = QAction("Reveal in Folder", self)
        act_folder.triggered.connect(
            lambda: reveal_in_file_manager(
                task.target_path if task.target_path.exists() else Path(task.save_dir)
            )
        )
        menu.addAction(act_folder)

        act_checksum = QAction("Verify Checksum (SHA-256 / MD5)...", self)
        act_checksum.setEnabled(
            task.status == DownloadStatus.COMPLETED and task.target_path.is_file()
        )
        act_checksum.triggered.connect(lambda: self.open_checksum_dialog(task))
        menu.addAction(act_checksum)

        menu.addSeparator()

        act_remove = QAction("Remove Task Only (Keep File)...", self)
        act_remove.triggered.connect(
            lambda: self._prompt_remove_tasks(target_tasks, default_delete_files=False)
        )
        menu.addAction(act_remove)

        act_delete = QAction("Remove Task && Delete File(s)...", self)
        act_delete.triggered.connect(
            lambda: self._prompt_remove_tasks(target_tasks, default_delete_files=True)
        )
        menu.addAction(act_delete)

        menu.exec(self.table_view.viewport().mapToGlobal(pos))

    def _on_speed_limit_toggled(self, enabled: bool) -> None:
        kbps = int(self.spin_status_limit.value())
        if enabled and kbps == 0:
            kbps = 1024
            self.spin_status_limit.blockSignals(True)
            self.spin_status_limit.setValue(kbps)
            self.spin_status_limit.blockSignals(False)
        self.bridge.set_global_speed_limit(enabled=enabled, kbps=kbps)

    def _on_status_speed_spin_changed(self, kbps: int) -> None:
        enabled = kbps > 0
        self.toolbar.btn_speed_limit.blockSignals(True)
        self.toolbar.btn_speed_limit.setChecked(enabled)
        self.toolbar.btn_speed_limit.blockSignals(False)
        self.bridge.set_global_speed_limit(enabled=enabled, kbps=kbps)

    def _on_clipboard_toggled(self, enabled: bool) -> None:
        settings = self._repo.get_settings()
        settings.clipboard_monitor = enabled
        self._repo.save_settings(settings)
        self.clipboard_watcher.set_enabled(enabled)

    # ------------------------------------------------------------------
    # Live Engine Event Handlers & Window Lifecycle
    # ------------------------------------------------------------------

    def _restore_selected_ids(self, selected_ids: set[str], v_scroll: int) -> None:
        sel_model = self.table_view.selectionModel()
        if sel_model is not None and selected_ids:
            selection = QItemSelection()
            last_col = max(0, self.proxy_model.columnCount() - 1)
            for proxy_row in range(self.proxy_model.rowCount()):
                p_idx = self.proxy_model.index(proxy_row, 0)
                task = p_idx.data(ROLE_TASK)
                if isinstance(task, DownloadTask) and task.id in selected_ids:
                    selection.select(p_idx, self.proxy_model.index(proxy_row, last_col))
            if not selection.isEmpty():
                sel_model.select(
                    selection,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
        vbar = self.table_view.verticalScrollBar()
        if vbar is not None and v_scroll > 0:
            vbar.setValue(min(v_scroll, vbar.maximum()))

    def _on_tasks_updated(self, tasks: list[DownloadTask]) -> None:
        ids_changed = [t.id for t in self._all_tasks_cache] != [t.id for t in tasks]
        selected_ids = {t.id for t in self.selected_tasks()} if ids_changed else set()
        vbar = self.table_view.verticalScrollBar()
        v_scroll = vbar.value() if (ids_changed and vbar is not None) else 0

        self._all_tasks_cache = list(tasks)
        self.table_model.update_tasks(tasks)
        if ids_changed and (selected_ids or v_scroll > 0):
            self._restore_selected_ids(selected_ids, v_scroll)

        self.sidebar.update_counts(tasks)
        self._refresh_workspace_header()

        drawer_tid = self.details_drawer.current_task_id
        if drawer_tid and self.details_drawer.isVisible():
            updated = self.table_model.task_by_id(drawer_tid)
            if updated is not None:
                self.details_drawer.show_task(updated)

    def _on_aggregate_speed_changed(self, total_speed_bps: float, active_count: int) -> None:
        speed_txt = format_speed(total_speed_bps) if total_speed_bps > 0 else "0 B/s"
        live_label = f"{speed_txt}  ·  {active_count} active"
        if self.lbl_live_speed.text() != live_label:
            self.lbl_live_speed.setText(live_label)
        self.sidebar.update_telemetry(speed_txt, total_speed_bps, active_count)
        self.tray.update_transfer_speed(total_speed_bps, active_count)

    def _on_task_completed(self, task: DownloadTask) -> None:
        settings = self._repo.get_settings()
        if settings.notify_on_complete:
            self.tray.notify("Download Complete", f"{task.file_name} saved to {task.save_dir}")
        self.statusBar().showMessage(f"Completed: {task.file_name}", 5000)

    def _on_queue_finished(self) -> None:
        settings = self._repo.get_settings()
        action = settings.post_queue_action
        if action == PostQueueAction.NOTIFY.value:
            self.tray.notify("Queue Finished", "All queued downloads have completed.")
        elif action in {PostQueueAction.SLEEP.value, PostQueueAction.SHUTDOWN.value}:
            self.tray.notify("Queue Finished", f"Executing scheduled action: {action}...")
            execute_post_queue_action(action, dry_run=self._smoke_mode)

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_application(self) -> None:
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        settings = self._repo.get_settings()
        if not self._force_quit and settings.minimize_to_tray and self.tray.is_available:
            event.ignore()
            self.hide()
            self.tray.notify("FluxDM Running in Tray", "Downloads continue in the background.")
            return

        # Dismiss visible window & tray icon immediately before awaiting background shutdown
        self.tray.hide()
        self.hide()
        app = QApplication.instance()
        if app is not None:
            app.processEvents()

        if self._startup_bin_worker is not None:
            try:
                self._startup_bin_worker.finished_check.disconnect(self._on_initial_binaries_checked)
            except (RuntimeError, TypeError):
                pass
            self._startup_bin_worker = None
        if self._startup_update_worker is not None:
            try:
                self._startup_update_worker.check_finished.disconnect(self._on_startup_update_checked)
            except (RuntimeError, TypeError):
                pass
            self._startup_update_worker = None

        self.bridge.shutdown()
        shutdown_tracked_workers(timeout_ms=600)
        event.accept()
