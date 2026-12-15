"""Display the Windows HTTPS association without accessing browser profiles."""
import ctypes
import sys

from PyQt6.QtCore import Qt, QThreadPool, pyqtSignal
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QWidget
from qfluentwidgets import CaptionLabel


def default_browser_name():
    if sys.platform != "win32":
        return ""
    try:
        # ASSOCF_IS_PROTOCOL, ASSOCSTR_FRIENDLYAPPNAME
        name = ctypes.create_unicode_buffer(512)
        length = ctypes.c_ulong(len(name))
        result = ctypes.windll.shlwapi.AssocQueryStringW(
            0x1000, 4, "https", None, name, ctypes.byref(length))
        return name.value.strip() if result == 0 else ""
    except (AttributeError, OSError):
        return ""


class DefaultBrowserRow(QWidget):
    resolved = pyqtSignal(str)

    def __init__(self, translator):
        super().__init__()
        self.translate = translator.translate
        self.pending = False
        self.refresh_requested = False
        self.name = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.title = CaptionLabel()
        self.title.setWordWrap(True)
        self.status = CaptionLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.title, 1)
        row.addWidget(self.status)
        self.resolved.connect(self.on_result)
        QApplication.instance().applicationStateChanged.connect(self.on_state)

        self.render()

    def render(self):
        self.title.setText(self.translate("default_browser_label"))
        self.setToolTip(self.translate("default_browser_hint"))
        if self.name is None:
            self.status.setText("…")
        else:
            self.status.setText(self.name or self.translate("default_browser_unknown"))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def on_state(self, state):
        if state == Qt.ApplicationState.ApplicationActive:
            self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        if self.pending:
            self.refresh_requested = True
            return
        self.pending = True

        def run():
            name = default_browser_name()
            try:
                self.resolved.emit(name)
            except RuntimeError:
                pass  # The settings window closed.

        QThreadPool.globalInstance().start(run)

    def on_result(self, name):
        self.pending = False
        self.name = name
        self.render()
        if self.refresh_requested:
            self.refresh_requested = False
            self.refresh()
