"""Clipboard helpers.

Files are offered the same way file managers do it (text/uri-list +
x-special/gnome-copied-files). Browsers turn that into a pasted File, so
rich-text editors on websites receive it like a drag & dropped upload.
"""
from PyQt6.QtCore import QMimeData, QUrl
from PyQt6.QtGui import QGuiApplication


def copy_file(path, mime_type=None, inline_bytes=False):
    url = QUrl.fromLocalFile(path)
    md = QMimeData()
    md.setUrls([url])
    md.setData("x-special/gnome-copied-files", b"copy\n" + bytes(url.toEncoded()))
    if inline_bytes and mime_type:
        with open(path, "rb") as f:
            md.setData(mime_type, f.read())
    QGuiApplication.clipboard().setMimeData(md)
