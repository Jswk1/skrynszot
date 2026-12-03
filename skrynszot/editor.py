"""Screenshot editor: annotate, then copy to clipboard or save."""
import os
import shutil
import subprocess
from datetime import datetime

from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QStandardPaths, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction, QActionGroup, QColor, QGuiApplication, QImage, QKeySequence, QPainter, QPixmap,
    QUndoCommand, QUndoStack,
)
from PyQt6.QtWidgets import (
    QColorDialog, QFileDialog, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QLabel,
    QMainWindow, QMessageBox, QSizePolicy, QSpinBox, QToolBar, QWidget,
)

from . import items as it
from .paths import log
from .icons import app_icon, color_icon, make_icon

TOOLS = [
    # id, label, shortcut
    ("select", "Select / move", "V"),
    ("rect", "Rectangle", "R"),
    ("ellipse", "Ellipse", "E"),
    ("arrow", "Arrow", "A"),
    ("line", "Line", "L"),
    ("pen", "Pen", "P"),
    ("highlighter", "Highlighter", "H"),
    ("text", "Text", "T"),
    ("counter", "Step counter", "N"),
    ("pixelate", "Pixelate (hide sensitive info)", "B"),
]
SWATCHES = ["#e53935", "#fdd835", "#43a047", "#1e88e5", "#ffffff", "#000000"]


def default_save_dir():
    pics = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return os.path.join(pics or os.path.expanduser("~"), "Screenshots")


# --- undo commands ------------------------------------------------------
class AddCmd(QUndoCommand):
    def __init__(self, scene, item, text="Add"):
        super().__init__(text)
        self.scene, self.item = scene, item

    def redo(self):
        if self.item.scene() is None:
            self.scene.addItem(self.item)

    def undo(self):
        self.scene.removeItem(self.item)


class RemoveCmd(QUndoCommand):
    def __init__(self, scene, items_):
        super().__init__("Delete")
        self.scene, self.items = scene, list(items_)

    def redo(self):
        for i in self.items:
            if i.scene() is not None:
                self.scene.removeItem(i)

    def undo(self):
        for i in self.items:
            self.scene.addItem(i)


class MoveCmd(QUndoCommand):
    def __init__(self, moves):
        super().__init__("Move")
        self.moves = moves  # item -> (old, new)

    def redo(self):
        for i, (_, new) in self.moves.items():
            i.setPos(new)

    def undo(self):
        for i, (old, _) in self.moves.items():
            i.setPos(old)


# --- canvas ---------------------------------------------------------------
class Canvas(QGraphicsView):
    def __init__(self, editor, scene):
        super().__init__(scene)
        self.ed = editor
        self.drawing = None
        self.start = None
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#1e1e1e"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

    def editing_text(self):
        f = self.scene().focusItem()
        return isinstance(f, it.TextItem) and f.editing

    def mousePressEvent(self, e):
        tool = self.ed.tool
        if e.button() != Qt.MouseButton.LeftButton or tool == "select":
            super().mousePressEvent(e)
            if tool == "select":
                self.ed.begin_move()
            return
        sp = self.mapToScene(e.position().toPoint())

        if tool == "text":
            hit = self.itemAt(e.position().toPoint())
            if isinstance(hit, it.TextItem):
                if not hit.editing:
                    hit.start_editing()
                super().mousePressEvent(e)
                return
            if self.editing_text():  # click away just finishes the current text
                self.scene().clearFocus()
                return
            self.ed.create_text(sp)
            return

        if self.editing_text():
            self.scene().clearFocus()
        if tool == "counter":
            self.ed.push(AddCmd(self.scene(), self.ed.new_counter(sp)))
            return
        self.start = sp
        self.drawing = self.ed.new_item(tool, sp)
        self.scene().addItem(self.drawing)

    def mouseMoveEvent(self, e):
        if self.drawing is not None:
            sp = self.mapToScene(e.position().toPoint())
            shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.drawing.update_geometry(self.start, sp, shift)
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.drawing is not None and e.button() == Qt.MouseButton.LeftButton:
            item, self.drawing = self.drawing, None
            if item.is_trivial():
                self.scene().removeItem(item)
            else:
                self.ed.push(AddCmd(self.scene(), item))
            return
        super().mouseReleaseEvent(e)
        if self.ed.tool == "select":
            self.ed.end_move()

    def keyPressEvent(self, e):
        if self.editing_text():
            super().keyPressEvent(e)
            return
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.ed.delete_selected()
        elif e.key() == Qt.Key.Key_Escape:
            self.ed.copy_and_close()
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.ed.zoom_by(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)


