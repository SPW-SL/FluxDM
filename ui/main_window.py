"""Main PySide6 desktop window assembling Toolbar, Sidebar, Table, Details Drawer, and Tray."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from core.models import DownloadStatus, DownloadTask, PostQueueAction
from db.repository import DownloadRepository
from ui.clipboard_watcher import ClipboardToastBanner, ClipboardUrlWatcher
from ui.details_drawer import DetailsDrawer
from ui.dialogs.add_url_dialog import AddUrlDialog
from ui.dialogs.batch_dialog import BatchDownloadDialog
from ui.dialogs.checksum_dialog import ChecksumDialog
from ui.dialogs.settings_dialog import SettingsDialog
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
    ProgressBarDelegate,
    format_speed,
)
from ui.themes.theme_manager import ThemeManager
from ui.toolbar import MainToolBar
from ui.tray import TrayController
from ui.workers import BinaryCheckWorker, EngineBridge
from utils.binaries import BinaryManager, BinaryStatus
from utils.desktop import open_file_natively, reveal_in_file_manager
from utils.paths import get_asset_path
from utils.power import execute_post_queue_action


class MainWindow(QMainWindow):
    """Minimalist, responsive IDM-inspired desktop download manager window."""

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

        self.setWindowTitle("FluxDM — Download Manager")
        self.resize(1100, 660)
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
            parent=self,
        )

        # Top Toolbar
        self.toolbar = MainToolBar(self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        # Central layout: Left Sidebar + Right (Clipboard Banner + Table + Bottom Drawer)
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = CollapsibleSidebar(self)
        outer.addWidget(self.sidebar)

        right_pane = QWidget(self)
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.clipboard_banner = ClipboardToastBanner(self)
        right_layout.addWidget(self.clipboard_banner)

        # Main Download Table
        self.table_model = DownloadTableModel(self)
        self.proxy_model = DownloadFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)

        self.table_view = QTableView(self)
        self.table_view.setModel(self.proxy_model)
        self.table_view.setItemDelegateForColumn(COL_PROGRESS, ProgressBarDelegate(self.table_view))
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setShowGrid(False)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.verticalHeader().setDefaultSectionSize(38)
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
        self.table_view.setColumnWidth(COL_PROGRESS, 155)
        header.setSectionResizeMode(COL_SPEED, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_ETA, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_CONNECTIONS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)

        right_layout.addWidget(self.table_view, 1)

        # Slim Bottom Details Drawer
        self.details_drawer = DetailsDrawer(self)
        right_layout.addWidget(self.details_drawer)

        outer.addWidget(right_pane, 1)

        # Status Bar with live transfer speed, engine status, and global speed limit spinbox
        self._build_status_bar()

        # System Tray & Clipboard Watcher
        self.tray = TrayController(self)
        self.clipboard_watcher = ClipboardUrlWatcher(self)

        self._wire_signals()
        self._sync_toolbar_from_settings()

        # Start async download engine loop and non-blocking first-launch binary scan
        self.bridge.start()
        if not smoke_mode:
            self._run_initial_binary_check()

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.lbl_engine_info = QLabel("Engines: Ready", self)
        sb.addWidget(self.lbl_engine_info)

        sb.addPermanentWidget(QLabel("Global Limit:", self))
        self.spin_status_limit = QSpinBox(self)
        self.spin_status_limit.setRange(0, 1_000_000)
        self.spin_status_limit.setSingleStep(256)
        self.spin_status_limit.setSpecialValueText("Unlimited")
        self.spin_status_limit.setSuffix(" KB/s")
        self.spin_status_limit.valueChanged.connect(self._on_status_speed_spin_changed)
        sb.addPermanentWidget(self.spin_status_limit)

        self.lbl_live_speed = QLabel("Speed: 0 B/s  |  Active: 0", self)
        self.lbl_live_speed.setStyleSheet("padding-left: 12px; padding-right: 6px; font-weight: 600;")
        sb.addPermanentWidget(self.lbl_live_speed)

    def _wire_signals(self) -> None:
        # Toolbar
        self.toolbar.toggle_sidebar_requested.connect(self.sidebar.toggle_collapsed)
        self.toolbar.add_url_requested.connect(lambda: self.open_add_url_dialog())
        self.toolbar.batch_requested.connect(self.open_batch_dialog)
        self.toolbar.resume_requested.connect(self._resume_selected_or_all)
        self.toolbar.pause_requested.connect(self._pause_selected_or_all)
        self.toolbar.remove_requested.connect(lambda: self._remove_selected(delete_files=False))
        self.toolbar.speed_limit_toggled.connect(self._on_speed_limit_toggled)
        self.toolbar.clipboard_monitor_toggled.connect(self._on_clipboard_toggled)
        self.toolbar.settings_requested.connect(self.open_settings_dialog)

        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self.open_add_url_dialog())

        # Sidebar & Table
        self.sidebar.filter_changed.connect(self.proxy_model.set_sidebar_filter)
        self.table_view.clicked.connect(self._on_row_clicked)
        self.table_view.doubleClicked.connect(self._on_row_double_clicked)
        self.table_view.customContextMenuRequested.connect(self._show_table_context_menu)
        self.details_drawer.task_speed_limit_changed.connect(self.bridge.set_task_speed_limit)

        # Clipboard
        self.clipboard_watcher.url_detected.connect(self.clipboard_banner.offer_url)
        self.clipboard_banner.add_clicked.connect(self.open_add_url_dialog)

        # Tray
        self.tray.show_window_requested.connect(self._restore_from_tray)
        self.tray.resume_all_requested.connect(self.bridge.resume_all)
        self.tray.pause_all_requested.connect(self.bridge.pause_all)
        self.tray.quit_requested.connect(self.quit_application)

        # EngineBridge signals
        self.bridge.tasks_updated.connect(self._on_tasks_updated)
        self.bridge.aggregate_speed_changed.connect(self._on_aggregate_speed_changed)
        self.bridge.task_completed.connect(self._on_task_completed)
        self.bridge.queue_finished.connect(self._on_queue_finished)
        self.bridge.engine_error.connect(
            lambda msg: self.statusBar().showMessage(f"Engine error: {msg}", 6000)
        )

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
        worker = BinaryCheckWorker(self._binary_manager, allow_network=False, parent=self)
        worker.finished_check.connect(self._on_initial_binaries_checked)
        self._startup_bin_worker = worker
        worker.start()

    def _on_initial_binaries_checked(self, statuses: dict[str, BinaryStatus]) -> None:
        parts = [
            f"{name}: {'OK' if st.available else 'Fallback/Missing'}"
            for name, st in statuses.items()
        ]
        self.lbl_engine_info.setText("  |  ".join(parts))

    # ------------------------------------------------------------------
    # Dialog Workflows
    # ------------------------------------------------------------------

    def open_add_url_dialog(self, initial_url: str = "") -> None:
        settings = self._repo.get_settings()
        dlg = AddUrlDialog(
            self.bridge,
            settings,
            initial_url=initial_url,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.clipboard_watcher.ignore_url(dlg.edit_url.text())
            dlg.enqueue_into_bridge()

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

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self._repo, self._binary_manager, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            settings = self._repo.get_settings()
            app = QApplication.instance()
            if isinstance(app, QApplication):
                self._theme_manager.apply(app, settings.theme)
            self._sync_toolbar_from_settings()
            self.bridge.reload_settings_and_categories()

    def open_checksum_dialog(self, task: DownloadTask) -> None:
        if not task.target_path.is_file():
            QMessageBox.warning(
                self,
                "File Not Found",
                f"Cannot compute checksum because file does not exist:\n{task.target_path}",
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

    def _remove_selected(self, *, delete_files: bool) -> None:
        tasks = self.selected_tasks()
        if not tasks:
            return
        ids = [t.id for t in tasks]
        if self.details_drawer.current_task_id in ids:
            self.details_drawer.hide()
        self.bridge.remove_tasks(ids, delete_files=delete_files)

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
        if task.status == DownloadStatus.COMPLETED and task.target_path.is_file():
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

        menu = QMenu(self)

        act_resume = QAction("Resume", self)
        act_resume.setEnabled(task.status in {DownloadStatus.PAUSED, DownloadStatus.FAILED})
        act_resume.triggered.connect(lambda: self.bridge.resume_tasks([task.id]))
        menu.addAction(act_resume)

        act_pause = QAction("Pause", self)
        act_pause.setEnabled(task.status in {DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED})
        act_pause.triggered.connect(lambda: self.bridge.pause_tasks([task.id]))
        menu.addAction(act_pause)

        menu.addSeparator()

        act_open = QAction("Open File", self)
        act_open.setEnabled(task.status == DownloadStatus.COMPLETED and task.target_path.is_file())
        act_open.triggered.connect(lambda: open_file_natively(task.target_path))
        menu.addAction(act_open)

        act_folder = QAction("Open Containing Folder", self)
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

        act_remove = QAction("Remove from List", self)
        act_remove.triggered.connect(lambda: self._remove_selected(delete_files=False))
        menu.addAction(act_remove)

        act_delete = QAction("Remove & Delete File from Disk", self)
        act_delete.triggered.connect(lambda: self._remove_selected(delete_files=True))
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

    def _on_tasks_updated(self, tasks: list[DownloadTask]) -> None:
        self.table_model.update_tasks(tasks)
        self.sidebar.update_counts(tasks)
        drawer_tid = self.details_drawer.current_task_id
        if drawer_tid and self.details_drawer.isVisible():
            updated = self.table_model.task_by_id(drawer_tid)
            if updated is not None:
                self.details_drawer.show_task(updated)

    def _on_aggregate_speed_changed(self, total_speed_bps: float, active_count: int) -> None:
        speed_txt = format_speed(total_speed_bps) if total_speed_bps > 0 else "0 B/s"
        self.lbl_live_speed.setText(f"Speed: {speed_txt}  |  Active: {active_count}")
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

        if self._startup_bin_worker is not None and self._startup_bin_worker.isRunning():
            self._startup_bin_worker.wait(1000)
        self.tray.hide()
        self.bridge.shutdown()
        event.accept()
