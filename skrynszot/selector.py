"""Full-screen overlay showing the frozen screenshot; drag to pick a region."""
from PyQt6.QtCore import QObject, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPixmap, QRegion
from PyQt6.QtWidgets import QWidget

ACCENT = QColor("#3daee9")


class RegionSelector(QObject):
    """Shows one overlay per monitor and emits the chosen rect in image pixels."""

    selected = pyqtSignal(QRect)
    cancelled = pyqtSignal()

    def __init__(self, image, hint=None, accent=None):
        super().__init__()
        self.image = image
        self.finished = False
        self.hint = hint or "Drag to select  ·  Enter: whole screen  ·  Esc / right-click: cancel"
        self.accent = QColor(accent) if accent else ACCENT
        # filled in on success: the monitor and the rect in its logical coordinates
        self.result_screen = None
        self.result_logical = None
        screens = QGuiApplication.screens()
        self.virt = screens[0].virtualGeometry()
        # image pixels per logical pixel (HiDPI / fractional scaling)
        self.scale = image.width() / max(1, self.virt.width())
        self.overlays = []
        for s in screens:
            g = s.geometry()
            src = QRectF(
                (g.x() - self.virt.x()) * self.scale,
                (g.y() - self.virt.y()) * self.scale,
                g.width() * self.scale,
                g.height() * self.scale,
            ).toAlignedRect()
            pix = QPixmap.fromImage(image.copy(src))
            pix.setDevicePixelRatio(self.scale)
            self.overlays.append(_Overlay(self, s, pix))

    def start(self):
        for o in self.overlays:
            o.showFullScreen()
            o.raise_()
            o.activateWindow()

    def to_image_rect(self, screen, logical_rect):
        self.result_screen, self.result_logical = screen, QRect(logical_rect)
        g = screen.geometry()
        r = QRectF(logical_rect).translated(g.x() - self.virt.x(), g.y() - self.virt.y())
        r = QRectF(r.x() * self.scale, r.y() * self.scale, r.width() * self.scale, r.height() * self.scale)
        return r.toAlignedRect().intersected(self.image.rect())

    def finish(self, rect):
        if self.finished:
            return
        self.finished = True
        self._close_all()
        if rect is None or rect.isEmpty():
            self.cancelled.emit()
        else:
            self.selected.emit(rect)

    def _close_all(self):
        for o in self.overlays:
            o.close()


class _Overlay(QWidget):
    def __init__(self, ctl, screen, pixmap):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.ctl = ctl
        self.scr = screen
        self.pix = pixmap
        self.origin = None
        self.cur = None
        self.mouse = None
        self.setWindowTitle("Skrynszot – select region")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())

    # --- helpers -------------------------------------------------------
    def sel_rect(self):
        if self.origin is None or self.cur is None:
            return QRect()
        return QRect(self.origin, self.cur).normalized()

    # --- events --------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.origin = self.cur = e.position().toPoint()
            self.update()
        elif e.button() == Qt.MouseButton.RightButton:
            if self.origin is not None:
                self.origin = self.cur = None
                self.update()
            else:
                self.ctl.finish(None)

    def mouseMoveEvent(self, e):
        self.mouse = e.position().toPoint()
        if self.origin is not None:
            self.cur = self.mouse
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self.origin is None:
            return
        self.cur = e.position().toPoint()
        r = self.sel_rect()
        if r.width() >= 3 and r.height() >= 3:
            self.ctl.finish(self.ctl.to_image_rect(self.scr, r))
        else:
            self.origin = self.cur = None
            self.update()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            self.ctl.finish(None)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F, Qt.Key.Key_Space):
            self.ctl.finish(self.ctl.to_image_rect(self.scr, self.rect()))

    def closeEvent(self, e):
        # window closed by the compositor (e.g. Super+Q) -> treat as cancel
        if not self.ctl.finished:
            self.ctl.finish(None)
        super().closeEvent(e)

    # --- drawing -------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.pix)
        sel = self.sel_rect()

        dim = QRegion(self.rect())
        if not sel.isEmpty():
            dim = dim.subtracted(QRegion(sel))
        p.setClipRegion(dim)
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))
        p.setClipping(False)

        if sel.isEmpty():
            if self.mouse is not None:
                p.setPen(QPen(QColor(255, 255, 255, 110), 1))
                p.drawLine(0, self.mouse.y(), self.width(), self.mouse.y())
                p.drawLine(self.mouse.x(), 0, self.mouse.x(), self.height())
            self._hint(p)
            return

        p.setPen(QPen(self.ctl.accent, 1))
        p.drawRect(sel.adjusted(0, 0, -1, -1))

        s = self.ctl.scale
        label = f"{round(sel.width() * s)} × {round(sel.height() * s)}"
        f = QFont()
        f.setPointSize(10)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        tw, th = fm.horizontalAdvance(label) + 12, fm.height() + 6
        x = sel.left()
        y = sel.top() - th - 4
        if y < 0:
            y = sel.top() + 4
            x = sel.left() + 4
        box = QRect(min(x, self.width() - tw), y, tw, th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 180))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor("white"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def _hint(self, p):
        text = self.ctl.hint
        f = QFont()
        f.setPointSize(11)
        p.setFont(f)
        fm = p.fontMetrics()
        w, h = fm.horizontalAdvance(text) + 32, fm.height() + 16
        box = QRect((self.width() - w) // 2, 40, w, h)
        if self.mouse is not None and box.adjusted(-20, -20, 20, 20).contains(self.mouse):
            box.moveTop(self.height() - h - 40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 190))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor("white"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
