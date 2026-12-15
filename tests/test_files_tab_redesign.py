import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget, QMessageBox

from app import files_tab as ft
from app.translation import Translator
from app.theme_manager import ThemeManager


@pytest.fixture(scope="session")
def files_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def library(tmp_path, files_app):
    app = files_app
    parent = QWidget()
    parent.settings = QSettings(str(tmp_path / 'test.ini'), QSettings.Format.IniFormat)
    tab = ft.FilesTab(Translator(), parent)
    tab.resize(950, 630)
    parent.resize(1060, 700)
    parent.show()
    tab.show()
    files = []
    for i, name in enumerate(['video [720p].mp4', 'song.mp3', 'film.mkv']):
        path = tmp_path / name
        path.write_bytes(b'x' * (i + 1))
        files.append((str(path), 100 - i, i + 1))
    tab._on_scan_finished(0, files)
    app.processEvents()
    yield tab, files
    parent.close()
    parent.deleteLater()
    app.processEvents()


def test_summary_and_dates():
    files = [('a.MP4', 0, 1024), ('b.flac', 0, 10)]
    assert ft.is_audio_file('a.FLAC') and ft.is_video_file('a.MP4')
    assert ft.compute_files_summary(files, files[1:]) == ft.FilesSummary(2, 1, 1, 1034, 1, 10)
    assert ft.compute_selection_size(files, {'a.MP4', 'missing'}) == (1, 1024)
    assert ft.format_file_size(1024) == '1 KB'
    assert ft.format_file_size(0) == '0 B'
    assert ft.format_file_date(100, 100).startswith('Today')
    assert ft.format_file_date(100, 86500).startswith('Yesterday')


def test_inspector_and_filters(library):
    tab, files = library
    assert tab.inspector.filepath == files[0][0]
    assert tab.stats.text() == '3 файла · 6 Б'
    assert tab.inspector.values['quality'].text() == '720p'
    assert '2' in tab.filters['video'].text()
    tab.filters['audio'].click()
    assert tab.inspector.filepath == files[1][0]
    assert not tab.inspector.btn_compress.isEnabled()
    assert not tab.inspector.btn_audio.isEnabled()
    assert tab.inspector.btn_audio.toolTip()
    tab.search_input.setText('xyz')
    assert tab.stack.currentWidget() is tab.empty_page and not tab.inspector.filepath
    tab.empty.action_button.click()
    assert tab.files_list.count() == 3
    tab.hide()
    tab._on_scan_finished(0, [])
    go = Mock()
    tab.go_downloads_requested.connect(go)
    tab.empty.action_button.click()
    go.assert_called_once()


def test_view_and_sort(library):
    tab, files = library
    tab.files_list.setCurrentRow(1)
    tab.sort_combo.setCurrentIndex(2)
    tab.views['grid'].click()
    assert tab.inspector.filepath == files[1][0]
    assert isinstance(tab.files_list.itemWidget(tab.files_list.currentItem()), ft.FileGridCardWidget)
    other = ft.FilesTab(tab.translator, tab.parent_window)
    assert other.view_mode == 'grid'
    assert other.sort_combo.currentData() == 'name_asc'


