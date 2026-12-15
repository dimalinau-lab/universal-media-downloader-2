import os
import pytest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QThreadPool
from PyQt6.QtWidgets import QApplication

from app.default_browser import DefaultBrowserRow, default_browser_name
from app.translation import Translator


def test_system_query():
    with patch("app.default_browser.sys.platform", "win32"), patch(
        "app.default_browser.ctypes.windll", create=True
    ) as win:
        def resolve(flags, field, protocol, verb, output, size):
            assert protocol == "https"
            output.value = "Example Browser"
            return 0
        query = win.shlwapi.AssocQueryStringW
        query.side_effect = resolve
        assert default_browser_name() == "Example Browser"
        query.side_effect = OSError()
        assert default_browser_name() == ""
    with patch("app.default_browser.sys.platform", "linux"):
        assert default_browser_name() == ""


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def test_default_browser_row(app):
    tr = Translator()
    row = DefaultBrowserRow(tr)

    def settle():
        for _ in range(4):
            assert QThreadPool.globalInstance().waitForDone(3000)
            app.processEvents()
            if not row.pending:
                return
        assert not row.pending

    with patch("app.default_browser.default_browser_name", return_value="Google Chrome") as detect:
        row.show()
        settle()
        assert row.status.text() == "Google Chrome"
        detect.return_value = "Microsoft Edge"
        row.on_state(Qt.ApplicationState.ApplicationActive)
        settle()
        assert row.status.text() == "Microsoft Edge"
        row.hide()
        detect.reset_mock()
        row.on_state(Qt.ApplicationState.ApplicationActive)
        settle()
        assert not row.status.isVisible()
        detect.assert_not_called()
        detect.return_value = ""
        row.show()
        settle()
        for language in ("ru", "en", "uk"):
            tr.set_language(language)
            row.render()
            assert row.status.text() == tr.translate("default_browser_unknown")
            assert "default_browser_" not in row.title.text() + row.toolTip()
    assert not hasattr(row, "switch")
    row.close()
