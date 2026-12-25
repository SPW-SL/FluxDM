"""HiDPI custom QPainter vector icon & category badge engine for FluxDM v2.0."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

# Harmonized category accent palette (vivid foreground + translucent badge surface)
CATEGORY_PALETTE: dict[str, tuple[str, str]] = {
    "Videos": ("#A78BFA", "#2E1065"),
    "Music": ("#F472B6", "#500724"),
    "Documents": ("#FBBF24", "#451A03"),
    "Compressed": ("#38BDF8", "#082F49"),
    "Programs": ("#34D399", "#064E3B"),
    "Other": ("#94A3B8", "#1E293B"),
}

CATEGORY_PALETTE_LIGHT: dict[str, tuple[str, str]] = {
    "Videos": ("#7C3AED", "#EDE9FE"),
    "Music": ("#DB2777", "#FCE7F3"),
    "Documents": ("#D97706", "#FEF3C7"),
    "Compressed": ("#0284C7", "#E0F2FE"),
    "Programs": ("#059669", "#D1FAE5"),
    "Other": ("#475569", "#E2E8F0"),
}


def _make_pen(color: str, width: float = 1.8) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def draw_glyph(painter: QPainter, name: str, rect: QRectF, color: str, stroke: float = 1.8) -> None:
    """Draw a crisp minimalist vector glyph inside rect."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(_make_pen(color, stroke))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    x = rect.left()
    y = rect.top()
    w = rect.width()
    h = rect.height()
    cx = rect.center().x()
    cy = rect.center().y()

    if name == "plus":
        painter.drawLine(QPointF(cx, y + h * 0.2), QPointF(cx, y + h * 0.8))
        painter.drawLine(QPointF(x + w * 0.2, cy), QPointF(x + w * 0.8, cy))

    elif name == "download":
        path = QPainterPath()
        path.moveTo(cx, y + h * 0.18)
        path.lineTo(cx, y + h * 0.62)
        path.moveTo(cx - w * 0.2, y + h * 0.44)
        path.lineTo(cx, y + h * 0.64)
        path.lineTo(cx + w * 0.2, y + h * 0.44)
        path.moveTo(x + w * 0.22, y + h * 0.8)
        path.lineTo(x + w * 0.78, y + h * 0.8)
        painter.drawPath(path)

    elif name == "layers":
        top_poly = QPainterPath()
        top_poly.moveTo(cx, y + h * 0.18)
        top_poly.lineTo(x + w * 0.82, y + h * 0.36)
        top_poly.lineTo(cx, y + h * 0.54)
        top_poly.lineTo(x + w * 0.18, y + h * 0.36)
        top_poly.closeSubpath()
        painter.drawPath(top_poly)

        mid = QPainterPath()
        mid.moveTo(x + w * 0.18, y + h * 0.54)
        mid.lineTo(cx, y + h * 0.70)
        mid.lineTo(x + w * 0.82, y + h * 0.54)
        painter.drawPath(mid)

        bot = QPainterPath()
        bot.moveTo(x + w * 0.18, y + h * 0.68)
        bot.lineTo(cx, y + h * 0.84)
        bot.lineTo(x + w * 0.82, y + h * 0.68)
        painter.drawPath(bot)

    elif name == "play":
        path = QPainterPath()
        path.moveTo(x + w * 0.30, y + h * 0.22)
        path.lineTo(x + w * 0.76, cy)
        path.lineTo(x + w * 0.30, y + h * 0.78)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "pause":
        painter.drawLine(QPointF(x + w * 0.34, y + h * 0.22), QPointF(x + w * 0.34, y + h * 0.78))
        painter.drawLine(QPointF(x + w * 0.66, y + h * 0.22), QPointF(x + w * 0.66, y + h * 0.78))

    elif name == "trash":
        painter.drawLine(QPointF(x + w * 0.20, y + h * 0.28), QPointF(x + w * 0.80, y + h * 0.28))
        painter.drawLine(QPointF(x + w * 0.38, y + h * 0.20), QPointF(x + w * 0.62, y + h * 0.20))
        body = QRectF(x + w * 0.27, y + h * 0.28, w * 0.46, h * 0.54)
        painter.drawRoundedRect(body, 2.0, 2.0)

    elif name == "gauge":
        arc_rect = QRectF(x + w * 0.16, y + h * 0.22, w * 0.68, h * 0.68)
        painter.drawArc(arc_rect, 0 * 16, 180 * 16)
        painter.drawLine(QPointF(cx, y + h * 0.60), QPointF(x + w * 0.68, y + h * 0.38))

    elif name == "clipboard":
        board = QRectF(x + w * 0.24, y + h * 0.24, w * 0.52, h * 0.58)
        painter.drawRoundedRect(board, 2.5, 2.5)
        clip = QRectF(x + w * 0.37, y + h * 0.16, w * 0.26, h * 0.13)
        painter.drawRoundedRect(clip, 1.5, 1.5)

    elif name == "settings":
        painter.drawEllipse(QPointF(cx, cy), w * 0.16, h * 0.16)
        painter.drawEllipse(QPointF(cx, cy), w * 0.32, h * 0.32)
        painter.drawLine(QPointF(cx, y + h * 0.12), QPointF(cx, y + h * 0.18))
        painter.drawLine(QPointF(cx, y + h * 0.82), QPointF(cx, y + h * 0.88))
        painter.drawLine(QPointF(x + w * 0.12, cy), QPointF(x + w * 0.18, cy))
        painter.drawLine(QPointF(x + w * 0.82, cy), QPointF(x + w * 0.88, cy))

    elif name == "sidebar":
        outer = QRectF(x + w * 0.16, y + h * 0.20, w * 0.68, h * 0.60)
        painter.drawRoundedRect(outer, 2.5, 2.5)
        painter.drawLine(QPointF(x + w * 0.38, y + h * 0.20), QPointF(x + w * 0.38, y + h * 0.80))

    elif name == "search":
        painter.drawEllipse(QPointF(x + w * 0.44, y + h * 0.44), w * 0.22, h * 0.22)
        painter.drawLine(QPointF(x + w * 0.60, y + h * 0.60), QPointF(x + w * 0.80, y + h * 0.80))

    elif name == "sun":
        painter.drawEllipse(QPointF(cx, cy), w * 0.18, h * 0.18)
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0), (-0.7, -0.7), (0.7, 0.7), (-0.7, 0.7), (0.7, -0.7)):
            painter.drawLine(
                QPointF(cx + dx * w * 0.27, cy + dy * h * 0.27),
                QPointF(cx + dx * w * 0.36, cy + dy * h * 0.36),
            )

    elif name == "moon":
        path = QPainterPath()
        path.addEllipse(QPointF(cx, cy), w * 0.28, h * 0.28)
        cut = QPainterPath()
        cut.addEllipse(QPointF(cx + w * 0.13, cy - h * 0.11), w * 0.24, h * 0.24)
        crescent = path.subtracted(cut)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(crescent)

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(x + w * 0.16, y + h * 0.28)
        path.lineTo(x + w * 0.40, y + h * 0.28)
        path.lineTo(x + w * 0.48, y + h * 0.36)
        path.lineTo(x + w * 0.84, y + h * 0.36)
        path.lineTo(x + w * 0.84, y + h * 0.76)
        path.lineTo(x + w * 0.16, y + h * 0.76)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "external":
        box = QPainterPath()
        box.moveTo(x + w * 0.52, y + h * 0.24)
        box.lineTo(x + w * 0.22, y + h * 0.24)
        box.lineTo(x + w * 0.22, y + h * 0.78)
        box.lineTo(x + w * 0.76, y + h * 0.78)
        box.lineTo(x + w * 0.76, y + h * 0.48)
        painter.drawPath(box)
        painter.drawLine(QPointF(x + w * 0.48, y + h * 0.52), QPointF(x + w * 0.80, y + h * 0.20))
        painter.drawLine(QPointF(x + w * 0.62, y + h * 0.20), QPointF(x + w * 0.80, y + h * 0.20))
        painter.drawLine(QPointF(x + w * 0.80, y + h * 0.20), QPointF(x + w * 0.80, y + h * 0.38))

    elif name == "check":
        path = QPainterPath()
        path.moveTo(x + w * 0.22, cy)
        path.lineTo(x + w * 0.42, y + h * 0.72)
        path.lineTo(x + w * 0.78, y + h * 0.28)
        painter.drawPath(path)

    elif name == "video":
        frame = QRectF(x + w * 0.18, y + h * 0.24, w * 0.64, h * 0.52)
        painter.drawRoundedRect(frame, 3.0, 3.0)
        tri = QPainterPath()
        tri.moveTo(x + w * 0.43, y + h * 0.37)
        tri.lineTo(x + w * 0.63, cy)
        tri.lineTo(x + w * 0.43, y + h * 0.63)
        tri.closeSubpath()
        painter.drawPath(tri)

    elif name == "music":
        painter.drawLine(QPointF(x + w * 0.40, y + h * 0.66), QPointF(x + w * 0.40, y + h * 0.26))
        painter.drawLine(QPointF(x + w * 0.72, y + h * 0.60), QPointF(x + w * 0.72, y + h * 0.22))
        painter.drawLine(QPointF(x + w * 0.40, y + h * 0.26), QPointF(x + w * 0.72, y + h * 0.22))
        painter.drawEllipse(QPointF(x + w * 0.33, y + h * 0.67), w * 0.08, h * 0.07)
        painter.drawEllipse(QPointF(x + w * 0.65, y + h * 0.61), w * 0.08, h * 0.07)

    elif name == "document":
        doc = QRectF(x + w * 0.24, y + h * 0.18, w * 0.52, h * 0.64)
        painter.drawRoundedRect(doc, 2.5, 2.5)
        painter.drawLine(QPointF(x + w * 0.35, y + h * 0.38), QPointF(x + w * 0.65, y + h * 0.38))
        painter.drawLine(QPointF(x + w * 0.35, y + h * 0.52), QPointF(x + w * 0.65, y + h * 0.52))
        painter.drawLine(QPointF(x + w * 0.35, y + h * 0.66), QPointF(x + w * 0.54, y + h * 0.66))

    elif name == "archive":
        box = QRectF(x + w * 0.20, y + h * 0.24, w * 0.60, h * 0.54)
        painter.drawRoundedRect(box, 3.0, 3.0)
        painter.drawLine(QPointF(x + w * 0.20, y + h * 0.38), QPointF(x + w * 0.80, y + h * 0.38))
        painter.drawLine(QPointF(cx, y + h * 0.38), QPointF(cx, y + h * 0.64))

    elif name == "program":
        box = QRectF(x + w * 0.18, y + h * 0.22, w * 0.64, h * 0.56)
        painter.drawRoundedRect(box, 3.0, 3.0)
        chev = QPainterPath()
        chev.moveTo(x + w * 0.32, y + h * 0.40)
        chev.lineTo(x + w * 0.45, cy)
        chev.lineTo(x + w * 0.32, y + h * 0.60)
        painter.drawPath(chev)
        painter.drawLine(QPointF(x + w * 0.50, y + h * 0.60), QPointF(x + w * 0.66, y + h * 0.60))

    elif name == "chevron_down":
        path = QPainterPath()
        path.moveTo(x + w * 0.22, y + h * 0.36)
        path.lineTo(cx, y + h * 0.66)
        path.lineTo(x + w * 0.78, y + h * 0.36)
        painter.drawPath(path)

    elif name == "chevron_up":
        path = QPainterPath()
        path.moveTo(x + w * 0.22, y + h * 0.64)
        path.lineTo(cx, y + h * 0.34)
        path.lineTo(x + w * 0.78, y + h * 0.64)
        painter.drawPath(path)

    elif name == "info":
        painter.drawEllipse(QPointF(cx, cy), w * 0.35, h * 0.35)
        painter.drawLine(QPointF(cx, y + h * 0.46), QPointF(cx, y + h * 0.70))
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx, y + h * 0.31), w * 0.055, h * 0.055)

    elif name == "update":
        arc_rect = QRectF(x + w * 0.18, y + h * 0.18, w * 0.64, h * 0.64)
        painter.drawArc(arc_rect, 35 * 16, 290 * 16)
        head = QPainterPath()
        head.moveTo(x + w * 0.62, y + h * 0.17)
        head.lineTo(x + w * 0.80, y + h * 0.22)
        head.lineTo(x + w * 0.74, y + h * 0.40)
        painter.drawPath(head)

    elif name == "magnet":
        path = QPainterPath()
        path.moveTo(x + w * 0.26, y + h * 0.22)
        path.lineTo(x + w * 0.26, y + h * 0.52)
        path.arcTo(QRectF(x + w * 0.26, y + h * 0.30, w * 0.48, h * 0.48), 180, 180)
        path.lineTo(x + w * 0.74, y + h * 0.22)
        painter.drawPath(path)
        painter.drawLine(QPointF(x + w * 0.20, y + h * 0.32), QPointF(x + w * 0.32, y + h * 0.32))
        painter.drawLine(QPointF(x + w * 0.68, y + h * 0.32), QPointF(x + w * 0.80, y + h * 0.32))

    else:
        painter.drawEllipse(QPointF(cx, cy), w * 0.24, h * 0.24)

    painter.restore()