def test_selection_filter_and_delete(library, monkeypatch):
    tab, files = library
    tab.btn_select.click()
    tab.batch_bar.select_all.click()
    assert tab.batch.selected_size_bytes == 6
    tab.filters['video'].click()
    assert tab.batch.selected_count == 2 and tab.batch.selected_size_bytes == 4
    question = Mock(side_effect=[QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, 'question', question)
    tab.batch_bar.delete.click()
    assert all(Path(p).exists() for p, _, _ in files)
    tab.batch_bar.delete.click()
    assert question.call_count == 2
    assert tab._all_files == files[1:2]
    assert Path(files[1][0]).exists()
    assert not tab.batch.selected_paths


def test_keyboard_and_external_removal(library, monkeypatch):
    tab, files = library
    old = files[0][0]
    tab._thumb_cache[old] = QPixmap(4, 4)
    tab.btn_select.click()
    tab.files_list.itemWidget(tab.files_list.currentItem()).check.click()
    monkeypatch.setattr(ft.QInputDialog, 'getText', lambda *a, **kw: ('part.2', True))
    QTest.keyClick(tab.files_list, Qt.Key.Key_F2)
    new = Path(old).with_name('part.2.mp4')
    assert new.exists() and tab.inspector.filepath == str(new)
    assert set(tab._thumb_cache) == tab.batch.selected_paths == {str(new)}
    QTest.keyClick(tab.files_list, Qt.Key.Key_Escape)
    assert not tab.batch.enabled
    new.unlink()
    warning = Mock()
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    QTest.keyClick(tab.files_list, Qt.Key.Key_Return)
    warning.assert_called_once()
    assert tab.inspector.filepath == files[1][0]
    QTest.keyClick(tab.files_list, Qt.Key.Key_Down)
    assert tab.inspector.filepath == files[2][0]


def test_translations_and_themes(library):
    tab, _ = library
    sets = []
    theme = ThemeManager(tab.settings, tab.parent_window)
    tab.parent_window._files_page = tab
    for language in ('ru', 'en', 'uk'):
        data = json.loads(Path('assets', language + '.json').read_text('utf8'))
        sets.append({key for key in data if key.startswith('files_')})
        tab.translator.set_language(language)
        tab.update_translations()
        assert tab.inspector.btn_play.text() == data['files_inspector_play']
        for name in ('dark', 'light'):
            tab.settings.setValue('theme', name)
            theme.apply_theme()
            QApplication.processEvents()
    assert sets[0] == sets[1] == sets[2]


def test_media_cache_and_replacement(library, monkeypatch):
    tab, files = library
    tab.parent_window.ffmpeg_path = 'ffmpeg.exe'
    started = []
    monkeypatch.setattr(tab._thumb_pool, 'start', lambda worker, priority: started.append(worker))
    tab.set_view_mode('grid')
    tab.set_view_mode('list')
    assert len(started) == 3
    assert sum(isinstance(job, ft.LocalThumbWorker) for job in started) == 2
    job = started[0]
    path = job.path
    image = ft.QImage(96, 54, ft.QImage.Format.Format_RGB32)
    job.signals.finished.emit(job.entry, {'video_height': 540}, image)
    assert tab.inspector.values['quality'].text() == '540p'
    tab.set_view_mode('grid')
    assert len(started) == 3
    assert tab.inspector.preview.source is tab._thumb_cache[path]
    tab._on_scan_finished(0, files, {path: 123})
    assert len(started) == 4
    job.signals.finished.emit(job.entry, {'video_height': 1080}, image)
    assert path not in tab._thumb_cache
    assert tab.inspector.values['quality'].text() == '720p'


def test_scroll_resize_and_restore_active_card(library):
    tab, files = library
    entries = files + [(f'film-{i}.mp4', 1, 100) for i in range(250)]
    tab._on_scan_finished(0, entries)
    tab.files_list.setCurrentRow(215)
    for mode in ('grid', 'list', 'grid', 'list'):
        tab.set_view_mode(mode)
        for height in (680, 603, 390, 600):
            tab.resize(760, height)
            QTest.qWait(25)
        assert tab.inspector.filepath == entries[215][0]
        assert 0 < len(tab._cards) < 40
        card = tab._cards[entries[215][0]]
        assert not card.title_label.geometry().intersects(card.thumbnail_label.geometry())
        assert tab.files_list.visualItemRect(tab.files_list.currentItem()).intersects(
            tab.files_list.viewport().rect())


def test_inspector_routes_and_double_click(library, monkeypatch, tmp_path):
    tab, files = library
    tab.parent_window.ffmpeg_path = 'ffmpeg.exe'
    tab.parent_window.ffprobe_path = files[0][0]
    from app import audio_convert_dialog, media_info_dialog
    for button, module, name in (
        ('play', ft, 'VideoPreviewDialog'), ('cut', ft, 'VideoCutterDialog'),
        ('compress', ft, 'VideoCompressDialog'), ('audio', audio_convert_dialog, 'AudioConvertDialog'),
        ('ffprobe', media_info_dialog, 'MediaInfoDialog'),
    ):
        dialog = Mock()
        dialog.return_value.exec.return_value = 0
        monkeypatch.setattr(module, name, dialog)
        getattr(tab.inspector, 'btn_' + button).click()
        assert dialog.call_args.args[0] == files[0][0]
        dialog.return_value.exec.assert_called_once()
    open_url = Mock()
    monkeypatch.setattr(ft.QDesktopServices, 'openUrl', open_url)
    tab.inspector.btn_folder.click()
    assert Path(open_url.call_args.args[0].toLocalFile()) == tmp_path
    tab.inspector.preview.play.click()
    assert ft.VideoPreviewDialog.call_count == 2
    card = tab._cards[files[1][0]]
    QTest.mouseClick(card, Qt.MouseButton.LeftButton)
    QTest.mouseDClick(card, Qt.MouseButton.LeftButton)
    assert tab.inspector.filepath == files[1][0]
    assert ft.VideoPreviewDialog.call_args.args[0] == files[1][0]
    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    tab.inspector.btn_delete.click()
    assert not Path(files[1][0]).exists()
    assert tab.inspector.filepath == files[2][0]


def test_partial_delete_keeps_failed_selection(library, monkeypatch):
    tab, files = library
    tab.btn_select.click()
    tab.batch_bar.select_all.click()
    remove = ft.os.remove

    def limited_remove(path):
        if path == files[1][0]:
            raise PermissionError('locked')
        remove(path)

    monkeypatch.setattr(QMessageBox, 'question', lambda *a: QMessageBox.StandardButton.Yes)
    warning = Mock()
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    monkeypatch.setattr(ft.os, 'remove', limited_remove)
    tab.delete_selected()
    warning.assert_called_once()
    assert tab.batch.selected_paths == {files[1][0]}
    assert tab.batch.selected_size_bytes == 2
    assert tab.inspector.filepath == files[1][0]


def test_rename_while_thumbnail_pending(library, monkeypatch):
    tab, files = library
    pending = []
    tab.parent_window.ffmpeg_path = "ffmpeg.exe"
    monkeypatch.setattr(tab._thumb_pool, "start", lambda job, priority: pending.append(job))
    tab.set_view_mode("grid")
    old = pending[0]
    monkeypatch.setattr(ft.QInputDialog, "getText", lambda *a, **kw: ("new name", True))
    tab.inspector.btn_rename.click()
    new = pending[-1]
    assert new.path == tab.inspector.filepath and new.path != old.path
    new.signals.finished.emit(new.entry, {"video_height": 480}, ft.QImage())
    old.signals.finished.emit(old.entry, {"video_height": 1080}, ft.QImage())
    assert tab.inspector.values["quality"].text() == "480p"
    assert old.path not in tab._meta_cache


def test_scan_uses_creation_or_modification_date(tmp_path):
    path = tmp_path / "fresh.mp4"
    path.touch()
    worker = ft.FileScanWorker(str(tmp_path), ft.VIDEO_EXTENSIONS, 1)
    received = []
    worker.signals.scanned.connect(lambda gen, rows, versions: received.extend(rows))
    worker.run()
    assert received[0][1] > 0
