"""Generate FluxDM PNG and multi-resolution Windows ICO icons using PySide6 QPainter."""

from __future__ import annotations

import io
import os
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "assets"


def render_icon_image(size: int) -> QImage:
    """Render a crisp rounded blue download-arrow badge at the target pixel size."""
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)

    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    pad = size * 0.05
    rect = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)
    radius = size * 0.22

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#6366F1"))
    grad.setColorAt(0.55, QColor("#4F46E5"))
    grad.setColorAt(1.0, QColor("#0EA5E9"))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(grad)
    painter.drawRoundedRect(rect, radius, radius)

    stroke = max(1.8, size * 0.085)
    pen = QPen(QColor("#ffffff"), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    cx = size * 0.5
    top_y = size * 0.24
    tip_y = size * 0.62
    wing_dx = size * 0.17
    wing_y = size * 0.46
    tray_y = size * 0.75

    arrow = QPainterPath()
    arrow.moveTo(QPointF(cx, top_y))
    arrow.lineTo(QPointF(cx, tip_y))
    arrow.moveTo(QPointF(cx - wing_dx, wing_y))
    arrow.lineTo(QPointF(cx, tip_y))
    arrow.lineTo(QPointF(cx + wing_dx, wing_y))
    arrow.moveTo(QPointF(size * 0.28, tray_y))
    arrow.lineTo(QPointF(size * 0.72, tray_y))

    painter.drawPath(arrow)
    painter.end()
    return img


def qimage_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def build_ico_bytes(sizes: tuple[int, ...] = (16, 32, 48, 64, 128, 256)) -> bytes:
    """Pack multiple PNG-encoded icon frames into a standard Windows .ico container."""
    png_frames = [(sz, qimage_to_png_bytes(render_icon_image(sz))) for sz in sizes]
    header = struct.pack("<HHH", 0, 1, len(png_frames))
    offset = 6 + 16 * len(png_frames)
    entries = io.BytesIO()
    payloads = io.BytesIO()

    for sz, data in png_frames:
        dim_byte = 0 if sz >= 256 else sz
        entry = struct.pack(
            "<BBBBHHII",
            dim_byte,
            dim_byte,
            0,
            0,
            1,
            32,
            len(data),
            offset,
        )
        entries.write(entry)
        payloads.write(data)
        offset += len(data)

    return header + entries.getvalue() + payloads.getvalue()


def main() -> None:
    _app = QGuiApplication.instance() or QGuiApplication(["icon-gen"])
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    png_path = ASSETS_DIR / "fluxdm.png"
    ico_path = ASSETS_DIR / "fluxdm.ico"

    png_path.write_bytes(qimage_to_png_bytes(render_icon_image(256)))
    ico_path.write_bytes(build_ico_bytes())
    print(f"Generated {png_path} and {ico_path}")

    ext_icons_dir = PROJECT_ROOT / "browser-extension" / "icons"
    ext_icons_dir.mkdir(parents=True, exist_ok=True)
    for sz in (16, 32, 48, 128):
        icon_file = ext_icons_dir / f"icon{sz}.png"
        icon_file.write_bytes(qimage_to_png_bytes(render_icon_image(sz)))
    print(f"Generated Chrome/Firefox extension icons in {ext_icons_dir}")


if __name__ == "__main__":
    main()
