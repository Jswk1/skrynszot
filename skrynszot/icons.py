"""Toolbar icons drawn with QPainter (no dependency on the system icon theme)."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

S = 64  # drawing canvas size


def _pen(c, w=5):
    p = QPen(QColor(c), w)
    p.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return p


def _arrow_head(p, tip, ang_deg, c):
    import math
    a = math.radians(ang_deg)
    h, s = 18, math.radians(26)
    pts = [tip,
           QPointF(tip.x() - math.cos(a - s) * h, tip.y() - math.sin(a - s) * h),
           QPointF(tip.x() - math.cos(a + s) * h, tip.y() - math.sin(a + s) * h)]
    p.setPen(_pen(c, 2))
    p.setBrush(QColor(c))
    p.drawPolygon(QPolygonF(pts))


def _draw(name, p, fg):
    p.setPen(_pen(fg))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "select":
        poly = QPolygonF([QPointF(18, 10), QPointF(18, 52), QPointF(29, 41), QPointF(37, 57),
                          QPointF(44, 53), QPointF(36, 38), QPointF(51, 38)])
        p.setPen(_pen(fg, 4))
        p.drawPolygon(poly)
    elif name == "rect":
        p.drawRect(QRectF(10, 16, 44, 32))
    elif name == "ellipse":
        p.drawEllipse(QRectF(8, 14, 48, 36))
    elif name == "arrow":
        p.drawLine(QPointF(12, 52), QPointF(44, 20))
        _arrow_head(p, QPointF(54, 10), -45, fg)
    elif name == "line":
        p.drawLine(QPointF(12, 52), QPointF(52, 12))
    elif name == "pen":
        path = QPainterPath()
        path.moveTo(QPointF(8, 44))
        path.cubicTo(QPointF(18, 10), QPointF(28, 60), QPointF(38, 30))
        path.cubicTo(QPointF(42, 20), QPointF(50, 22), QPointF(56, 30))
        p.drawPath(path)
    elif name == "highlighter":
        hp = QPen(QColor(255, 220, 0, 170), 16)
        hp.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(hp)
        p.drawLine(QPointF(8, 40), QPointF(56, 40))
        p.setPen(_pen(fg, 4))
        p.drawLine(QPointF(14, 26), QPointF(50, 26))
    elif name == "text":
        f = QFont()
        f.setPixelSize(50)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, S, S), Qt.AlignmentFlag.AlignCenter, "T")
    elif name == "counter":
        p.setBrush(QColor(fg))
        p.drawEllipse(QRectF(10, 10, 44, 44))
        f = QFont()
        f.setPixelSize(30)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#202020") if QColor(fg).lightness() > 128 else QColor("white"))
        p.drawText(QRectF(10, 10, 44, 44), Qt.AlignmentFlag.AlignCenter, "1")
    elif name == "pixelate":
        p.setPen(Qt.PenStyle.NoPen)
        shades = [90, 170, 120, 200, 60, 150, 220, 110, 180]
        for i, g in enumerate(shades):
            c = QColor(fg)
            c.setAlpha(g)
            p.setBrush(c)
            p.drawRect(QRectF(8 + (i % 3) * 16, 8 + (i // 3) * 16, 16, 16))
    elif name in ("undo", "redo"):
        path = QPainterPath()
        if name == "undo":
            path.moveTo(QPointF(16, 26))
            path.cubicTo(QPointF(30, 14), QPointF(54, 18), QPointF(52, 40))
            p.drawPath(path)
            _arrow_head(p, QPointF(10, 30), 150, fg)
        else:
            path.moveTo(QPointF(48, 26))
            path.cubicTo(QPointF(34, 14), QPointF(10, 18), QPointF(12, 40))
            p.drawPath(path)
            _arrow_head(p, QPointF(54, 30), 30, fg)
    elif name == "app":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#3daee9"))
        p.drawRoundedRect(QRectF(4, 4, 56, 56), 12, 12)
        dp = QPen(QColor("white"), 4, Qt.PenStyle.DashLine)
        p.setPen(dp)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(14, 14, 36, 36))


def app_icon():
    """The SVG app icon (installed or from the checkout), else a drawn fallback."""
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (
        os.path.join(os.path.dirname(here), "data", "skrynszot.svg"),
        os.path.expanduser("~/.local/share/icons/hicolor/scalable/apps/skrynszot.svg"),
        "/usr/share/icons/hicolor/scalable/apps/skrynszot.svg",
    ):
        if os.path.exists(path):
            icon = QIcon(path)
            if not icon.pixmap(32, 32).isNull():  # needs the Qt SVG plugin
                return icon
    return make_icon("app")


def make_icon(name, fg="#e8e8e8"):
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _draw(name, p, fg)
    p.end()
    return QIcon(pix)


def color_icon(color, size=24):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(128, 128, 128), 1.5))
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(2, 2, size - 4, size - 4), 5, 5)
    p.end()
    return QIcon(pix)
