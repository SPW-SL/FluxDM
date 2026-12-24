# Project Rules: Cross-Platform Download Manager

## Target Platforms
- Must run natively on **Windows 10/11** and **Linux (Ubuntu/Fedora/Arch)**.
- Never hardcode OS-specific paths (`C:\` or `/home/...`). Always use `pathlib.Path` and `platformdirs` for config, SQLite DB, cache, and default download folders.
- Handle subprocess flags cleanly across OSes (e.g., `CREATE_NO_WINDOW` on Windows only).

## Architecture & Code Standards
- Strictly separate **UI (`ui/`)**, **Core Engine (`core/`)**, **Storage (`db/`)**, and **OS Utils (`utils/`)**. Never run network I/O or subprocesses on the Qt UI thread.
- Use `pytest` for unit and integration tests. Every core module must have unit tests.
- Keep the UI minimalist, responsive, and clutter-free (modern Fluent/Material-inspired dark & light themes).
- Never implement DRM circumvention or paywall bypassing; support standard direct HTTP/HTTPS downloads and standard `yt-dlp` non-DRM extraction only.

## Verification Loop
- After completing each milestone, run `pytest` and a headless startup smoke test before reporting completion. Fix any failing tests or lint errors automatically.
