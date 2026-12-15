"""Show file metadata only while the settings control is visible."""
import os
import stat
from datetime import datetime

from PyQt6.QtCore import QThreadPool, QTimer, pyqtSignal
from qfluentwidgets import CaptionLabel


def file_status(path):
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return "cookie_file_unavailable", ""
        if not info.st_size:
            return "cookie_file_empty", ""
        return "cookie_file_modified", datetime.fromtimestamp(info.st_mtime).strftime("%d.%m.%Y %H:%M:%S")
    except (OSError, ValueError, OverflowError):
        return "cookie_file_unavailable", ""


class FileStatusLabel(CaptionLabel):
    ready = pyqtSignal(str, str, str)

    def __init__(self, translator):
        super().__init__()
        self.translate = translator.translate
        self.path = ""
        self.pending = False
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.ready.connect(self.apply_status)
        self.hide()

    def set_path(self, path):
        if self.path != path:
            self.clear()
            self.path = path
        self.setVisible(bool(path))
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.pending or not self.path or not self.isVisible():
            return
        path = self.path
        self.pending = True

        def run():
            result = file_status(path)
            try:
                self.ready.emit(path, *result)
            except RuntimeError:
                pass  # Settings were closed during the check.

        QThreadPool.globalInstance().start(run)

    def apply_status(self, path, key, time):
        self.pending = False
        if path == self.path:
            self.setText(self.translate(key).replace("{time}", time))
        else:
            self.refresh()
