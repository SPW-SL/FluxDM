# FluxDM — Cross-Platform Desktop Download Manager

A fast, minimalist, IDM-inspired desktop download manager for **Windows 10/11** and **Linux (Ubuntu, Fedora, Arch)** built with **Python 3.11+**, **PySide6 (Qt 6)**, **`aria2c` JSON-RPC**, **`yt-dlp` + `ffmpeg`**, and **SQLite**.

[![Releases](https://img.shields.io/github/v/release/SPW-SL/FluxDM?label=Download%20Latest%20Release&color=2563eb)](https://github.com/SPW-SL/FluxDM/releases/latest)
[![Build & Release](https://img.shields.io/github/actions/workflow/status/SPW-SL/FluxDM/release.yml?label=Windows%20%26%20Linux%20Build)](https://github.com/SPW-SL/FluxDM/actions)

---

## Quick Install (Pre-Built Releases — No Python Required)

Download the latest ready-to-run installer or portable executable from [**GitHub Releases**](https://github.com/SPW-SL/FluxDM/releases/latest):

### Windows 10 / 11 (64-bit)
- **Recommended Installer (`FluxDM-Setup-v*-win64.exe`):**
  1. Download **`FluxDM-Setup-v2.1.0-win64.exe`** from [Releases](https://github.com/SPW-SL/FluxDM/releases/latest).
  2. Double-click to run the Setup Wizard (works **without** Administrator rights for per-user install, or system-wide as Admin).
  3. Includes **`aria2c.exe`**, **`ffmpeg.exe`**, and **`yt-dlp.exe`** pre-bundled out of the box, creates Start Menu & optional Desktop shortcuts, and registers a clean Windows Uninstaller.
- **Zero-Install Portable Options:**
  - **`FluxDM-v2.1.0-win64-portable.exe`** — Single standalone `.exe` (bundles `aria2c.exe` + `yt-dlp.exe`; double-click and run anywhere).
  - **`FluxDM-v2.1.0-win64-portable.zip`** — Full portable folder archive with instant startup and bundled `aria2c.exe`, `ffmpeg.exe`, and `yt-dlp.exe`.

### Browser Link-Catcher Extension (Chrome, Edge, Brave, Opera & Firefox)
- **Chrome / Edge / Brave / Opera (`FluxDM-Browser-Extension-v*-chrome-edge.zip`):**
  1. Download and extract **`FluxDM-Browser-Extension-v2.1.0-chrome-edge.zip`** from [Releases](https://github.com/SPW-SL/FluxDM/releases/latest).
  2. Open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, click **Load unpacked**, and select the extracted folder.
  3. With FluxDM Desktop running, matching browser downloads, right-click links, and current-tab media links are handed off automatically over `127.0.0.1:16888`.
- **Firefox (`FluxDM-Browser-Extension-v*-firefox.zip`):** Load via `about:debugging#/runtime/this-firefox` or sign on [Firefox Add-ons](https://addons.mozilla.org/developers/).
- **Publishing to Chrome Web Store / Edge Add-ons:** See [browser-extension/STORE_SUBMISSION_GUIDE.md](browser-extension/STORE_SUBMISSION_GUIDE.md) and [browser-extension/PRIVACY_POLICY.md](browser-extension/PRIVACY_POLICY.md).

### Linux (`x86_64` — Ubuntu, Fedora, Arch)
- **Universal AppImage (`FluxDM-v*-linux-x86_64.AppImage`):**
  ```bash
  chmod +x FluxDM-v2.1.0-linux-x86_64.AppImage
  ./FluxDM-v2.1.0-linux-x86_64.AppImage
  ```
- **Tarball + Desktop Menu Installer (`FluxDM-v*-linux-x86_64.tar.gz`):**
  ```bash
  tar -xzf FluxDM-v2.1.0-linux-x86_64.tar.gz
  cd FluxDM-linux-x86_64 && ./install_linux.sh
  ```

---

## Features

- **Parallel Multi-Connection Engine:** Up to **16 simultaneous connections per file** (default 8) and configurable concurrent queue slots (default 3) powered by a managed local `aria2c` JSON-RPC 2.0 daemon—with an automatic pure-Python `httpx` + `asyncio` HTTP `Range` segmented fallback when `aria2c` is not installed.
- **Smart URL Router (`core/router.py`):** Asynchronously probes URLs via `HEAD` (with automatic `GET Range: bytes=0-0` fallback and RFC 5987 `Content-Disposition` parsing) to route direct binaries/archives/media to the parallel file engine and web video pages or `.m3u8`/`.mpd` manifests to `yt-dlp`, with manual user override.
- **Non-DRM Video, Audio & Playlist Picker:** Select resolution (`Best`, `1080p`, `720p`, etc.), container (`MP4` / `MKV`), audio-only extraction (`MP3` / `M4A`), subtitle embedding, and individual playlist items. Strictly enforces non-DRM extraction only.
- **Pause, Resume & Crash Recovery:** Persists queue state and byte-range segment progress in SQLite (`WAL` mode) via `platformdirs` so interrupted transfers recover cleanly on the next launch.
- **Visual Segment Progress Drawer:** Click any row to inspect its source URL, target path, live per-connection visual segment bars, per-task speed limit, and one-click `Open File` / `Open Folder` actions.
- **Batch Downloads & Clipboard Monitor:** Paste multi-line URL lists, import `.txt` lists, or toggle the optional toolbar Clipboard Monitor for non-intrusive URL detection.
- **Global & Per-Download Speed Limiter:** Throttle overall bandwidth from the status bar/toolbar or cap individual transfers on the fly.
- **Auto-Categorization:** Automatically organizes downloads into `Videos`, `Music`, `Documents`, `Compressed`, `Programs`, and `Other` subfolders (fully customizable in Settings).
- **Queue Scheduler & Post-Queue Power Actions:** Restrict active transfers to a scheduled time window (supports overnight schedules) and trigger `Notify`, `Sleep`, or `Shutdown` when the queue finishes using OS-safe Windows and Linux commands.
- **Checksum Verifier:** Right-click any completed download to compute streaming `SHA-256` and `MD5` digests off-thread and compare against an expected hash.
- **Binary Manager:** Detects `aria2c`, `yt-dlp`, and `ffmpeg` across bundled `bin/`, user data `bin/`, and `PATH`, with a one-click **Check / Update Engines** button in Settings.
- **Dark & Light Themes:** Fluent/Material-inspired Dark and Light QSS themes with automatic OS theme detection.

---

## Architecture

```text
download-manager/
├── main.py                        # App entry point (+ --smoke-test verification mode)
├── assets/                        # Multi-resolution Windows .ico and .png app icons
├── core/                          # Async URL router, aria2c RPC, httpx Range fallback, yt-dlp, queue, scheduler, checksums
├── db/                            # SQLite WAL schema & thread-safe repository (downloads.db)
├── utils/                         # platformdirs paths, OS-safe subprocesses (CREATE_NO_WINDOW on Win32), Binary Manager, power
├── ui/                            # PySide6 MainWindow, virtualized table + progress delegate, details drawer, modals, QSS themes
├── installer/                     # Inno Setup 6 Windows Installer (.iss) & Linux desktop launcher installer
├── tests/                         # pytest + pytest-asyncio + pytest-qt unit & integration test suite
├── build_windows.py               # PyInstaller Windows (.exe) build script
└── build_linux.sh                 # PyInstaller + AppDir / AppImage Linux build script
```

All network probes, RPC calls, subprocesses, and file checksums run strictly on background worker / `asyncio` threads—never on the Qt UI thread.

---

## Running from Source

### 1. System Prerequisites (Optional when running from source)

- **Windows 10 / 11:**
  ```powershell
  winget install Python.Python.3.12 aria2.aria2 Gyan.FFmpeg
  ```
- **Ubuntu / Debian:**
  ```bash
  sudo apt-get update && sudo apt-get install -y python3 python3-venv aria2 ffmpeg
  ```
- **Fedora:**
  ```bash
  sudo dnf install -y python3 aria2 ffmpeg
  ```
- **Arch Linux:**
  ```bash
  sudo pacman -S --needed python aria2 ffmpeg
  ```

### 2. Virtual Environment & Launch

```bash
python3 -m venv .venv
# Linux:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
python main.py
```

---

## Automated Tests & Packaging Locally

```bash
# Run full unit, local Range HTTP server integration, ffmpeg muxing, and headless Qt UI suite
pytest

# Run linter
ruff check .

# Run headless startup smoke verification
QT_QPA_PLATFORM=offscreen python main.py --smoke-test

# Build Windows .exe (on Windows) and compile Inno Setup installer:
python build_windows.py
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\windows_installer.iss

# Build Linux bundle & AppImage (on Linux):
./build_linux.sh
```
