"""Annotation items placed on the editor's QGraphicsScene.

Scene coordinates are screenshot pixels. Every item implements:
    update_geometry(start, end, constrain)  - while being drawn with the mouse
    is_trivial()                            - True if the drag was too small
    set_color(QColor) / set_width(float)    - restyle when selected
"""
import math

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF,
)
from PyQt6.QtWidgets import (
    QGraphicsDropShadowEffect, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem,
    QGraphicsRectItem, QGraphicsTextItem, QStyle,
)

FLAGS = QGraphicsItem.GraphicsItemFlag.ItemIsSelectable | QGraphicsItem.GraphicsItemFlag.ItemIsMovable


def make_pen(color, width):
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def draw_selection(p, rect):
    pen = QPen(QColor("#3daee9"), 1, Qt.PenStyle.DashLine)
    pen.setCosmetic(True)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(rect)


def _strip_selected(option):
    """Stop Qt's default (hard to see) selection outline; we draw our own."""
    selected = bool(option.state & QStyle.StateFlag.State_Selected)
    option.state &= ~QStyle.StateFlag.State_Selected
    return selected


def _constrained_rect(a, b, constrain):
    if constrain:  # square / circle
        d = max(abs(b.x() - a.x()), abs(b.y() - a.y()))
        b = QPointF(a.x() + math.copysign(d, b.x() - a.x()), a.y() + math.copysign(d, b.y() - a.y()))
    return QRectF(a, b).normalized()


def _constrained_end(a, b, constrain):
    if not constrain:  # snap to 45° steps
        return b
    line = QLineF(a, b)
    line.setAngle(round(line.angle() / 45.0) * 45.0)
    return line.p2()


class _StyledMixin:
    def set_color(self, c):
        pen = self.pen()
        pen.setColor(QColor(c))
        self.setPen(pen)

    def set_width(self, w):
        pen = self.pen()
        pen.setWidthF(w)
        self.setPen(pen)

    def paint(self, p, option, widget=None):
        sel = _strip_selected(option)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        super().paint(p, option, widget)
        if sel:
            draw_selection(p, self.boundingRect())


class RectItem(_StyledMixin, QGraphicsRectItem):
    def __init__(self, p, color, width):
        super().__init__(QRectF(p, p))
        pen = make_pen(color, width)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        self.setPen(pen)
        self.setFlags(FLAGS)

    def update_geometry(self, a, b, constrain=False):
        self.setRect(_constrained_rect(a, b, constrain))

    def is_trivial(self):
        r = self.rect()
        return r.width() < 2 or r.height() < 2


class EllipseItem(_StyledMixin, QGraphicsEllipseItem):
    def __init__(self, p, color, width):
        super().__init__(QRectF(p, p))
        self.setPen(make_pen(color, width))
        self.setFlags(FLAGS)

    def update_geometry(self, a, b, constrain=False):
        self.setRect(_constrained_rect(a, b, constrain))

    def is_trivial(self):
        r = self.rect()
        return r.width() < 2 or r.height() < 2


class LineItem(_StyledMixin, QGraphicsLineItem):
    def __init__(self, p, color, width):
        super().__init__(QLineF(p, p))
        self.setPen(make_pen(color, width))
        self.setFlags(FLAGS)

    def update_geometry(self, a, b, constrain=False):
        self.setLine(QLineF(a, _constrained_end(a, b, constrain)))

    def is_trivial(self):
        return self.line().length() < 2


class PenItem(_StyledMixin, QGraphicsPathItem):
    def __init__(self, p, color, width):
        super().__init__()
        self.setPen(make_pen(color, width))
        self.setFlags(FLAGS)
        self.start = p
        self.points = 1

    def update_geometry(self, a, b, constrain=False):
        # a path holding only a moveTo is "empty" and gets dropped by Qt,
        # so the first segment is built from the remembered start point
        if self.points == 1:
            path = QPainterPath()
            path.moveTo(self.start)
        else:
            path = self.path()
        path.lineTo(b)
        self.points += 1
        self.setPath(path)

    def is_trivial(self):
        return self.points < 2


class HighlighterItem(PenItem):
    """Wide translucent marker stroke (visible on both light and dark UIs)."""

    def __init__(self, p, color, width):
        super().__init__(p, color, width)
        pen = self.pen()
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        self.setPen(pen)
        self.setOpacity(0.4)

    def update_geometry(self, a, b, constrain=False):
        if constrain:  # straight horizontal-ish line from start
            path = QPainterPath()
            path.moveTo(a)
            path.lineTo(_constrained_end(a, b, True))
            self.points = 2
            self.setPath(path)
        else:
            super().update_geometry(a, b)


