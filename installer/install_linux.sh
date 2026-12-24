#!/usr/bin/env bash
# User-local Linux Desktop Installer for FluxDM (no root required)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_ROOT="${HOME}/.local/opt/FluxDM"
BIN_DIR="${HOME}/.local/bin"
APPS_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"

if [[ -d "${SCRIPT_DIR}/FluxDM" ]]; then
    BUNDLE_SRC="${SCRIPT_DIR}/FluxDM"
elif [[ -d "${SCRIPT_DIR}/../dist/FluxDM" ]]; then
    BUNDLE_SRC="${SCRIPT_DIR}/../dist/FluxDM"
else
    echo "Error: Could not find frozen FluxDM directory next to installer or in ../dist/FluxDM." >&2
    echo "Run ./build_linux.sh first, or extract the release .tar.gz archive." >&2
    exit 1
fi

echo "[FluxDM] Installing FluxDM to ${INSTALL_ROOT}..."
rm -rf "${INSTALL_ROOT}"
mkdir -p "${INSTALL_ROOT}" "${BIN_DIR}" "${APPS_DIR}" "${ICON_DIR}"
cp -a "${BUNDLE_SRC}/." "${INSTALL_ROOT}/"
chmod +x "${INSTALL_ROOT}/FluxDM"

ln -sf "${INSTALL_ROOT}/FluxDM" "${BIN_DIR}/fluxdm"

if [[ -f "${INSTALL_ROOT}/_internal/assets/fluxdm.png" ]]; then
    cp "${INSTALL_ROOT}/_internal/assets/fluxdm.png" "${ICON_DIR}/fluxdm.png"
elif [[ -f "${SCRIPT_DIR}/../assets/fluxdm.png" ]]; then
    cp "${SCRIPT_DIR}/../assets/fluxdm.png" "${ICON_DIR}/fluxdm.png"
fi

cat > "${APPS_DIR}/FluxDM.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=FluxDM
Comment=Fast Cross-Platform Download Manager
Exec=${INSTALL_ROOT}/FluxDM
Icon=fluxdm
Categories=Network;FileTransfer;Qt;
Terminal=false
StartupWMClass=FluxDM
EOF

echo "[FluxDM] Installed successfully!"
echo "  Launcher command: ${BIN_DIR}/fluxdm"
echo "  Desktop entry:    ${APPS_DIR}/FluxDM.desktop"