@lru_cache(maxsize=128)
def vector_icon(name: str, color: str = "#E2E8F0", size: int = 18) -> QIcon:
    """Create a cached HiDPI QIcon rendered at 2x device pixel ratio."""
    scale = 2
    px = QPixmap(size * scale, size * scale)
    px.setDevicePixelRatio(float(scale))
    px.fill(Qt.GlobalColor.transparent)

    painter = QPainter(px)
    draw_glyph(painter, name, QRectF(0.0, 0.0, float(size), float(size)), color, stroke=1.75)
    painter.end()
    return QIcon(px)


def category_glyph_name(category: str) -> str:
    mapping = {
        "Videos": "video",
        "Music": "music",
        "Documents": "document",
        "Compressed": "archive",
        "Programs": "program",
    }
    return mapping.get(category, "download")


def paint_category_badge(
    painter: QPainter,
    rect: QRectF,
    category: str,
    *,
    is_dark: bool = True,
) -> None:
    """Paint a rounded color-matched category badge container with its vector glyph."""
    palette = CATEGORY_PALETTE if is_dark else CATEGORY_PALETTE_LIGHT
    fg_hex, bg_hex = palette.get(category, palette["Other"])

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bg = QColor(bg_hex)
    if is_dark:
        bg.setAlpha(175)
    border = QColor(fg_hex)
    border.setAlpha(75 if is_dark else 90)

    painter.setPen(QPen(border, 1.0))
    painter.setBrush(bg)
    painter.drawRoundedRect(rect, 9.0, 9.0)

    inner = rect.adjusted(6.0, 6.0, -6.0, -6.0)
    draw_glyph(painter, category_glyph_name(category), inner, fg_hex, stroke=1.7)
    painter.restore()


@lru_cache(maxsize=32)
def brand_logo_pixmap(size: int = 28) -> QPixmap:
    """Render FluxDM's Iris-to-Sky-Cyan gradient brand mark."""
    scale = 2
    px = QPixmap(size * scale, size * scale)
    px.setDevicePixelRatio(float(scale))
    px.fill(Qt.GlobalColor.transparent)

    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    rect = QRectF(1.0, 1.0, float(size - 2), float(size - 2))
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#6366F1"))
    grad.setColorAt(0.55, QColor("#4F46E5"))
    grad.setColorAt(1.0, QColor("#0EA5E9"))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(grad)
    painter.drawRoundedRect(rect, size * 0.28, size * 0.28)

    draw_glyph(painter, "download", rect.adjusted(3.5, 3.5, -3.5, -3.5), "#FFFFFF", stroke=2.1)
    painter.end()
    return px
