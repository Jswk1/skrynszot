"""Regenerate the README screenshots from a made-up demo page (no real desktop content).

    QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python docs/make_screenshots.py
"""
import os
import subprocess
import sys
import tempfile

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel

OUT = os.path.dirname(os.path.abspath(__file__))


def demo_page(w=1280, h=760):
    """A fictional 'Plantly' garden planner dashboard with harmless sample data."""
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#f5f7fa"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    def text(x, y, s, size=14, bold=False, color="#1f2937"):
        f = QFont("Sans")
        f.setPixelSize(size)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(QColor(color))
        p.drawText(QPointF(x, y), s)

    # top bar + sidebar
    p.fillRect(0, 0, w, 56, QColor("#14532d"))
    text(24, 36, "🌱 Plantly", 20, True, "#ffffff")
    text(w - 190, 35, "Spring planner 2026", 14, False, "#d1fae5")
    p.fillRect(0, 56, 200, h - 56, QColor("#ffffff"))
    for i, item in enumerate(["Overview", "Beds", "Seeds", "Calendar", "Harvest"]):
        if i == 0:
            p.fillRect(12, 76 + i * 44, 176, 36, QColor("#dcfce7"))
        text(28, 100 + i * 44, item, 15, i == 0, "#14532d" if i == 0 else "#4b5563")

    text(232, 104, "Overview", 26, True)
    text(232, 132, "Your garden at a glance", 14, False, "#6b7280")

    # cards
    cards = [("Beds planted", "6 / 8"), ("Seeds sown", "42"), ("Next watering", "Tomorrow")]
    for i, (label, value) in enumerate(cards):
        x = 232 + i * 250
        p.setPen(QColor("#e5e7eb"))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(x, 156, 230, 104), 10, 10)
        text(x + 18, 190, label, 14, False, "#6b7280")
        text(x + 18, 234, value, 30, True, "#14532d")

    # bar chart
    p.setPen(QColor("#e5e7eb"))
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(232, 284, 480, 300), 10, 10)
    text(252, 318, "Harvest per month (kg)", 16, True)
    vals = [2, 3, 5, 8, 12, 9, 6]
    for i, v in enumerate(vals):
        bx = 262 + i * 62
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#22c55e"))
        p.drawRoundedRect(QRectF(bx, 556 - v * 17, 38, v * 17), 4, 4)
        text(bx + 6, 576, ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct"][i], 12, False, "#6b7280")

    # table
    p.setPen(QColor("#e5e7eb"))
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(732, 284, 500, 300), 10, 10)
    text(752, 318, "Upcoming tasks", 16, True)
    rows = [("Water tomatoes", "Bed 2", "Tomorrow"), ("Sow basil", "Bed 5", "Fri"),
            ("Thin carrots", "Bed 1", "Sat"), ("Feed roses", "Bed 7", "Mon")]
    for i, (task, bed, when) in enumerate(rows):
        y = 360 + i * 48
        p.setPen(QColor("#f3f4f6"))
        p.drawLine(752, y - 26, 1212, y - 26)
        text(752, y, task, 15)
        text(960, y, bed, 15, False, "#6b7280")
        text(1080, y, when, 15, False, "#6b7280")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#16a34a"))
    p.drawRoundedRect(QRectF(1072, 536, 140, 34), 8, 8)
    text(1094, 559, "+ Add task", 15, True, "#ffffff")

    # footer with a fake ID (demo for the pixelate tool)
    text(232, 640, "Garden ID: DEMO-0000-1234   ·   Invite code: PLANT-EXAMPLE", 14, False, "#6b7280")
    p.end()
    return img


def editor_shot(page):
    from skrynszot import items as it
    from skrynszot.editor import Editor

    img = page.copy(200, 60, 1080, 620)  # the "selected region"
    ed = Editor(img, 1.0)
    s = ed.scene
    red, yellow = QColor("#e53935"), QColor("#fdd835")

    def add(item):
        s.addItem(item)

    r = it.RectItem(QPointF(26, 90), red, 4)
    r.update_geometry(QPointF(26, 90), QPointF(260, 206))
    add(r)
    a = it.ArrowItem(QPointF(700, 560), red, 4)
    a.update_geometry(QPointF(700, 560), QPointF(866, 500))
    add(a)
    hl = it.HighlighterItem(QPointF(548, 295), yellow, 20)
    hl.update_geometry(QPointF(548, 295), QPointF(670, 295), True)
    add(hl)
    add(it.CounterItem(QPointF(22, 84), 1, red, 4))
    add(it.CounterItem(QPointF(530, 296), 2, red, 4))
    add(it.CounterItem(QPointF(866, 470), 3, red, 4))
    t = it.TextItem(QPointF(560, 528), red, 22, lambda _i: None)
    t.setPlainText("Add your first task here")
    add(t)
    px = it.PixelateItem(QPointF(30, 562), img, 10)
    px.update_geometry(QPointF(30, 562), QPointF(560, 590))
    add(px)
    ed.set_tool("arrow")
    ed.resize(1180, 760)
    ed.show()
    QApplication.processEvents()
    ed.actual_size()
    ed.statusBar().showMessage("Draw with the selected tool · Shift: constrain · Ctrl+C: copy · Ctrl+S: save")
    QApplication.processEvents()
    ed.grab().save(os.path.join(OUT, "editor.png"))
    ed.undo.setClean()
    ed.hide()


def recording_shot(page):
    from skrynszot import record_ui as ru

    frame = page.copy(220, 140, 1000, 460)
    tmp = tempfile.mkdtemp()
    png, mp4 = os.path.join(tmp, "f.png"), os.path.join(tmp, "Skrynszot_demo.mp4")
    frame.save(png)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", png, "-t", "12.4",
                    "-r", "30", "-pix_fmt", "yuv420p", "-c:v", "libx264", mp4], check=True)

    # the live video preview can't render headless: show the same frame as a still
    def still_preview(self):
        lbl = QLabel()
        lbl.setPixmap(QPixmap.fromImage(frame.scaledToWidth(860, Qt.TransformationMode.SmoothTransformation)))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("background:#111")
        return lbl

    ru.ResultWindow._make_preview = still_preview
    w = ru.ResultWindow(mp4, "Skrynszot_demo")
    w.resize(900, 600)
    w.show()
    QApplication.processEvents()
    w.statusBar().showMessage("GIF copied (1.8 MB) — paste with Ctrl+V")
    QApplication.processEvents()
    w.grab().save(os.path.join(OUT, "recording.png"))
    w.exported = True
    w.close()


def main():
    app = QApplication(sys.argv)
    from skrynszot.__main__ import dark_theme
    dark_theme(app)
    page = demo_page()
    editor_shot(page)
    recording_shot(page)
    print("written:", os.path.join(OUT, "editor.png"), os.path.join(OUT, "recording.png"))


if __name__ == "__main__":
    main()