# --- main window ------------------------------------------------------------
class Editor(QMainWindow):
    closed = pyqtSignal(bool)  # arg: we still own the clipboard (Qt fallback)

    def __init__(self, image: QImage, dpr: float = 1.0):
        super().__init__()
        self.image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        self.dpr = dpr or 1.0
        self.tool = "rect"
        self.color = QColor(SWATCHES[0])
        self.owns_clipboard = False
        self.last_copy_size = None
        self.last_saved = None
        self._dirty_extra = False
        self._move_start = {}

        self.setWindowTitle(f"Skrynszot – {image.width()}×{image.height()}")
        self.setWindowIcon(app_icon())

        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(QRectF(self.image.rect()))
        bg = QGraphicsPixmapItem(QPixmap.fromImage(self.image))
        bg.setZValue(-1000)
        bg.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene.addItem(bg)
        self.undo = QUndoStack(self)
        self.undo.cleanChanged.connect(self._update_title)

        self.view = Canvas(self, self.scene)
        self.setCentralWidget(self.view)
        self._build_toolbar()
        self.zoom_label = QLabel()
        self.statusBar().addPermanentWidget(self.zoom_label)
        self.statusBar().showMessage(
            "Draw with the selected tool · Shift: constrain · Ctrl+wheel: zoom · "
            "Ctrl+C: copy · Ctrl+S: save · Esc: copy & close", 8000)
        self._initial_size()
        self.set_tool("rect")

    # ---- UI construction -------------------------------------------------
    def _build_toolbar(self):
        tb = QToolBar("Tools")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self.toolbar = tb

        self.tool_actions = {}
        group = QActionGroup(self)
        for tid, label, key in TOOLS:
            a = QAction(make_icon(tid), label, self)
            a.setCheckable(True)
            a.setShortcut(QKeySequence(key))
            a.setToolTip(f"{label}  ({key})")
            a.triggered.connect(lambda _=False, t=tid: self.set_tool(t))
            group.addAction(a)
            tb.addAction(a)
            self.tool_actions[tid] = a
        tb.addSeparator()

        self.color_action = QAction(color_icon(self.color), "Color…", self)
        self.color_action.setToolTip("Pick a custom color")
        self.color_action.triggered.connect(self.pick_color)
        tb.addAction(self.color_action)
        for c in SWATCHES:
            a = QAction(color_icon(c, 18), c, self)
            a.setToolTip(c)
            a.triggered.connect(lambda _=False, col=c: self.set_color(QColor(col)))
            tb.addAction(a)
        tb.addSeparator()

        tb.addWidget(QLabel(" Width "))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 30)
        self.width_spin.setValue(4)
        self.width_spin.setToolTip("Line width (also size of step counters)")
        self.width_spin.valueChanged.connect(self._width_changed)
        tb.addWidget(self.width_spin)
        tb.addWidget(QLabel("  Font "))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 200)
        self.font_spin.setValue(22)
        self.font_spin.setToolTip("Text size")
        self.font_spin.valueChanged.connect(self._font_changed)
        tb.addWidget(self.font_spin)
        tb.addSeparator()

        undo = self.undo.createUndoAction(self, "Undo")
        undo.setIcon(make_icon("undo"))
        undo.setShortcut(QKeySequence.StandardKey.Undo)
        undo.setToolTip("Undo (Ctrl+Z)")
        redo = self.undo.createRedoAction(self, "Redo")
        redo.setIcon(make_icon("redo"))
        redo.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        redo.setToolTip("Redo (Ctrl+Shift+Z)")
        tb.addAction(undo)
        tb.addAction(redo)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        def act(text, keys, slot, tip):
            a = QAction(text, self)
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setToolTip(tip)
            a.triggered.connect(slot)
            self.addAction(a)
            return a

        tb.addAction(act("Copy", ["Ctrl+C"], self.copy_to_clipboard, "Copy image to clipboard (Ctrl+C)"))
        tb.addAction(act("Save", ["Ctrl+S"], self.quick_save, f"Save to {default_save_dir()} (Ctrl+S)"))
        tb.addAction(act("Save as…", ["Ctrl+Shift+S"], self.save_as, "Save as… (Ctrl+Shift+S)"))
        act("Zoom in", ["Ctrl++", "Ctrl+="], lambda: self.zoom_by(1.25), "")
        act("Zoom out", ["Ctrl+-"], lambda: self.zoom_by(0.8), "")
        act("Fit", ["Ctrl+0"], self.fit, "")
        act("Actual size", ["Ctrl+1"], self.actual_size, "")
        act("Select all", ["Ctrl+A"], self._select_all, "")

    def _initial_size(self):
        screen = QGuiApplication.primaryScreen().availableGeometry()
        w = self.image.width() / self.dpr + 40
        h = self.image.height() / self.dpr + 110
        mw, mh = screen.width() * 0.9, screen.height() * 0.9
        self._too_big = w > mw or h > mh
        # never narrower than the toolbar, so Copy / Save are always visible
        tb_w = min(self.toolbar.sizeHint().width() + 16, screen.width())
        self.setMinimumWidth(tb_w)
        self.resize(int(max(tb_w, min(w, mw))), int(max(420, min(h, mh))))

    def copy_and_close(self):
        """Esc: copy the annotated image to the clipboard and close.

        The close is delayed a moment: on Wayland the compositor must accept the
        new selection while our window still exists and has keyboard focus."""
        self.copy_to_clipboard()
        self.statusBar().showMessage("Copied to clipboard")
        QTimer.singleShot(250, self.close)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.fit if self._too_big else self.actual_size)

    # ---- state ---------------------------------------------------------
    def width_px(self):
        return self.width_spin.value() * self.dpr

    def font_px(self):
        return self.font_spin.value() * self.dpr

    def set_tool(self, tid):
        self.tool = tid
        self.tool_actions[tid].setChecked(True)
        if tid == "select":
            self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
            self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
            cursor = Qt.CursorShape.IBeamCursor if tid == "text" else Qt.CursorShape.CrossCursor
            self.view.viewport().setCursor(cursor)
            if not self.view.editing_text():
                self.scene.clearSelection()

    def set_color(self, c):
        self.color = QColor(c)
        self.color_action.setIcon(color_icon(self.color))
        for i in self._targets():
            i.set_color(self.color)
            if isinstance(i, it.TextItem) and i.editing:
                # recolor typed text too
                cur = i.textCursor()
                cur.select(cur.SelectionType.Document)
                fmt = cur.charFormat()
                fmt.setForeground(self.color)
                cur.mergeCharFormat(fmt)
        self.view.setFocus()

    def pick_color(self):
        c = QColorDialog.getColor(self.color, self, "Annotation color",
                                  QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if c.isValid():
            self.set_color(c)

    def _targets(self):
        sel = list(self.scene.selectedItems())
        f = self.scene.focusItem()
        if isinstance(f, it.TextItem) and f not in sel:
            sel.append(f)
        return sel

    def _width_changed(self, _):
        for i in self._targets():
            i.set_width(self.width_px() * (3 if isinstance(i, it.HighlighterItem) else 1))

    def _font_changed(self, _):
        for i in self._targets():
            if isinstance(i, it.TextItem):
                i.set_font_px(self.font_px())

    # ---- item creation ---------------------------------------------------
    def new_item(self, tool, p):
        w, c = self.width_px(), self.color
        if tool == "rect":
            return it.RectItem(p, c, w)
        if tool == "ellipse":
            return it.EllipseItem(p, c, w)
        if tool == "arrow":
            return it.ArrowItem(p, c, w)
        if tool == "line":
            return it.LineItem(p, c, w)
        if tool == "pen":
            return it.PenItem(p, c, w)
        if tool == "highlighter":
            return it.HighlighterItem(p, c, max(12 * self.dpr, w * 3))
        if tool == "pixelate":
            return it.PixelateItem(p, self.image, 10 * self.dpr)
        raise ValueError(tool)

    def new_counter(self, p):
        nums = [i.number for i in self.scene.items() if isinstance(i, it.CounterItem)]
        return it.CounterItem(p, max(nums, default=0) + 1, self.color, self.width_px())

    def create_text(self, p):
        item = it.TextItem(p, self.color, self.font_px(), self.text_finished)
        item.setPos(p - QPointF(4, item.boundingRect().height() / 2))
        self.scene.addItem(item)
        item.start_editing()

    def text_finished(self, item):
        empty = not item.toPlainText().strip()
        if item.is_new:
            if empty:
                self.scene.removeItem(item)
            else:
                item.is_new = False
                self.push(AddCmd(self.scene, item, "Add text"))
        elif empty:
            self.push(RemoveCmd(self.scene, [item]))
        else:
            self._mark_dirty()

    def push(self, cmd):
        self.undo.push(cmd)

    def _mark_dirty(self):
        # text edits aren't on the undo stack; still flag unsaved changes
        self._dirty_extra = True
        self._update_title()

    # ---- selection / move / delete ----------------------------------------
    def begin_move(self):
        self._move_start = {i: i.pos() for i in self.scene.selectedItems()}

    def end_move(self):
        moves = {i: (old, i.pos()) for i, old in self._move_start.items() if i.pos() != old}
        self._move_start = {}
        if moves:
            self.push(MoveCmd(moves))

    def delete_selected(self):
        sel = self.scene.selectedItems()
        if sel:
            self.push(RemoveCmd(self.scene, sel))

    def _select_all(self):
        if self.view.editing_text():
            return
        self.set_tool("select")
        for i in self.scene.items():
            if i.flags() & i.GraphicsItemFlag.ItemIsSelectable:
                i.setSelected(True)

    # ---- zoom --------------------------------------------------------------
    def zoom_by(self, f):
        cur = self.view.transform().m11()
        f = max(0.05, min(16.0, cur * f)) / cur
        self.view.scale(f, f)
        self._update_zoom()

    def fit(self):
        self.view.resetTransform()
        self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._update_zoom()

    def actual_size(self):
        self.view.resetTransform()
        self.view.scale(1 / self.dpr, 1 / self.dpr)
        self._update_zoom()

    def _update_zoom(self):
        self.zoom_label.setText(f"{self.image.width()}×{self.image.height()}  ·  "
                                f"{round(self.view.transform().m11() * self.dpr * 100)}%")

    # ---- export ------------------------------------------------------------
    def render_image(self):
        self.scene.clearFocus()  # finish any text being edited
        selected = self.scene.selectedItems()
        self.scene.clearSelection()
        out = QImage(self.image.size(), QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.scene.render(p, QRectF(out.rect()), self.scene.sceneRect())
        p.end()
        for i in selected:
            i.setSelected(True)
        return out.convertToFormat(QImage.Format.Format_RGB32)

    def _exported(self, msg):
        self.undo.setClean()
        self._dirty_extra = False
        self._update_title()
        self.statusBar().showMessage(msg, 6000)

    def copy_to_clipboard(self):
        if self.view.editing_text():
            f = self.scene.focusItem()
            if f.textCursor().hasSelection():  # let Ctrl+C copy selected text
                QGuiApplication.clipboard().setText(f.textCursor().selectedText())
                return
        img = self.render_image()
        if shutil.which("wl-copy") and os.environ.get("WAYLAND_DISPLAY"):
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            subprocess.run(["wl-copy", "--type", "image/png"], input=bytes(buf.data()), check=False)
            self.owns_clipboard = False
        else:
            QGuiApplication.clipboard().setImage(img)
            self.owns_clipboard = True
        self.last_copy_size = img.size()
        log(f"clipboard: copied {img.width()}x{img.height()} image via "
            f"{'Qt (app keeps running to serve it)' if self.owns_clipboard else 'wl-copy'}")
        self._exported("Copied to clipboard")

    def _save(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if not self.render_image().save(path):
            QMessageBox.critical(self, "Save failed", f"Could not write:\n{path}")
            return False
        self.last_saved = path
        self._exported(f"Saved: {path}")
        return True

    def quick_save(self):
        name = datetime.now().strftime("Screenshot_%Y-%m-%d_%H-%M-%S.png")
        return self._save(os.path.join(default_save_dir(), name))

    def save_as(self):
        name = datetime.now().strftime("Screenshot_%Y-%m-%d_%H-%M-%S.png")
        start = self.last_saved or os.path.join(default_save_dir(), name)
        path, _ = QFileDialog.getSaveFileName(self, "Save screenshot", start,
                                              "PNG image (*.png);;JPEG image (*.jpg *.jpeg)")
        if not path:
            return False
        if not os.path.splitext(path)[1]:
            path += ".png"
        return self._save(path)

    # ---- closing -----------------------------------------------------------
    def is_dirty(self):
        return not self.undo.isClean() or self._dirty_extra

    def _update_title(self, *_):
        star = " •" if self.is_dirty() else ""
        self.setWindowTitle(f"Skrynszot – {self.image.width()}×{self.image.height()}{star}")

    def closeEvent(self, e):
        self.scene.clearFocus()
        if self.is_dirty():
            r = QMessageBox.question(
                self, "Unsaved annotations",
                "Your annotations haven't been saved or copied. Save before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
            if r == QMessageBox.StandardButton.Cancel or (
                    r == QMessageBox.StandardButton.Save and not self.quick_save()):
                e.ignore()
                return
        e.accept()
        self.closed.emit(self.owns_clipboard)
