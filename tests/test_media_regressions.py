"""Regression cases from the Windows release check, without external network access."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QSettings, QThreadPool
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from app.audio_convert_dialog import AudioConvertDialog, AudioConvertWorker
from app.download_item_widget import DownloadItemWidget
from app.download_task import DownloadTask
from app.files_tab import CutWorker, LocalFileItemWidget
from app.media_output import url_height, video_height
from app.settings_tab import SettingsTab
from app.threads import DownloadWorker, clean_ansi
from app.translation import Translator
from app.ui_components import EmptyStateCard


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("worker_cls, ext", [(CutWorker, ".mp4"), (AudioConvertWorker, ".mp3")])
@pytest.mark.parametrize("case", ["missing", "empty", "partial", "failure", "success"])
def test_only_publish_successful_new_output(tmp_path, worker_cls, ext, case):
    output = tmp_path / ("результат 1" + ext)
    old = b"old" * 2048
    output.write_bytes(old)

    def execute(args, **kwargs):
        staged = Path(args[-1])
        assert staged != output and staged.suffix == ext
        assert output.read_bytes() == old
        if case in ("partial", "success"):
            staged.write_bytes(b"new" * 1024)
        if case == "empty":
            staged.touch()
        return SimpleNamespace(returncode=int(case in ("failure", "partial")), stderr="failed")

    worker = worker_cls(["ffmpeg", "-y", "-i", "in.mp4", str(output)], str(output))
    done, error = Mock(), Mock()
    worker.signals.finished.connect(done)
    worker.signals.error.connect(error)
    with patch("app.media_output.subprocess.run", side_effect=execute):
        worker.run()
    assert list(tmp_path.iterdir()) == [output]
    if case == "success":
        done.assert_called_once_with(str(output))
        error.assert_not_called()
        assert output.read_bytes() == b"new" * 1024
    else:
        error.assert_called_once()
        done.assert_not_called()
        assert output.read_bytes() == old


@pytest.mark.parametrize("url, height", [
    ("http://127.0.0.1:480/manifest.mpd?quality=360p", None),
    ("https://example.org/2026/1234.mp4", None),
    ("https://example.org/movie_540p.mp4", 540),
    ("https://example.org/1080P/playlist.m3u8", 1080),
])
def test_only_explicit_quality_in_path(url, height):
    assert url_height(url) == height
    task = DownloadTask(url)
    task.update_info({"title": "Demo"})
    assert task.quality_badge == (f"{height}p" if height else "")


def test_probe_uses_media_not_thumbnail_and_refreshes_after_replace(tmp_path, qt):
    path = tmp_path / "movie [360p].mp4"
    path.write_bytes(b"video")
    with patch("app.media_output.subprocess.run") as run:
        run.return_value.stdout = b"540\n"
        assert video_height(path, "ffmpeg.exe") == 540
        assert video_height(path, "ffmpeg.exe") == 540
        run.assert_called_once()
        path.write_bytes(b"changed video")
        run.return_value.stdout = b"1080\n"
        assert video_height(path, "ffmpeg.exe") == 1080
    card = Mock()
    card.thumbnail_label = QLabel()
    LocalFileItemWidget.set_video_height(card, 540)
    LocalFileItemWidget.set_thumbnail(card, QImage(160, 90, QImage.Format.Format_RGB32))
    card.set_quality_badge.assert_called_once_with("540p")


@pytest.mark.parametrize("collision", [False, True])
def test_measured_height_corrects_generated_filename_only(tmp_path, collision):
    task = DownloadTask("http://127.0.0.1/clip.mp4")
    task.title = "flower"
    task.quality_badge = "360p"
    worker = DownloadWorker(task, QSettings(str(tmp_path / "cfg.ini"), QSettings.Format.IniFormat),
                            "ffmpeg.exe", Translator())
    source = tmp_path / "flower [360p].mp4"
    source.write_bytes(b"source")
    target = tmp_path / "flower [540p].mp4"
    if collision:
        target.write_bytes(b"existing")
    worker._output_template = str(source.with_suffix(".%(ext)s"))
    worker._range_suffix = ""
    with patch("app.threads.video_height", return_value=540):
        result = worker._apply_video_height(str(source))
    assert task.quality_badge == "540p"
    assert Path(result) == (source if collision else target)
    assert Path(result).read_bytes() == b"source"
    if collision:
        assert target.read_bytes() == b"existing"


@pytest.mark.parametrize("name", ["youtube", "TikTok", "Instagram", "generic"])
def test_ansi_keeps_extractor_names(name):
    assert clean_ansi(f"\x1b[31m[{name}]\x1b[0m\nfailed") == f"[{name}] failed"


@pytest.mark.parametrize("lang", ["ru", "en", "uk"])
def test_history_card_allows_full_wrapped_text(qt, lang):
    tr = Translator()
    tr.set_language(lang)
    card = EmptyStateCard(title=tr.translate("history_empty_title"),
                          subtitle=tr.translate("history_empty_subtitle"),
                          action_text=tr.translate("history_go_downloads"))
    card.setFixedWidth(420)
    card.show()
    qt.processEvents()
    for label in (card.title_label, card.subtitle_label):
        assert label.width() >= 350
        assert label.height() >= label.heightForWidth(label.width())
    card.close()


def test_switch_languages_preserves_options_and_translates_live(qt, tmp_path):
    tr = Translator()
    parent = QWidget()
    parent.settings = QSettings(str(tmp_path / "cfg.ini"), QSettings.Format.IniFormat)
    parent.thread_pool = QThreadPool()
    parent.ffmpeg_path = ""
    parent.on_theme_change = Mock()
    parent.on_language_change = Mock()
    with patch.object(SettingsTab, "detect_available_browsers"):
        tab = SettingsTab(tr, parent)
    tab.codec_combo.setCurrentIndex(1)
    tab.filename_template_combo.setCurrentIndex(2)
    for lang in ("en", "uk", "ru"):
        tr.set_language(lang)
        assert tab.codec_combo.currentData() == "h264"
        assert tab.filename_template_combo.currentData() == "{series}/{season}/{title} [{quality}]"
        assert tab.codec_combo.currentText() == tr.translate("settings_codec_tv")
        assert tab.save_path_btn.text() == tr.translate("settings_change_path")
        assert tab.auto_start_checkbox.getOffText() == tr.translate("off")
        assert tab.btn_clear_archive.text() == tr.translate("clear_archive_btn")
        assert tab.codec_combo.toolTip() == tr.translate("settings_tip_codec")
    parent.close()


@pytest.mark.parametrize("lang, label", [("en", "Size:"), ("uk", "Розмір:"), ("ru", "Размер:")])
def test_conversion_result_language(lang, label):
    tr = Translator()
    tr.set_language(lang)
    dialog = SimpleNamespace(translator=tr, accept=Mock())
    with patch("app.audio_convert_dialog.QMessageBox.information") as info:
        AudioConvertDialog._on_finished(dialog, "clip.mp3")
    assert label in info.call_args.args[2]
    assert "clip.mp3" in info.call_args.args[2]


@pytest.mark.parametrize("height", [540, 936, 1136])
def test_single_direct_file_menu_uses_measured_height(height):
    task = DownloadTask("https://example.org/clip.mp4")
    task.info = {"extractor_key": "DirectStream", "formats": [{"height": 360}]}
    task.measured_height = height
    menu = DownloadItemWidget.get_available_qualities_with_sizes(SimpleNamespace(task=task))
    assert [row["label"] for row in menu if not row["is_audio"]] == [f"{height}p"]


def test_no_invented_direct_stream_resolution():
    task = DownloadTask("http://127.0.0.1/video.mp4")
    task.info = {"extractor_key": "DirectStream", "formats": [{"height": None}]}
    item = SimpleNamespace(task=task, translator=Translator())
    menu = DownloadItemWidget.get_available_qualities_with_sizes(item)
    assert [row["key"] for row in menu] == ["best", "audio_mp3"]


def test_failed_in_place_trim_retains_original_and_neighbors(tmp_path):
    original = tmp_path / "clip.mp4"
    neighbor = tmp_path / "clip_cut.mp4"
    original.write_bytes(b"original")
    neighbor.write_bytes(b"previous")
    task = DownloadTask("https://example.org/clip.mp4")
    worker = DownloadWorker(task, QSettings(str(tmp_path / "cfg.ini"), QSettings.Format.IniFormat),
                            "ffmpeg.exe", Translator())
    with patch("app.media_output.subprocess.run", return_value=SimpleNamespace(returncode=1, stderr="bad")) as run:
        with pytest.raises(RuntimeError, match="bad"):
            worker._trim_media_file(str(original), 1, 3)
    assert run.call_count == 2
    assert original.read_bytes() == b"original"
    assert neighbor.read_bytes() == b"previous"



@pytest.mark.parametrize("template,source,mime,expected", [
    ("film.%(ext)s", "film.WEBM?x=.mp4", None, "film.webm"),
    ("film", "film.mkv", "application/octet-stream", "film.mkv"),
    ("film.mp4", "film.mp4", "video/webm; codecs=vp8", "film.webm"),
    ("film", "video", "video/quicktime", "film.mov"),
    ("film", "film.ts", "video/mp2t", "film.ts"),
    ("film", "film.avi", None, "film.avi"),
    ("film", "film.exe", "application/octet-stream", "film.mp4"),
    ("film.mkv", "video", None, "film.mkv"),
])
def test_direct_container_extension(template, source, mime, expected):
    assert DownloadWorker._direct_output_path(template, "https://example.org/" + source, mime) == expected
