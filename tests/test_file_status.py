import os
from unittest.mock import Mock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QSettings, QThreadPool
from PyQt6.QtWidgets import QApplication, QWidget

from app.file_status import file_status
from app.settings_tab import SettingsTab
from app.translation import Translator


def test_metadata_only(tmp_path):
    path = tmp_path / "example.txt"
    assert file_status(path)[0] == "cookie_file_unavailable"
    assert file_status(tmp_path)[0] == "cookie_file_unavailable"
    path.touch()
    assert file_status(path)[0] == "cookie_file_empty"
    path.write_text("test")
    with patch("builtins.open", side_effect=AssertionError):
        key, stamp = file_status(path)
        assert key == "cookie_file_modified" and stamp
        os.utime(path, (1000000000, 1000000000))
        assert file_status(path)[1] != stamp


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


def test_local_source_ui(qt, tmp_path):
    tr = Translator()
    parent = QWidget()
    parent.settings = QSettings(str(tmp_path / "cfg.ini"), QSettings.Format.IniFormat)
    parent.thread_pool = QThreadPool()
    parent.ffmpeg_path = ""
    parent.on_theme_change = Mock()
    parent.on_language_change = Mock()
    path = tmp_path / "example.txt"
    parent.settings.setValue("cookies_path", str(path))
    with patch.object(SettingsTab, "detect_available_browsers"):
        tab = SettingsTab(tr, parent)
    assert not hasattr(tab, "site_auth")
    assert tab.cookies_options_widget.isHidden()
    assert tab.cookies_options_widget.isAncestorOf(tab.default_browser)
    tab.cookies_checkbox.setChecked(True)
    tab.rb_cookie_file.setChecked(True)
    assert not tab.cookies_options_widget.isHidden()
    label = tab.cookie_file_status
    assert label.path == str(path)
    for lang in ("ru", "en", "uk"):
        tr.set_language(lang)
        assert tab.accordion_sections["cookies"].summary_label.text() == tr.translate("cookie_file")
        label.apply_status(str(path), "cookie_file_empty", "")
        assert label.text() == tr.translate("cookie_file_empty")
    tab.rb_cookie_browser.setChecked(True)
    label.apply_status(str(path), "cookie_file_modified", "stale")
    assert not label.path and not label.text() and label.isHidden()
    tab.rb_cookie_file.setChecked(True)
    tab.cookies_checkbox.setChecked(False)
    assert not label.path and not label.timer.isActive()
    assert tab.cookies_options_widget.isHidden()
    tab.cookies_checkbox.setChecked(True)
    assert tab.rb_cookie_file.isChecked() and label.path == str(path)
    assert not tab.cookies_options_widget.isHidden()
    parent.close()


def test_visible_refresh(qt, tmp_path):
    from app.file_status import FileStatusLabel
    tr = Translator()
    label = FileStatusLabel(tr)
    path = tmp_path / "sample"
    label.set_path(str(path))
    qt.processEvents()
    assert label.timer.isActive()
    for key in ("cookie_file_unavailable", "cookie_file_empty"):
        label.refresh()
        assert QThreadPool.globalInstance().waitForDone(3000)
        qt.processEvents()
        assert label.text() == tr.translate(key)
        path.touch()
    label.close()
    assert not label.timer.isActive()
