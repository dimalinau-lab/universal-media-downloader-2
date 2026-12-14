"""Offline release checks for metadata races, episode batches and live capture."""
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from app.download_manager import DownloadManager
from app.download_task import DownloadTask
from app.queue_store import is_retryable_download_error
from app.translation import Translator

Status = DownloadTask.Status
A = "https://example.org/1"
B = "https://example.org/2"


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dm(qt, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.Format.IniFormat)
    settings.setValue("save_path", str(tmp_path))
    settings.setValue("parallel_downloads", 1)
    manager = DownloadManager(settings, "ffmpeg", Mock(), Translator())
    monkeypatch.setattr(manager, "_get_queue_file_path", lambda: str(tmp_path / "queue.json"))
    monkeypatch.setattr(manager, "_query_direct_stream_size", Mock())
    monkeypatch.setattr(manager, "fetch_video_info", Mock())
    monkeypatch.setattr("app.download_manager.check_disk_space_for_task", lambda *_: (True, 1, 2))
    yield manager
    manager._queue_save_timer.stop()
    for task in list(manager._retry_timers):
        manager._cancel_retry_timer(task)


def finish(dm, task):
    assert task.status == Status.DOWNLOADING
    task.set_status(Status.COMPLETED)
    dm._workers[task].signals.finished.emit()


@pytest.mark.parametrize("lampa", [False, True])
def test_batch_waits_for_late_metadata(dm, lampa):
    done = Mock()
    dm.all_downloads_finished.connect(done)
    links = [A, A + "?utm_source=x", B, "", None]
    if lampa:
        dm.settings.setValue("auto_start_downloads", True)
        dm._on_lampa_finished("local", [{"url": u} for u in links])
    else:
        assert dm.add_urls(links) == dm.tasks
        dm.start_all()
    a, b = dm.tasks
    assert dm.queue_busy
    dm.on_info_fetched(a, {"title": "first"})
    finish(dm, a)
    done.assert_not_called()
    dm.on_info_fetched(b, {"title": "second"})
    finish(dm, b)
    done.assert_called_once_with()
    assert not dm.queue_busy


def test_stop_ignores_late_metadata(dm):
    a, b = dm.add_urls([A, B])
    dm.start_all()
    dm.stop_all()
    dm.on_info_fetched(a, {"title": "late"})
    dm.on_info_error(b, "timeout")
    assert a.status == b.status == Status.STOPPED
    assert not dm.queue_busy


@pytest.mark.parametrize("message", [
    "HTTP Error 400", "IP address is blocked", "Empty media response",
    "No video could be found in this tweet", "channel is offline",
    "only available for registered users", "conflicting range",
])
def test_permanent_failure_releases_batch(dm, message, monkeypatch):
    sniffer = Mock()
    monkeypatch.setattr(dm, "_start_universal_sniffer", sniffer)
    task, = dm.add_urls([A])
    dm.start_all()
    dm.on_info_error(task, message)
    sniffer.assert_not_called()
    assert not is_retryable_download_error(message)
    assert is_retryable_download_error("connection timed out")
    assert task.status == Status.ERROR and not dm.queue_busy


def test_season_does_not_depend_on_head(dm):
    dm.settings.setValue("auto_start_downloads", True)
    first = dict(url=A, title="S1E1", episode_name="E1")
    dm._on_kinopub_series_finished([{}, None, first, first, dict(url=B, title="S1E2")])
    a, b = dm.tasks
    assert a.title == "S1E1" and b.status == Status.PENDING
    finish(dm, a)
    finish(dm, b)
    assert not dm.queue_busy


def test_restore_episode_and_refresh_live(dm):
    for _ in range(2):
        dm._add_single_resolved_episode(dict(direct_url=A, ep=dict(name="E1")),
                                        dict(title="Series"), None, None, False)
    live, = dm.add_urls([B])
    dm.on_info_fetched(live, dict(title="Channel", is_live=True, url="https://example.org/live.m3u8"))
    assert dm.save_queue()
    dm.tasks.clear()
    dm.fetch_video_info.reset_mock()
    assert dm.restore_queue() == 2 and dm.restore_queue() == 0
    episode, live = dm.tasks
    assert episode.episode_name == "E1" and episode.series_name == "Series"
    assert live.status == Status.FETCHING_INFO and live.url == B
    dm.fetch_video_info.assert_called_once_with(live)


