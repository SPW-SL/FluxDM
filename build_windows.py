"""Windows (.exe) PyInstaller packaging script for FluxDM."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

EXCLUDED_QT_MODULES: tuple[str, ...] = (
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.Qt3DCore",
    "PySide6.QtQuick",
    "PySide6.QtQml",
)


def build_pyinstaller_command(
    project_root: Path = PROJECT_ROOT,
    *,
    onefile: bool = False,
    icon_path: Path | None = None,
    platform_name: str | None = None,
    python_executable: str | None = None,
) -> list[str]:
    """Construct platform-accurate PyInstaller arguments for FluxDM."""
    active_platform = platform_name or sys.platform
    data_sep = ";" if active_platform == "win32" else ":"
    py_exe = python_executable or sys.executable

    dark_qss = project_root / "ui" / "themes" / "dark.qss"
    light_qss = project_root / "ui" / "themes" / "light.qss"
    png_icon = project_root / "assets" / "fluxdm.png"
    default_ico = project_root / "assets" / "fluxdm.ico"

    cmd: list[str] = [
        py_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        "FluxDM",
        "--add-data",
        f"{dark_qss}{data_sep}ui/themes",
        "--add-data",
        f"{light_qss}{data_sep}ui/themes",
    ]

    if png_icon.is_file():
        cmd.extend(["--add-data", f"{png_icon}{data_sep}assets"])

    if onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    resolved_icon = icon_path or (default_ico if active_platform == "win32" else None)
    if resolved_icon and resolved_icon.is_file():
        cmd.extend(["--icon", str(resolved_icon)])

    bin_dir = project_root / "bin"
    if bin_dir.is_dir():
        cmd.extend(["--add-data", f"{bin_dir}{data_sep}bin"])

    for mod in EXCLUDED_QT_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(project_root / "main.py"))
    return cmd


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build FluxDM Windows .exe via PyInstaller")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Bundle into a single standalone FluxDM.exe instead of dist/FluxDM/ directory.",
    )
    parser.add_argument(
        "--icon",
        type=Path,
        default=None,
        help="Optional path to a .ico file for the Windows executable.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved PyInstaller command and verify PyInstaller availability without freezing.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cmd = build_pyinstaller_command(
        PROJECT_ROOT,
        onefile=args.onefile,
        icon_path=args.icon,
    )
    print("[FluxDM] PyInstaller command:")
    print(" ", " ".join(cmd))

    if args.dry_run:
        ver = subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        print(f"[FluxDM] PyInstaller {ver.stdout.strip()} verified (dry-run).")
        return 0

    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=False)
    if result.returncode == 0:
        out_hint = (
            PROJECT_ROOT / "dist" / "FluxDM.exe"
            if args.onefile
            else PROJECT_ROOT / "dist" / "FluxDM" / "FluxDM.exe"
        )
        print(f"[FluxDM] Build succeeded. Output target: {out_hint}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
