#!/usr/bin/env bash
# Cross-distro Linux PyInstaller + AppDir / AppImage build script for FluxDM
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ -x ".venv/bin/python" ]]; then
    PYTHON_BIN=".venv/bin/python"
fi

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=1
fi

APP_NAME="FluxDM"
ARCH="$(uname -m)"
DIST_DIR="${SCRIPT_DIR}/dist"
BUILD_DIR="${SCRIPT_DIR}/build"
APPDIR="${BUILD_DIR}/${APP_NAME}.AppDir"

PYINSTALLER_ARGS=(
    --noconfirm
    --clean
    --windowed
    --name "${APP_NAME}"
    --add-data "ui/themes/dark.qss:ui/themes"
    --add-data "ui/themes/light.qss:ui/themes"
    --exclude-module "PySide6.QtWebEngineWidgets"
    --exclude-module "PySide6.QtWebEngineCore"
    --exclude-module "PySide6.Qt3DCore"
    --exclude-module "PySide6.QtQuick"
    --exclude-module "PySide6.QtQml"
    "main.py"
)

if [[ -f "${SCRIPT_DIR}/assets/fluxdm.png" ]]; then
    PYINSTALLER_ARGS=(--add-data "assets/fluxdm.png:assets" "${PYINSTALLER_ARGS[@]}")
fi

if [[ -d "${SCRIPT_DIR}/bin" ]]; then
    PYINSTALLER_ARGS=(--add-data "bin:bin" "${PYINSTALLER_ARGS[@]}")
fi

echo "[FluxDM] Python interpreter: ${PYTHON_BIN}"
echo "[FluxDM] PyInstaller arguments: ${PYINSTALLER_ARGS[*]}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
    "${PYTHON_BIN}" -m PyInstaller --version
    echo "[FluxDM] Dry-run verification succeeded."
    exit 0
fi

echo "[FluxDM] Running PyInstaller freeze..."
"${PYTHON_BIN}" -m PyInstaller "${PYINSTALLER_ARGS[@]}"

echo "[FluxDM] Assembling AppDir at ${APPDIR}..."
rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" \
    "${APPDIR}/usr/share/icons/hicolor/scalable/apps" \
    "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

cp -a "${DIST_DIR}/${APP_NAME}/." "${APPDIR}/usr/bin/"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
export PATH="${HERE}/usr/bin:${HERE}/usr/bin/_internal/bin:${HERE}/usr/bin/bin:${PATH}"
exec "${HERE}/usr/bin/FluxDM" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

cat > "${APPDIR}/${APP_NAME}.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=FluxDM
Comment=Fast Cross-Platform Download Manager
Exec=FluxDM
Icon=fluxdm
Categories=Network;FileTransfer;Qt;
Terminal=false
EOF
cp "${APPDIR}/${APP_NAME}.desktop" "${APPDIR}/usr/share/applications/${APP_NAME}.desktop"

if [[ -f "${SCRIPT_DIR}/assets/fluxdm.png" ]]; then
    cp "${SCRIPT_DIR}/assets/fluxdm.png" "${APPDIR}/fluxdm.png"
    cp "${SCRIPT_DIR}/assets/fluxdm.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/fluxdm.png"
fi

cat > "${APPDIR}/fluxdm.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#2563eb"/>
  <path d="M32 14v24m0 0l-10-10m10 10l10-10M18 48h28" stroke="#ffffff" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
</svg>
EOF
cp "${APPDIR}/fluxdm.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/fluxdm.svg"

if command -v appimagetool >/dev/null 2>&1; then
    echo "[FluxDM] Packaging AppImage with appimagetool..."
    APPIMAGE_EXTRACT_AND_RUN=1 ARCH="${ARCH}" appimagetool "${APPDIR}" "${DIST_DIR}/${APP_NAME}-${ARCH}.AppImage"
    echo "[FluxDM] AppImage created: ${DIST_DIR}/${APP_NAME}-${ARCH}.AppImage"
else
    echo "[FluxDM] Standalone Linux bundle ready at: ${DIST_DIR}/${APP_NAME}/"
    echo "[FluxDM] AppDir ready at: ${APPDIR} (install 'appimagetool' on PATH to emit .AppImage)"
fi
