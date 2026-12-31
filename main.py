"""FluxDM desktop download manager entry point."""

from __future__ import annotations

import argparse
import os
import sys

from db.repository import DownloadRepository
from utils.binaries import BinaryManager
from utils.paths import get_config_dir, get_data_dir, get_db_path, get_default_downloads_dir


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FluxDM Cross-Platform Download Manager")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Initialize core subsystems (and Qt app when UI is present), verify health, and exit 0.",
    )
    return parser.parse_args(argv)


def run_headless_smoke_test() -> int:
    """Verify paths, SQLite WAL repository, crash recovery, BinaryManager, and Qt runtime."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    config_dir = get_config_dir()
    data_dir = get_data_dir()
    downloads_dir = get_default_downloads_dir()
    db_path = get_db_path()

    repo = DownloadRepository(db_path=db_path)
    repo.recover_interrupted_downloads()
    settings = repo.get_settings()
    categories = repo.get_categories()

    binaries = BinaryManager().detect_all()

    # Verify Qt application creation offscreen (and MainWindow once Milestone 4 lands)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(["fluxdm", "-platform", "offscreen"])
    window = None
    try:
        from ui.main_window import MainWindow  # type: ignore[import-not-found]

        window = MainWindow(repository=repo, smoke_mode=True)
        window.show()
    except ImportError:
        pass

    QTimer.singleShot(80, app.quit)
    app.exec()
    if window is not None:
        window.close()

    assert config_dir.is_dir()
    assert data_dir.is_dir()
    assert downloads_dir.is_dir()
    assert len(categories) >= 6
    assert settings.max_concurrent_downloads >= 1
    assert "aria2c" in binaries and "yt-dlp" in binaries and "ffmpeg" in binaries
    repo.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.smoke_test:
        return run_headless_smoke_test()

    from PySide6.QtWidgets import QApplication

    from core.version import APP_DEVELOPER, APP_NAME, __version__
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_DEVELOPER)

    repo = DownloadRepository()
    repo.recover_interrupted_downloads()

    try:
        window = MainWindow(repository=repo)
        window.show()
        return app.exec()
    finally:
        repo.close()


if __name__ == "__main__":
    raise SystemExit(main())