class ArrowItem(QGraphicsItem):
    def __init__(self, p, color, width):
        super().__init__()
        self.line = QLineF(p, p)
        self.color = QColor(color)
        self.width = width
        self.setFlags(FLAGS)

    def head_len(self):
        return 10 + self.width * 3

    def update_geometry(self, a, b, constrain=False):
        self.prepareGeometryChange()
        self.line = QLineF(a, _constrained_end(a, b, constrain))
        self.update()

    def is_trivial(self):
        return self.line.length() < 4

    def set_color(self, c):
        self.color = QColor(c)
        self.update()

    def set_width(self, w):
        self.prepareGeometryChange()
        self.width = w
        self.update()

    def _head(self):
        l = self.line
        length = l.length()
        h = min(self.head_len(), length * 0.7)
        ang = math.atan2(l.dy(), l.dx())
        tip = l.p2()
        spread = math.radians(24)

        def back(a, d):
            return QPointF(tip.x() - math.cos(a) * d, tip.y() - math.sin(a) * d)

        left, right = back(ang - spread, h), back(ang + spread, h)
        base = back(ang, h * 0.75)
        return QPolygonF([tip, left, base, right]), base

    def boundingRect(self):
        m = self.head_len() + self.width
        return QRectF(self.line.p1(), self.line.p2()).normalized().adjusted(-m, -m, m, m)

    def shape(self):
        path = QPainterPath()
        path.moveTo(self.line.p1())
        path.lineTo(self.line.p2())
        stroker = QPainterPathStroker()
        stroker.setWidth(self.width + 10)
        out = stroker.createStroke(path)
        out.addPolygon(self._head()[0])
        return out

    def paint(self, p, option, widget=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        poly, base = self._head()
        p.setPen(make_pen(self.color, self.width))
        p.drawLine(QLineF(self.line.p1(), base))
        p.setPen(QPen(self.color, 1))
        p.setBrush(self.color)
        p.drawPolygon(poly)
        if self.isSelected():
            draw_selection(p, self.boundingRect())


class CounterItem(QGraphicsItem):
    """Numbered circle for marking steps (1, 2, 3...)."""

    def __init__(self, center, number, color, width):
        super().__init__()
        self.setPos(center)
        self.number = number
        self.color = QColor(color)
        self.width = width
        self.setFlags(FLAGS)

    def radius(self):
        return 10 + self.width * 2

    def set_color(self, c):
        self.color = QColor(c)
        self.update()

    def set_width(self, w):
        self.prepareGeometryChange()
        self.width = w
        self.update()

    def boundingRect(self):
        r = self.radius() + 2
        return QRectF(-r, -r, 2 * r, 2 * r)

    def shape(self):
        path = QPainterPath()
        r = self.radius()
        path.addEllipse(QPointF(0, 0), r, r)
        return path

    def paint(self, p, option, widget=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.radius()
        p.setPen(QPen(QColor(255, 255, 255, 220), max(1.5, r / 10)))
        p.setBrush(self.color)
        p.drawEllipse(QPointF(0, 0), r, r)
        lum = 0.299 * self.color.red() + 0.587 * self.color.green() + 0.114 * self.color.blue()
        p.setPen(QColor("black") if lum > 160 else QColor("white"))
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(r * 1.1))
        p.setFont(f)
        p.drawText(QRectF(-r, -r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, str(self.number))
        if self.isSelected():
            draw_selection(p, self.boundingRect())


class PixelateItem(QGraphicsRectItem):
    """Hides what's under it by pixelating the original screenshot."""

    def __init__(self, p, base_image, block):
        super().__init__(QRectF(p, p))
        self.base = base_image
        self.block = max(4, int(block))
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setFlags(FLAGS)

    def update_geometry(self, a, b, constrain=False):
        self.setRect(_constrained_rect(a, b, constrain))

    def is_trivial(self):
        r = self.rect()
        return r.width() < 3 or r.height() < 3

    def set_color(self, c):
        pass

    def set_width(self, w):
        pass

    def paint(self, p, option, widget=None):
        scene_r = self.mapRectToScene(self.rect()).toAlignedRect().intersected(self.base.rect())
        if not scene_r.isEmpty():
            b = self.block
            small = self.base.copy(scene_r).scaled(
                max(1, scene_r.width() // b), max(1, scene_r.height() // b),
                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )
            big = small.scaled(
                scene_r.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation
            )
            p.drawImage(self.mapRectFromScene(QRectF(scene_r)), big)
        if self.isSelected():
            draw_selection(p, self.rect())


class TextItem(QGraphicsTextItem):
    """Editable text. Click elsewhere / Esc / Ctrl+Enter to finish editing."""

    def __init__(self, pos, color, font_px, on_finished):
        super().__init__()
        self.setDefaultTextColor(QColor(color))
        f = QFont()
        f.setPixelSize(int(font_px))
        f.setBold(True)
        self.setFont(f)
        self.setPos(pos)
        self.setFlags(FLAGS)
        halo = QGraphicsDropShadowEffect()  # keeps text readable on busy backgrounds
        halo.setOffset(0, 0)
        halo.setBlurRadius(max(4, font_px / 3))
        halo.setColor(QColor(0, 0, 0, 230))
        self.setGraphicsEffect(halo)
        self.on_finished = on_finished
        self.is_new = True

    # restyling
    def set_color(self, c):
        self.setDefaultTextColor(QColor(c))

    def set_width(self, w):
        pass

    def set_font_px(self, px):
        f = self.font()
        f.setPixelSize(int(px))
        self.setFont(f)

    @property
    def editing(self):
        return self.textInteractionFlags() != Qt.TextInteractionFlag.NoTextInteraction

    def start_editing(self):
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        cur = self.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self.setTextCursor(cur)

    def stop_editing(self):
        if not self.editing:
            return
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        cur = self.textCursor()
        cur.clearSelection()
        self.setTextCursor(cur)
        self.on_finished(self)

    def keyPressEvent(self, e):
        ctrl_enter = e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
            e.modifiers() & Qt.KeyboardModifier.ControlModifier
        )
        if e.key() == Qt.Key.Key_Escape or ctrl_enter:
            self.clearFocus()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        # losing focus because a dialog/other window popped up shouldn't end editing
        if e.reason() != Qt.FocusReason.ActiveWindowFocusReason:
            self.stop_editing()

    def mouseDoubleClickEvent(self, e):
        if not self.editing:
            self.start_editing()
        super().mouseDoubleClickEvent(e)

    def paint(self, p, option, widget=None):
        sel = _strip_selected(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        super().paint(p, option, widget)
        if sel or self.editing:
            draw_selection(p, self.boundingRect())
