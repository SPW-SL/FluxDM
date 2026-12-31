"""Tabbed Settings Modal: General, Categories, Media & Cookies, Scheduler, Browser, and Engines."""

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
from core.cookie_manager import clear_managed_cookies, cookie_store_summary
from core.models import AppSettings, CategoryRule, PostQueueAction
from db.repository import DownloadRepository
from ui.themes.theme_manager import style_button
from ui.workers import BinaryCheckWorker, track_background_worker
from utils.binaries import BinaryManager, BinaryStatus


class SettingsDialog(QDialog):
    """Comprehensive yet clutter-free settings dialog."""

    def __init__(
        self,
        repository: DownloadRepository,
        binary_manager: BinaryManager,
        *,
        initial_tab: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repo = repository
        self._binary_manager = binary_manager
        self._settings = repository.get_settings()
        self._categories = repository.get_categories()
        self._bin_worker: BinaryCheckWorker | None = None

        self.setWindowTitle("FluxDM Settings")
        self.setMinimumSize(660, 470)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, 1)

        self._tab_indices: dict[str, int] = {}
        self._build_general_tab()
        self._build_media_cookies_tab()
        self._build_categories_tab()
        self._build_scheduler_tab()
        self._build_browser_tab()
        self._build_engines_tab()

        if initial_tab and initial_tab in self._tab_indices:
            self.tabs.setCurrentIndex(self._tab_indices[initial_tab])

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        style_button(save_btn, "AccentButton")
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        cached = self._binary_manager.cached_statuses
        if cached is not None:
            self._populate_binary_table(cached)
        else:
            self._start_binary_scan(allow_network=False)

    # ------------------------------------------------------------------
    # Tab 1: General & Transfers
    # ------------------------------------------------------------------

    def _build_general_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(10)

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
        self.combo_theme.addItem("Dark Theme (Midnight Obsidian)", "dark")
        self.combo_theme.addItem("Light Theme (Alabaster Porcelain)", "light")
        idx = self.combo_theme.findData(self._settings.theme)
        self.combo_theme.setCurrentIndex(max(0, idx))
        form.addRow("Appearance Theme:", self.combo_theme)

        self.chk_tray = QCheckBox("Minimize to system tray when closing window", page)
        self.chk_tray.setChecked(self._settings.minimize_to_tray)
        form.addRow("System Tray:", self.chk_tray)

        self.chk_notify = QCheckBox("Show desktop notification when downloads complete", page)
        self.chk_notify.setChecked(self._settings.notify_on_complete)
        form.addRow("Notifications:", self.chk_notify)

        self._tab_indices["general"] = self.tabs.addTab(page, "General && Network")

    # ------------------------------------------------------------------
    # Tab 2: Media & Cookies (Resolves YouTube Sign-In / Bot Warning)
    # ------------------------------------------------------------------

    def _build_media_cookies_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(11)

        intro = QLabel(
            "When YouTube or other media hosts show 'Sign in to confirm you're not a bot', "
            "FluxDM can pass your signed-in browser cookies to yt-dlp (non-DRM streams only).",
            page,
        )
        intro.setWordWrap(True)
        form.addRow("Session Auth:", intro)

        self.combo_cookie_source = QComboBox(page)
        self.combo_cookie_source.addItem(
            "Auto (Browser Extension Sync or Custom cookies.txt)",
            "auto",
        )
        self.combo_cookie_source.addItem("Custom Netscape cookies.txt File", "file")
        self.combo_cookie_source.addItem("Read Directly from Browser Profile", "browser")
        self.combo_cookie_source.addItem("Disabled (Do Not Use Cookies)", "none")
        c_idx = self.combo_cookie_source.findData(self._settings.cookie_source)
        self.combo_cookie_source.setCurrentIndex(max(0, c_idx))
        self.combo_cookie_source.currentIndexChanged.connect(self._sync_cookie_controls)
        form.addRow("Cookie Mode:", self.combo_cookie_source)

        self.combo_cookie_browser = QComboBox(page)
        self.combo_cookie_browser.addItem("Firefox (Works while browser is open)", "firefox")
        self.combo_cookie_browser.addItem("Microsoft Edge", "edge")
        self.combo_cookie_browser.addItem("Google Chrome", "chrome")
        self.combo_cookie_browser.addItem("Brave", "brave")
        self.combo_cookie_browser.addItem("Chromium", "chromium")
        b_idx = self.combo_cookie_browser.findData(self._settings.cookie_browser)
        self.combo_cookie_browser.setCurrentIndex(max(0, b_idx))
        self.combo_cookie_browser.currentIndexChanged.connect(self._refresh_cookie_summary)
        form.addRow("Browser Profile:", self.combo_cookie_browser)

        file_row = QHBoxLayout()
        self.edit_cookie_file = QLineEdit(self._settings.cookie_file_path, page)
        self.edit_cookie_file.setPlaceholderText("Optional path to exported Netscape cookies.txt")
        self.edit_cookie_file.textChanged.connect(self._refresh_cookie_summary)
        file_row.addWidget(self.edit_cookie_file, 1)
        self.btn_browse_cookies = QPushButton("Browse...", page)
        self.btn_browse_cookies.clicked.connect(self._browse_cookie_file)
        file_row.addWidget(self.btn_browse_cookies)
        form.addRow("cookies.txt File:", file_row)

        status_row = QHBoxLayout()
        self.lbl_cookie_status = QLabel("", page)
        self.lbl_cookie_status.setWordWrap(True)
        status_row.addWidget(self.lbl_cookie_status, 1)
        self.btn_clear_cookies = QPushButton("Clear Synced Cookies", page)
        self.btn_clear_cookies.clicked.connect(self._clear_extension_cookies)
        status_row.addWidget(self.btn_clear_cookies)
        form.addRow("Active Store:", status_row)

        tip = QLabel(
            "Recommended on Windows 10/11: Open YouTube in Chrome/Edge/Firefox with the "
            "FluxDM Browser Extension installed and click 'Sync Media Cookies' (or right-click "
            "any video page → 'Send Page / Video Stream to FluxDM...'). This avoids Windows "
            "Chrome DPAPI database lock errors.",
            page,
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #64748b; font-size: 12px;")
        form.addRow("Quick Tip:", tip)

        self._sync_cookie_controls()
        self._tab_indices["cookies"] = self.tabs.addTab(page, "Media && Cookies")

    def _sync_cookie_controls(self) -> None:
        src = str(self.combo_cookie_source.currentData() or "auto")
        self.combo_cookie_browser.setEnabled(src == "browser")
        allow_file = src in {"auto", "file"}
        self.edit_cookie_file.setEnabled(allow_file)
        self.btn_browse_cookies.setEnabled(allow_file)
        self._refresh_cookie_summary()

    def _refresh_cookie_summary(self) -> None:
        preview_settings = AppSettings(
            cookie_source=str(self.combo_cookie_source.currentData() or "auto"),
            cookie_browser=str(self.combo_cookie_browser.currentData() or "firefox"),
            cookie_file_path=self.edit_cookie_file.text().strip(),
        )
        self.lbl_cookie_status.setText(cookie_store_summary(preview_settings))

    def _browse_cookie_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select Netscape cookies.txt File",
            self.edit_cookie_file.text(),
            "Cookie Files (*.txt);;All Files (*)",
        )
        if chosen:
            self.edit_cookie_file.setText(chosen)

    def _clear_extension_cookies(self) -> None:
        clear_managed_cookies()
        self._refresh_cookie_summary()

    # ------------------------------------------------------------------
    # Tab 3: Auto-Categorization Rules
    # ------------------------------------------------------------------

    def _build_categories_tab(self) -> None:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.addWidget(
            QLabel(
                "Edit target subfolder names and comma-separated file extensions per category:",
                page,
            )
        )

        self.cat_table = QTableWidget(len(self._categories), 3, page)
        self.cat_table.verticalHeader().setVisible(False)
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
        self._tab_indices["categories"] = self.tabs.addTab(page, "Categories")

    # ------------------------------------------------------------------
    # Tab 4: Queue Scheduler & Post-Download Action
    # ------------------------------------------------------------------

    def _build_scheduler_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(10)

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

        self._tab_indices["scheduler"] = self.tabs.addTab(page, "Scheduler && Power")

    # ------------------------------------------------------------------
    # Tab 5: Browser Extension Integration
    # ------------------------------------------------------------------

    def _build_browser_tab(self) -> None:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(10)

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

        self.lbl_bridge_guide = QLabel(page)
        self.lbl_bridge_guide.setWordWrap(True)
        form.addRow("How It Works:", self.lbl_bridge_guide)
        self.spin_bridge_port.valueChanged.connect(self._update_bridge_guide_text)
        self._update_bridge_guide_text(self._settings.browser_bridge_port)

        self._tab_indices["browser"] = self.tabs.addTab(page, "Browser Extension")

    def _update_bridge_guide_text(self, port: int) -> None:
        self.lbl_bridge_guide.setText(
            f"Endpoint: http://127.0.0.1:{port}/api/v1/ping\n\n"
            "Install the FluxDM Web Extension in Chrome / Edge / Brave / Firefox to "
            "automatically catch downloads, magnet/.torrent links, right-click media, "
            "and sync signed-in YouTube cookies directly to FluxDM."
        )

    # ------------------------------------------------------------------
    # Tab 6: Binary Manager (aria2c, yt-dlp, ffmpeg)
    # ------------------------------------------------------------------

    def _build_engines_tab(self) -> None:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)

        top = QHBoxLayout()
        self.lbl_bin_status = QLabel("Checking installed engines...", page)
        top.addWidget(self.lbl_bin_status, 1)

        self.btn_update_engines = QPushButton("Check / Update Engines", page)
        style_button(self.btn_update_engines, "AccentButton")
        self.btn_update_engines.clicked.connect(
            lambda: self._start_binary_scan(allow_network=True)
        )
        top.addWidget(self.btn_update_engines)
        layout.addLayout(top)

        self.bin_table = QTableWidget(3, 4, page)
        self.bin_table.verticalHeader().setVisible(False)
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

        self._tab_indices["engines"] = self.tabs.addTab(page, "Engines (Binaries)")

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
            self._binary_manager, allow_network=allow_network, parent=None
        )
        track_background_worker(worker)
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
            cookie_source=str(self.combo_cookie_source.currentData() or "auto"),
            cookie_browser=str(self.combo_cookie_browser.currentData() or "firefox"),
            cookie_file_path=self.edit_cookie_file.text().strip(),
        )

    def _save_and_accept(self) -> None:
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
            self._repo.save_category(
                CategoryRule(name=name, subfolder_name=sub, extensions=exts),
                sort_order=row,
            )

        self.accept()

    def done(self, result: int) -> None:
        if self._bin_worker is not None:
            for sig, slot in (
                (self._bin_worker.progress_message, self.lbl_bin_status.setText),
                (self._bin_worker.finished_check, self._populate_binary_table),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._bin_worker = None
        super().done(result)