@pytest.fixture
def worker(dm):
    task = DownloadTask(A)
    task.title = "Sample"
    task.set_status(Status.PENDING)
    dm.tasks.append(task)
    dm.start_all()
    return dm._workers[task]


@pytest.mark.parametrize("url,live,method", [
    (A + ".m3u8?x=1", True, "_record_live"),
    (A + ".m3u8", False, "_run_standard_vod"),
    ("https://clips.twitch.tv/Test", False, "_run_standard_vod"),
    ("https://twitch.tv/videos/123", False, "_run_standard_vod"),
    ("https://twitch.tv/channel", False, "_run_twitch_stream"),
])
def test_routing(worker, url, live, method, monkeypatch):
    worker.task.url = url
    worker.task.info = {"live_status": "is_live" if live else "was_live"}
    for name in ("_record_live", "_run_standard_vod", "_run_twitch_stream"):
        monkeypatch.setattr(worker, name, Mock())
    worker.run()
    getattr(worker, method).assert_called_once()


@pytest.mark.parametrize("mode", ["stop", "empty", "remove", "remove_during_remux", "capture_error", "remux_error"])
def test_live_finalization(dm, worker, tmp_path, mode, monkeypatch):
    process = Mock()
    process.returncode = 1 if mode == "capture_error" else 0
    process.poll.side_effect = [1, 1] if process.returncode else [None, 0]

    def capture(cmd, **kwargs):
        if mode != "empty":
            Path(cmd[-1]).write_bytes(b"capture")
        if not process.returncode:
            worker.task.request_stop(is_removed=mode == "remove")
            dm.stop_all()
        return process

    def remux(cmd, output, *, should_publish):
        if mode == "remove_during_remux":
            dm.remove_task(worker.task)
        if not should_publish():
            return
        if mode == "remux_error":
            raise RuntimeError("remux failed")
        Path(output).write_bytes(b"mp4")

    import subprocess
    commands = Mock(wraps=subprocess, CREATE_NO_WINDOW=0)
    commands.Popen = capture
    monkeypatch.setattr("app.threads.subprocess", commands)
    monkeypatch.setattr("app.threads.run_ffmpeg", remux)
    monkeypatch.setattr(worker, "_monitor_progress_twitch", Mock())
    monkeypatch.setattr(worker, "_apply_video_height", lambda p: p)
    dm.settings.setValue("auto_retry_count", 0)
    worker.task.info = dict(is_live=True, url=A + ".m3u8")
    worker.run()
    if mode != "capture_error":
        process.communicate.assert_called_once_with(input=b"q\n", timeout=5)
    failed = mode.endswith("error")
    assert worker.task.status == (Status.ERROR if failed else Status.COMPLETED if mode == "stop" else Status.STOPPED)
    assert bool(list(tmp_path.glob("*.ts"))) == failed
    assert bool(list(tmp_path.glob("*.mp4"))) == (mode == "stop")
    assert not dm.queue_busy


@pytest.mark.parametrize("mode", ["missing", "archive", "fallback"])
def test_parallel_download_uses_only_own_file(dm, worker, tmp_path, mode, monkeypatch):
    from app.threads import yt_dlp

    neighbour = tmp_path / "Sample 2.mp4"
    neighbour.write_bytes(b"x" * 2048)
    own = tmp_path / "Sample.mp4"
    calls = []

    def factory(opts):
        from unittest.mock import MagicMock
        ydl = MagicMock()
        calls.append(opts["format"])

        def download(urls):
            if mode == "archive":
                opts["logger"].debug("already been recorded in the archive")
            elif mode == "fallback":
                if len(calls) == 1:
                    raise yt_dlp.utils.DownloadError("Requested format is not available")
                own.write_bytes(b"y" * 2048)
                opts["post_hooks"][0](str(own))
            return 0

        ydl.__enter__.return_value.download = download
        return ydl

    monkeypatch.setattr(yt_dlp, "YoutubeDL", factory)
    monkeypatch.setattr(worker, "_apply_video_height", lambda p: p)
    dm.settings.setValue("auto_retry_count", 0)
    worker.run()
    assert neighbour.read_bytes() == b"x" * 2048
    assert worker.task.status == (Status.ERROR if mode == "missing" else Status.COMPLETED)
    if mode == "fallback":
        assert len(calls) == 2 and Path(worker.task.final_filepath) == own
    else:
        assert not worker.task.final_filepath
