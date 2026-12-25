"""Optional clipboard URL watcher and non-intrusive Add Download banner."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from core.torrent_utils import is_magnet_uri

HTTP_URL_RE = re.compile(r"(?:https?://|magnet:\?)[^\s<>'\"]+", flags=re.IGNORECASE)


def extract_first_http_url(text: str) -> str | None:
    """Extract a valid HTTP/HTTPS or BitTorrent magnet:? URI from clipboard text if present."""
    if not text or len(text) > 4096:
        return None
    match = HTTP_URL_RE.search(text.strip())
    if not match:
        return None
    candidate = match.group(0).rstrip(".,;)")
    if is_magnet_uri(candidate):
        return candidate
    parsed = urlparse(candidate)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return candidate
    return None


class ClipboardUrlWatcher(QObject):
    """Watches system clipboard changes when toggled on and emits detected URLs."""

    url_detected = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._enabled = False
        self._seen_urls: set[str] = set()
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard_changed)

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if self._enabled:
            # Seed current clipboard content so toggling on doesn't immediately re-pop stale text
            clip = QApplication.clipboard()
            if clip is not None:
                existing = extract_first_http_url(clip.text())
                if existing:
                    self._seen_urls.add(existing)

    def ignore_url(self, url: str) -> None:
        self._seen_urls.add(url.strip())

    def _on_clipboard_changed(self) -> None:
        if not self._enabled:
            return
        clip = QApplication.clipboard()
        if clip is None:
            return
        url = extract_first_http_url(clip.text())
        if url and url not in self._seen_urls:
            self._seen_urls.add(url)
            self.url_detected.emit(url)


class ClipboardToastBanner(QFrame):
    """Non-intrusive inline popup banner offering one-click 'Add Download'."""

    add_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ClipboardToast")
        self._url = ""

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        self.lbl_prompt = QLabel("Copied URL detected:", self)
        layout.addWidget(self.lbl_prompt, 1)

        self.btn_add = QPushButton("Add Download", self)
        self.btn_add.setObjectName("AccentButton")
        self.btn_add.clicked.connect(self._on_add)
        layout.addWidget(self.btn_add)

        self.btn_dismiss = QPushButton("Dismiss", self)
        self.btn_dismiss.clicked.connect(self.hide)
        layout.addWidget(self.btn_dismiss)

        self.hide()

    def offer_url(self, url: str) -> None:
        self._url = url
        preview = url if len(url) <= 75 else f"{url[:72]}..."
        self.lbl_prompt.setText(f"Clipboard URL detected: {preview}")
        self.lbl_prompt.setToolTip(url)
        self.show()

    def _on_add(self) -> None:
        url = self._url
        self.hide()
        if url:
            self.add_clicked.emit(url)
