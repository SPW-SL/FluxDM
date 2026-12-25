"""Tabbed Settings Modal: General, Auto-Categorization, Scheduler & Power, and Binary Manager."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core.categorizer import normalize_extension
from core.models import AppSettings, CategoryRule, PostQueueAction
from db.repository import DownloadRepository
from ui.workers import BinaryCheckWorker
from utils.binaries import BinaryManager, BinaryStatus


class SettingsDialog(QDialog):
    """Comprehensive yet clutter-free settings dialog."""

    def __init__(
        self,
        repository: DownloadRepository,
        binary_manager: BinaryManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._binary_manager = binary_manager
        self._settings = repository.get_settings()
        self._categories = repository.get_categories()
        self._bin_worker: BinaryCheckWorker | None = None

        self.setWindowTitle("FluxDM Settings")
        self.setMinimumSize(620, 440)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        self._build_general_tab()
        self._build_categories_tab()
        self._build_scheduler_tab()
        self._build_browser_tab()
        self._build_engines_tab()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setObjectName("AccentButton")
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._start_binary_scan(allow_network=False)

    # ------------------------------------------------------------------
    # Tab 1: General & Transfers
    # ------------------------------------------------------------------

    def _build_general_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)

        dir_row = QHBoxLayout()
        self.edit_default_dir = QLineEdit(self._settings.default_download_dir, page)
        dir_row.addWidget(self.edit_default_dir, 1)
        btn_browse = QPushButton("Browse...", page)
        btn_browse.clicked.connect(self._browse_default_dir)
        dir_row.addWidget(btn_browse)
        form.addRow("Default Download Folder:", dir_row)

        self.chk_auto_categorize = QCheckBox(
            "Automatically sort files into category subfolders", page
        )
        self.chk_auto_categorize.setChecked(self._settings.auto_categorize)
        form.addRow("Auto-Categorization:", self.chk_auto_categorize)

        self.spin_concurrent = QSpinBox(page)
        self.spin_concurrent.setRange(1, 16)
        self.spin_concurrent.setValue(self._settings.max_concurrent_downloads)
        form.addRow("Max Concurrent Downloads:", self.spin_concurrent)

        self.spin_connections = QSpinBox(page)
        self.spin_connections.setRange(1, 16)
        self.spin_connections.setValue(self._settings.default_connections)
        form.addRow("Default Connections / File:", self.spin_connections)

        self.spin_global_limit = QSpinBox(page)
        self.spin_global_limit.setRange(0, 1_000_000)
        self.spin_global_limit.setSingleStep(256)
        self.spin_global_limit.setSpecialValueText("Unlimited")
        self.spin_global_limit.setSuffix(" KB/s")
        self.spin_global_limit.setValue(self._settings.global_speed_limit_kbps)
        form.addRow("Global Speed Limit:", self.spin_global_limit)

        self.combo_theme = QComboBox(page)
        self.combo_theme.addItem("System Default", "system")
        self.combo_theme.addItem("Dark Theme", "dark")
        self.combo_theme.addItem("Light Theme", "light")
        idx = self.combo_theme.findData(self._settings.theme)
        self.combo_theme.setCurrentIndex(max(0, idx))
        form.addRow("Appearance Theme:", self.combo_theme)

        self.chk_tray = QCheckBox("Minimize to system tray when closing window", page)
        self.chk_tray.setChecked(self._settings.minimize_to_tray)
        form.addRow("System Tray:", self.chk_tray)

        self.chk_notify = QCheckBox("Show desktop notification when downloads complete", page)
        self.chk_notify.setChecked(self._settings.notify_on_complete)
        form.addRow("Notifications:", self.chk_notify)

        self.tabs.addTab(page, "General & Network")

    # ------------------------------------------------------------------
    # Tab 2: Auto-Categorization Rules
    # ------------------------------------------------------------------

    def _build_categories_tab(self) -> None:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addWidget(
            QLabel(
                "Edit target subfolder names and comma-separated file extensions per category:",
                page,
            )
        )

        self.cat_table = QTableWidget(len(self._categories), 3, page)
        self.cat_table.setHorizontalHeaderLabels(["Category", "Subfolder", "Extensions"])
        header = self.cat_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)

        for row, rule in enumerate(self._categories):
            name_item = QTableWidgetItem(rule.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            sub_item = QTableWidgetItem(rule.subfolder_name)
            ext_item = QTableWidgetItem(", ".join(rule.extensions))
            if rule.name == "Other":
                ext_item.setFlags(ext_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.cat_table.setItem(row, 0, name_item)
            self.cat_table.setItem(row, 1, sub_item)
            self.cat_table.setItem(row, 2, ext_item)

        layout.addWidget(self.cat_table, 1)
        self.tabs.addTab(page, "Categories")

    # ------------------------------------------------------------------
    # Tab 3: Queue Scheduler & Post-Download Action
    # ------------------------------------------------------------------

    def _build_scheduler_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)

        self.chk_schedule = QCheckBox("Only run queued downloads during scheduled hours", page)
        self.chk_schedule.setChecked(self._settings.schedule_enabled)
        form.addRow("Enable Scheduler:", self.chk_schedule)

        self.time_start = QTimeEdit(
            QTime.fromString(self._settings.schedule_start_time, "HH:mm"), page
        )
        self.time_start.setDisplayFormat("HH:mm")
        form.addRow("Start Queue At:", self.time_start)

        self.time_stop = QTimeEdit(
            QTime.fromString(self._settings.schedule_stop_time, "HH:mm"), page
        )
        self.time_stop.setDisplayFormat("HH:mm")
        form.addRow("Pause Queue At:", self.time_stop)

        self.combo_post_action = QComboBox(page)
        self.combo_post_action.addItem("Do nothing", PostQueueAction.NONE.value)
        self.combo_post_action.addItem("Send desktop notification", PostQueueAction.NOTIFY.value)
        self.combo_post_action.addItem("Sleep computer", PostQueueAction.SLEEP.value)
        self.combo_post_action.addItem("Shutdown computer", PostQueueAction.SHUTDOWN.value)
        p_idx = self.combo_post_action.findData(self._settings.post_queue_action)
        self.combo_post_action.setCurrentIndex(max(0, p_idx))
        form.addRow("When Queue Finishes:", self.combo_post_action)

        self.tabs.addTab(page, "Scheduler & Power")

    # ------------------------------------------------------------------
    # Tab 4: Browser Extension Integration
    # ------------------------------------------------------------------

    def _build_browser_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)

        self.chk_browser_bridge = QCheckBox(
            "Enable local HTTP bridge for Chrome, Edge, Brave & Firefox extensions",
            page,
        )
        self.chk_browser_bridge.setChecked(self._settings.browser_integration_enabled)
        form.addRow("Browser Bridge:", self.chk_browser_bridge)

        self.spin_bridge_port = QSpinBox(page)
        self.spin_bridge_port.setRange(1024, 65535)
        self.spin_bridge_port.setValue(self._settings.browser_bridge_port)
        form.addRow("Local Loopback Port:", self.spin_bridge_port)

        guide = QLabel(
            "Endpoint: http://127.0.0.1:"
            f"{self._settings.browser_bridge_port}/api/v1/ping\n\n"
            "Install the FluxDM Web Extension in Chrome / Edge / Brave / Firefox to "
            "automatically catch downloads, right-click links, and send non-DRM page media "
            "directly to FluxDM.",
            page,
        )
        guide.setWordWrap(True)
        form.addRow("How It Works:", guide)

        self.tabs.addTab(page, "Browser Extension")

    # ------------------------------------------------------------------
    # Tab 4: Binary Manager (aria2c, yt-dlp, ffmpeg)
    # ------------------------------------------------------------------

    def _build_engines_tab(self) -> None:
        page = QWidget(self)
        layout = QVBoxLayout(page)

        top = QHBoxLayout()
        self.lbl_bin_status = QLabel("Checking installed engines...", page)
        top.addWidget(self.lbl_bin_status, 1)

        self.btn_update_engines = QPushButton("Check / Update Engines", page)
        self.btn_update_engines.setObjectName("AccentButton")
        self.btn_update_engines.clicked.connect(
            lambda: self._start_binary_scan(allow_network=True)
        )
        top.addWidget(self.btn_update_engines)
        layout.addLayout(top)

        self.bin_table = QTableWidget(3, 4, page)
        self.bin_table.setHorizontalHeaderLabels(["Engine", "Status", "Version", "Location / Notes"])
        b_header = self.bin_table.horizontalHeader()
        b_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        b_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.bin_table, 1)

        lbl_bin_dir = QLabel(
            f"Managed local bin folder: {self._binary_manager.local_bin_dir}", page
        )
        lbl_bin_dir.setWordWrap(True)
        layout.addWidget(lbl_bin_dir)

        self.tabs.addTab(page, "Engines (Binaries)")

    def _browse_default_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Default Download Folder", self.edit_default_dir.text()
        )
        if chosen:
            self.edit_default_dir.setText(chosen)

    def _start_binary_scan(self, *, allow_network: bool) -> None:
        if self._bin_worker is not None and self._bin_worker.isRunning():
            return
        self.btn_update_engines.setEnabled(False)
        worker = BinaryCheckWorker(
            self._binary_manager, allow_network=allow_network, parent=self
        )
        worker.progress_message.connect(self.lbl_bin_status.setText)
        worker.finished_check.connect(self._populate_binary_table)
        self._bin_worker = worker
        worker.start()

    def _populate_binary_table(self, statuses: dict[str, BinaryStatus]) -> None:
        self.btn_update_engines.setEnabled(True)
        self.bin_table.setRowCount(len(statuses))
        for row, (name, st) in enumerate(statuses.items()):
            state_txt = "Ready" if st.available else "Missing"
            ver_txt = st.version or "—"
            loc_txt = str(st.path) if st.path else st.message
            for col, val in enumerate((name, state_txt, ver_txt, loc_txt)):
                item = QTableWidgetItem(val)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.bin_table.setItem(row, col, item)
        self.lbl_bin_status.setText("Engine status verified.")

    def updated_settings(self) -> AppSettings:
        limit_val = int(self.spin_global_limit.value())
        return AppSettings(
            max_concurrent_downloads=int(self.spin_concurrent.value()),
            default_connections=int(self.spin_connections.value()),
            global_speed_limit_kbps=limit_val,
            speed_limit_enabled=(limit_val > 0 and self._settings.speed_limit_enabled)
            or (limit_val > 0 and self._settings.global_speed_limit_kbps == 0),
            default_download_dir=self.edit_default_dir.text().strip(),
            auto_categorize=self.chk_auto_categorize.isChecked(),
            clipboard_monitor=self._settings.clipboard_monitor,
            minimize_to_tray=self.chk_tray.isChecked(),
            notify_on_complete=self.chk_notify.isChecked(),
            theme=str(self.combo_theme.currentData() or "system"),
            schedule_enabled=self.chk_schedule.isChecked(),
            schedule_start_time=self.time_start.time().toString("HH:mm"),
            schedule_stop_time=self.time_stop.time().toString("HH:mm"),
            post_queue_action=str(
                self.combo_post_action.currentData() or PostQueueAction.NONE.value
            ),
            browser_integration_enabled=self.chk_browser_bridge.isChecked(),
            browser_bridge_port=int(self.spin_bridge_port.value()),
        )

    def _save_and_accept(self) -> None:
        if self._bin_worker is not None and self._bin_worker.isRunning():
            self._bin_worker.wait(1500)

        new_settings = self.updated_settings()
        self._repo.save_settings(new_settings)

        for row in range(self.cat_table.rowCount()):
            name_item = self.cat_table.item(row, 0)
            sub_item = self.cat_table.item(row, 1)
            ext_item = self.cat_table.item(row, 2)
            if not name_item or not sub_item or not ext_item:
                continue
            name = name_item.text().strip()
            sub = sub_item.text().strip() or name
            exts = [
                normalize_extension(part)
                for part in ext_item.text().split(",")
                if part.strip()
            ]
            self._repo.save_category(CategoryRule(name=name, subfolder_name=sub, extensions=exts), sort_order=row)

        self.accept()
