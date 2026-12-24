"""Headless PySide6 v2.0 UI tests (QT_QPA_PLATFORM=offscreen) via pytest-qt."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.models import (
    DownloadStatus,
    DownloadTask,
    MediaMetadata,
    PlaylistEntryInfo,
    SegmentInfo,
)
from db.repository import DownloadRepository
from ui.clipboard_watcher import ClipboardToastBanner, extract_first_http_url
from ui.dialogs.batch_dialog import BatchDownloadDialog, parse_url_lines
from ui.dialogs.checksum_dialog import ChecksumDialog
from ui.dialogs.video_picker_dialog import VideoPickerDialog
from ui.icons import brand_logo_pixmap, vector_icon
from ui.main_window import MainWindow
from ui.themes.theme_manager import ThemeManager


def test_vector_icons_and_brand_logo_render_cleanly(qtbot: object) -> None:
    del qtbot
    ico = vector_icon("download", "#38BDF8", 18)
    assert not ico.isNull()
    logo = brand_logo_pixmap(28)
    assert not logo.isNull()


def test_main_window_v2_search_filters_sparkline_drawer_and_themes(
    qtbot: object,
    repository: DownloadRepository,
    tmp_path: Path,
) -> None:
    t1 = DownloadTask(
        url="https://example.com/movie.mkv",
        file_name="movie.mkv",
        save_dir=tmp_path,
        category="Videos",
        status=DownloadStatus.DOWNLOADING,
        total_bytes=10_000,
        downloaded_bytes=5_000,
        segments=[
            SegmentInfo(0, 0, 4999, 5000, "completed"),
            SegmentInfo(1, 5000, 9999, 0, "downloading"),
        ],
    )
    t2 = DownloadTask(
        url="https://example.com/manual.pdf",
        file_name="manual.pdf",
        save_dir=tmp_path,
        category="Documents",
        status=DownloadStatus.COMPLETED,
        total_bytes=2_000,
        downloaded_bytes=2_000,
    )
    repository.upsert_download(t1)
    repository.upsert_download(t2)

    window = MainWindow(repository=repository, smoke_mode=True)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    window.show()

    # Empty state switches to table view once tasks arrive
    window._on_tasks_updated([])
    assert window.content_stack.currentWidget() is window.empty_page

    window._on_tasks_updated([t1, t2])
    window._on_aggregate_speed_changed(12_500_000.0, 1)
    assert window.content_stack.currentWidget() is window.table_view
    assert window.proxy_model.rowCount() == 2

    # Instant header live search filter
    window.toolbar.search_edit.setText("manual")
    assert window.proxy_model.rowCount() == 1
    window.toolbar.search_edit.clear()
    assert window.proxy_model.rowCount() == 2

    # Filter by category 'Videos'
    window.proxy_model.set_sidebar_filter("category", "Videos")
    assert window.proxy_model.rowCount() == 1

    # Filter by status 'completed'
    window.proxy_model.set_sidebar_filter("status", "completed")
    assert window.proxy_model.rowCount() == 1

    # Reset to 'all' and open bottom Transfer Inspector Card
    window.proxy_model.set_sidebar_filter("status", "all")
    assert window.proxy_model.rowCount() == 2

    first_proxy_idx = window.proxy_model.index(0, 0)
    window._on_row_clicked(first_proxy_idx)
    assert window.details_drawer.isVisible()
    assert window.details_drawer.current_task_id == t1.id
    window.details_drawer.segment_bar.repaint()
    window.sidebar.sparkline.repaint()

    # Sidebar collapse & expand
    assert window.sidebar.isVisible()
    window.toolbar.btn_sidebar.click()
    assert not window.sidebar.isVisible()
    window.toolbar.btn_sidebar.click()
    assert window.sidebar.isVisible()

    # Theme switching (Midnight Obsidian Dark & Alabaster Light QSS + QPalette sync)
    tm = ThemeManager()
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    assert tm.apply(app, "dark") == "dark"
    assert "#0b0f19" in app.styleSheet()
    assert tm.apply(app, "light") == "light"
    assert "#eef2f6" in app.styleSheet()

    window.toggle_theme_quick()
    window.grab()
    window.quit_application()


def test_video_picker_playlist_and_audio_only_selection(qtbot: object) -> None:
    meta = MediaMetadata(
        url="https://example.com/playlist?list=42",
        title="Rust Systems Series",
        is_playlist=True,
        available_resolutions=["best", "1080p", "720p"],
        subtitle_langs=["en", "ja"],
        playlist_entries=[
            PlaylistEntryInfo(1, "v1", "Intro", "https://example.com/v1", 90),
            PlaylistEntryInfo(2, "v2", "Ownership", "https://example.com/v2", 200),
        ],
    )
    dlg = VideoPickerDialog(meta)
    qtbot.addWidget(dlg)  # type: ignore[attr-defined]

    dlg.playlist_list.item(1).setCheckState(Qt.CheckState.Unchecked)
    dlg.chk_audio_only.setChecked(True)
    dlg.combo_audio_format.setCurrentIndex(1)  # m4a

    selected = dlg.selected_items()
    assert len(selected) == 1
    assert selected[0].options.audio_only is True
    assert selected[0].options.audio_format == "m4a"
    assert selected[0].file_name.endswith(".m4a")


def test_batch_dialog_and_clipboard_banner(
    qtbot: object, repository: DownloadRepository
) -> None:
    urls = parse_url_lines(
        "# comment\nhttps://a.example.com/1.zip\nnot-a-url\nhttps://a.example.com/1.zip\nhttps://b.example.com/2.mp4"
    )
    assert urls == ["https://a.example.com/1.zip", "https://b.example.com/2.mp4"]

    dlg = BatchDownloadDialog(repository.get_settings())
    qtbot.addWidget(dlg)  # type: ignore[attr-defined]
    dlg.text_urls.setPlainText("\n".join(urls))
    assert len(dlg.urls()) == 2

    assert extract_first_http_url("Check this file: https://cdn.example.org/app.AppImage.") == (
        "https://cdn.example.org/app.AppImage"
    )
    banner = ClipboardToastBanner()
    qtbot.addWidget(banner)  # type: ignore[attr-defined]
    captured: list[str] = []
    banner.add_clicked.connect(captured.append)
    banner.offer_url("https://cdn.example.org/app.AppImage")
    banner.btn_add.click()
    assert captured == ["https://cdn.example.org/app.AppImage"]


def test_checksum_dialog_offthread_verification(qtbot: object, tmp_path: Path) -> None:
    sample = tmp_path / "release.tar.gz"
    payload = b"FluxDM deterministic checksum test payload!" * 128
    sample.write_bytes(payload)
    expected_sha256 = hashlib.sha256(payload).hexdigest()

    dlg = ChecksumDialog(sample)
    qtbot.addWidget(dlg)  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: dlg.edit_sha256.text() == expected_sha256, timeout=5000)  # type: ignore[attr-defined]

    dlg.edit_expected.setText(expected_sha256.upper())
    assert "MATCH" in dlg.lbl_verdict.text()

    dlg.edit_expected.setText("0000deadbeef")
    assert "MISMATCH" in dlg.lbl_verdict.text()
    dlg.reject()
