"""Offline regression scenarios for the 3.5.3 queue and settings."""
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QMessageBox

from app.download_manager import DownloadManager
from app.download_task import DownloadTask
from app.files_tab import VideoCompressDialog
from app.main_window import MainWindow
from app.settings_tab import SettingsTab, export_app_backup, import_app_backup
from app.translation import Translator


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


def new_task(number):
    task = DownloadTask(f"https://example.org/video/{number}")
    task.title = f"Video {number}"
    task.set_status(DownloadTask.Status.PENDING)
    return task


@pytest.fixture
def dm(qt, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("parallel_downloads", 1)
    settings.setValue("save_path", str(tmp_path))
    manager = DownloadManager(settings, "", Mock(), Translator())
    monkeypatch.setattr(manager, "_get_queue_file_path", lambda: str(tmp_path / "queue.json"))
    manager.tasks = [new_task(i) for i in range(3)]
    yield manager
    manager._queue_save_timer.stop()
    for task in list(manager._retry_timers):
        manager._cancel_retry_timer(task)


def finish(dm, task):
    task.set_status(DownloadTask.Status.COMPLETED)
    dm._workers[task].signals.finished.emit()


def test_disk_failure_does_not_strand_the_next_task(dm):
    a, b, c = dm.tasks
    stopped, completed = Mock(), Mock()
    dm.queue_stopped.connect(stopped)
    dm.all_downloads_finished.connect(completed)
    with patch("app.download_manager.check_disk_space_for_task",
               side_effect=[(True, 1, 2), (False, 5, 2), (True, 1, 2)]):
        dm.start_all()
        finish(dm, a)
        assert b.status == b.Status.ERROR and c.status == c.Status.DOWNLOADING
        finish(dm, c)
    assert not dm.queue_busy
    stopped.assert_called_once()
    completed.assert_not_called()


def test_all_rejected_can_restart(dm):
    with patch("app.download_manager.check_disk_space_for_task", return_value=(False, 5, 2)):
        dm.start_all()
    assert not dm.queue_busy
    assert all(t.status == t.Status.ERROR for t in dm.tasks)
    dm.start_or_retry_task(dm.tasks[0])
    assert dm.active_downloads == 1


def test_error_followed_by_finished_and_auto_start(dm):
    a, b, c = dm.tasks
    dm.settings.setValue("auto_start_downloads", True)
    window = SimpleNamespace(download_manager=dm, settings=dm.settings)
    dm.start_all()
    first = dm._workers[a]
    first.signals.error.emit("Read timed out")
    MainWindow._on_task_status_changed(window, a, a.status)
    first.signals.finished.emit()
    assert dm.is_retry_pending(a) and dm._retry_timers[a].interval() == 5000
    assert list(dm._workers) == [b] and dm.active_downloads == 1
    dm._retry_timers[a].timeout.emit()
    assert list(dm._workers) == [b]
    finish(dm, b)
    assert list(dm._workers) == [a]
    first.signals.finished.emit()
    assert list(dm._workers) == [a]
    dm._workers[a].signals.error.emit("Read timed out")
    assert dm._retry_timers[a].interval() == 15000
    assert list(dm._workers) == [c]
    finish(dm, c)
    assert dm.queue_busy
    dm._retry_timers[a].timeout.emit()
    last = dm._workers[a]
    last.signals.error.emit("Read timed out")
    last.signals.finished.emit()
    assert a.status == a.Status.ERROR and not dm.queue_busy


def test_stop_cancels_pending_retry(dm):
    a, b, c = dm.tasks
    dm.start_all()
    dm._workers[a].signals.error.emit("Read timed out")
    dm.stop_all()
    b.set_status(b.Status.STOPPED)
    dm._workers[b].signals.finished.emit()
    dm._execute_scheduled_retry(a)
    assert not dm.queue_busy
    assert all(t.status == t.Status.STOPPED for t in (a, b, c))


def test_success_signal_once_with_parallel_workers(dm):
    dm.settings.setValue("parallel_downloads", 2)
    completed = Mock()
    dm.all_downloads_finished.connect(completed)
    dm.start_all()
    assert dm.active_downloads == 2
    for task in dm.tasks:
        finish(dm, task)
    assert not dm.queue_busy
    completed.assert_called_once()


@pytest.mark.parametrize("status", [s for s in DownloadTask.Status if s != DownloadTask.Status.COMPLETED])
def test_cleanup_protects_incomplete_tasks(dm, tmp_path, status):
    dm.tasks = [new_task(0)]
    dm.tasks[0].set_status(status)
    part = tmp_path / "unrelated-name.mp4.part"
    part.write_bytes(b"partial")
    tab = SimpleNamespace(parent_window=SimpleNamespace(download_manager=dm),
                          settings=dm.settings, translator=dm.translator)
    with patch("app.settings_tab.QMessageBox") as msg:
        SettingsTab.on_cleanup_temp_clicked(tab)
        msg.warning.assert_called_once()
        msg.question.assert_not_called()
    assert part.read_bytes() == b"partial"


def test_cleanup_requires_confirmation_and_rechecks_queue(dm, tmp_path):
    dm.tasks.clear()
    part = tmp_path / "old.part"
    part.touch()
    tab = SimpleNamespace(parent_window=SimpleNamespace(download_manager=dm),
                          settings=dm.settings, translator=dm.translator)
    with patch.object(QMessageBox, "question") as ask, patch.object(QMessageBox, "information"):
        ask.return_value = QMessageBox.StandardButton.No
        SettingsTab.on_cleanup_temp_clicked(tab)
        assert part.exists()
        ask.side_effect = lambda *args: dm.tasks.append(new_task(1)) or QMessageBox.StandardButton.Yes
        SettingsTab.on_cleanup_temp_clicked(tab)
        assert part.exists()
        dm.tasks.clear()
        ask.side_effect = None
        ask.return_value = QMessageBox.StandardButton.Yes
        SettingsTab.on_cleanup_temp_clicked(tab)
        assert not part.exists()


def test_live_backup_flush_merge_and_restart(dm, tmp_path):
    path = str(tmp_path / "export.zip")
    dm.tasks[0].set_status(DownloadTask.Status.STOPPED)
    dm.tasks[1].set_status(DownloadTask.Status.COMPLETED)
    tab = SimpleNamespace(parent_window=SimpleNamespace(download_manager=dm),
                          settings=dm.settings, translator=dm.translator)
    with patch("app.path_manager.get_data_dir", return_value=str(tmp_path)), \
         patch("app.settings_tab.QFileDialog.getSaveFileName", return_value=(path, "")), \
         patch.object(QMessageBox, "information"):
        SettingsTab.on_export_backup_clicked(tab)
    with zipfile.ZipFile(path) as archive:
        assert len(json.loads(archive.read("queue.json"))) == 2
    dm.tasks = [new_task(3), new_task(2)]
    assert import_app_backup(dm.settings, tmp_path, path, dm)[0]
    assert [t.title for t in dm.tasks] == ["Video 3", "Video 2", "Video 0"]
    dm.tasks.clear()
    assert dm.restore_queue() == 3
    assert dm.tasks[-1].status == DownloadTask.Status.STOPPED
    dm.thread_pool.start.assert_not_called()


def test_legacy_and_invalid_queue_backups(dm, tmp_path):
    path = tmp_path / "legacy.zip"
    assert export_app_backup(dm.settings, tmp_path, path)[0]
    assert dm.save_queue()
    original = (tmp_path / "queue.json").read_bytes()
    assert import_app_backup(dm.settings, tmp_path, path, dm)[0]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("queue.json", '[{"url": 5}]')
        archive.writestr("settings_backup.json", '{"parallel_downloads": 4}')
    assert not import_app_backup(dm.settings, tmp_path, path, dm)[0]
    assert dm.settings.value("parallel_downloads") == 1
    assert (tmp_path / "queue.json").read_bytes() == original


@pytest.mark.parametrize("lang, expected", [("en", "Balanced quality"), ("uk", "Збалансована якість"),
                                             ("ru", "Сбалансированное качество")])
def test_compression_dialog_language(qt, tmp_path, lang, expected):
    translator = Translator()
    translator.set_language(lang)
    dialog = VideoCompressDialog(str(tmp_path / "clip.mp4"), "", translator)
    assert dialog.combo_preset.itemText(2).startswith(expected)
    assert dialog.btn_compress.text() == translator.translate("compress_video")
    dialog.close()


def test_removing_last_retry_releases_queue(dm):
    dm.tasks = dm.tasks[:1]
    task = dm.tasks[0]
    dm.start_all()
    dm._workers[task].signals.error.emit("Read timed out")
    dm.remove_task(task)
    dm._execute_scheduled_retry(task)
    assert not dm.queue_busy and not dm.tasks
    assert dm.thread_pool.start.call_count == 1


def test_cancelled_worker_does_not_trigger_completion_action(dm):
    dm.tasks = dm.tasks[:1]
    task = dm.tasks[0]
    completed = Mock()
    dm.all_downloads_finished.connect(completed)
    dm.start_all()
    worker = dm._workers[task]
    task.request_stop()
    worker.signals.error.emit("Cancelled")
    worker.signals.finished.emit()
    assert task.status == task.Status.STOPPED
    assert not dm.queue_busy
    completed.assert_not_called()


def test_import_blocked_during_retry(dm):
    dm.tasks = dm.tasks[:1]
    dm.start_all()
    dm._workers[dm.tasks[0]].signals.error.emit("Read timed out")
    tab = SimpleNamespace(parent_window=SimpleNamespace(download_manager=dm),
                          settings=dm.settings, translator=dm.translator)
    with patch("app.settings_tab.QFileDialog.getOpenFileName", return_value=("example.zip", "")), \
         patch("app.settings_tab.import_app_backup") as restore, patch.object(QMessageBox, "warning") as warn:
        SettingsTab.on_import_backup_clicked(tab)
        restore.assert_not_called()
        warn.assert_called_once()


@pytest.mark.parametrize("retries, error", [(0, "Read timed out"), (5, "HTTP Error 404")])
def test_non_retryable_failure_immediately_fills_slot(dm, retries, error):
    dm.settings.setValue("auto_retry_count", retries)
    a, b, _ = dm.tasks
    dm.start_all()
    worker = dm._workers[a]
    worker.signals.error.emit(error)
    worker.signals.finished.emit()
    assert a.status == a.Status.ERROR and not dm.is_retry_pending(a)
    assert list(dm._workers) == [b]


def test_retry_delay_cap_and_cancel_during_wait(dm):
    dm.settings.setValue("auto_retry_count", 5)
    dm.tasks = dm.tasks[:1]
    task = dm.tasks[0]
    completed = Mock()
    dm.all_downloads_finished.connect(completed)
    dm.start_all()
    for attempt, seconds in enumerate([5, 15, 45, 60, 60], 1):
        worker = dm._workers[task]
        worker.signals.error.emit("Read timed out")
        worker.signals.finished.emit()
        assert dm._retry_timers[task].interval() == seconds * 1000
        if attempt == 5:
            task.request_stop()
        dm._retry_timers[task].timeout.emit()
    assert task.status == task.Status.STOPPED and not dm.queue_busy
    completed.assert_not_called()
