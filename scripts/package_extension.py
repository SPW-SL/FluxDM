"""Package FluxDM Manifest V3 browser extension for Chrome/Edge Web Store and Firefox AMO."""

from __future__ import annotations

import argparse
import json
import zipfile
from copy import deepcopy
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = PROJECT_ROOT / "browser-extension"

EXTENSION_RUNTIME_FILES: tuple[str, ...] = (
    "background.js",
    "popup.html",
    "popup.css",
    "popup.js",
    "icons/icon16.png",
    "icons/icon32.png",
    "icons/icon48.png",
    "icons/icon128.png",
)


def build_extension_archives(
    out_dir: Path,
    *,
    tag_name: str = "v2.1.0",
) -> tuple[Path, Path]:
    """Build Chrome/Edge Web Store .zip and Firefox Add-ons .zip packages."""
    manifest_path = EXT_DIR / "manifest.json"
    base_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_version = tag_name.lstrip("v") or base_manifest.get("version", "2.1.0")
    base_manifest["version"] = raw_version

    for rel in EXTENSION_RUNTIME_FILES:
        candidate = EXT_DIR / rel
        if not candidate.is_file() or candidate.stat().st_size == 0:
            raise FileNotFoundError(f"Missing required browser extension file: {candidate}")

    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Chromium (Chrome Web Store / Microsoft Edge Add-ons / Brave / Opera)
    chrome_zip = out_dir / f"FluxDM-Browser-Extension-{tag_name}-chrome-edge.zip"
    with zipfile.ZipFile(chrome_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(base_manifest, indent=2) + "\n")
        for rel in EXTENSION_RUNTIME_FILES:
            zf.write(EXT_DIR / rel, arcname=rel)

    # 2. Firefox MV3 (includes gecko add-on ID & background.scripts compatibility)
    firefox_manifest = deepcopy(base_manifest)
    firefox_manifest.pop("minimum_chrome_version", None)
    firefox_manifest["background"] = {"scripts": ["background.js"]}
    firefox_manifest["browser_specific_settings"] = {
        "gecko": {
            "id": "fluxdm-extension@spw-sl.github.io",
            "strict_min_version": "109.0",
        }
    }

    firefox_zip = out_dir / f"FluxDM-Browser-Extension-{tag_name}-firefox.zip"
    with zipfile.ZipFile(firefox_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(firefox_manifest, indent=2) + "\n")
        for rel in EXTENSION_RUNTIME_FILES:
            zf.write(EXT_DIR / rel, arcname=rel)

    return chrome_zip, firefox_zip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package FluxDM Browser Extension ZIPs")
    parser.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "dist")
    parser.add_argument("--tag", type=str, default="v2.1.0")
    args = parser.parse_args(argv)

    chrome_zip, firefox_zip = build_extension_archives(args.out_dir, tag_name=args.tag)
    print(f"[package_extension] Chrome/Edge package: {chrome_zip} ({chrome_zip.stat().st_size:,} bytes)")
    print(f"[package_extension] Firefox package:     {firefox_zip} ({firefox_zip.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
