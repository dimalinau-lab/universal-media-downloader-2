"""Exercise the actual Qt export buttons, codecs and output streams, entirely offline."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from PyQt6.QtCore import QThreadPool, QUrl
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from app import files_tab as ft
from app.audio_convert_dialog import AudioConvertDialog
from app.translation import Translator


def binary(name):
    bundled = Path("assets/ffmpeg/bin", name + ".exe")
    if os.name == "nt" and bundled.exists():
        return str(bundled.resolve())
    path = shutil.which(name)
    if not path:
        pytest.skip(f"Requires {name}")
    return path


def probe(path):
    data = subprocess.check_output([
        binary("ffprobe"), "-v", "error", "-show_entries",
        "stream=codec_name:format=duration", "-of", "json", str(path),
    ], timeout=15)
    info = json.loads(data)
    return [s["codec_name"] for s in info["streams"]], float(info["format"]["duration"])


@pytest.fixture(scope="session")
def media_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp("exports") / "Файл 100%.mp4"
    subprocess.run([
        binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", "1.25",
        "-c:v", "libx264", "-c:a", "aac", str(path),
    ], timeout=15, check=True)
    return path


@pytest.fixture
def messages(media_app, monkeypatch):
    notices = []
    for kind in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda *args, k=kind: notices.append((k, args[2])))
    return notices


def finish(dialog, messages):
    assert QThreadPool.globalInstance().waitForDone(20000)
    QTest.qWait(40)
    assert [level for level, _ in messages] == ["information"], messages
    assert dialog.result() == dialog.DialogCode.Accepted


@pytest.mark.parametrize("ext,codec", [
    ("mp3", "mp3"), ("m4a", "aac"), ("flac", "flac"), ("wav", "pcm_s16le"),
    ("ogg", "vorbis"), ("opus", "opus"),
])
def test_normalized_export(clip, messages, ext, codec):
    dialog = AudioConvertDialog(str(clip), binary("ffmpeg"), Translator())
    dialog.combo_format.setCurrentIndex(dialog.combo_format.findData(ext))
    dialog.switch_norm.setChecked(True)
    dialog.slider_vol.setValue(85)
    dialog.btn_convert.click()
    finish(dialog, messages)
    streams, duration = probe(dialog.out_path)
    assert streams == [codec]
    assert duration == pytest.approx(1.25, abs=0.1)


@pytest.mark.parametrize("preset", range(4))
def test_compress_preserves_existing_file(clip, messages, tmp_path, preset):
    src = tmp_path / clip.name
    shutil.copyfile(clip, src)
    prior = tmp_path / f"{clip.stem}_compressed.mp4"
    prior.write_bytes(b"keep")
    dialog = ft.VideoCompressDialog(str(src), binary("ffmpeg"), Translator())
    dialog.combo_preset.setCurrentIndex(preset)
    dialog.switch_norm.setChecked(bool(preset % 2))
    dialog.btn_compress.click()
    finish(dialog, messages)
    assert prior.read_bytes() == b"keep"
    result = tmp_path / f"{clip.stem}_compressed (2).mp4"
    assert result.name in messages[0][1]
    streams, duration = probe(result)
    assert streams == ["h264", "aac"]
    assert duration == pytest.approx(1.25, abs=0.1)


@pytest.mark.parametrize("mode,expected", [
    ("mp3", ["mp3"]), ("m4a", ["aac"]), ("aac", ["aac"]), ("flac", ["flac"]),
    ("wav", ["pcm_s16le"]), ("ogg", ["vorbis"]), ("opus", ["opus"]),
    ("video", ["h264", "aac"]), ("gif", ["gif"]),
])
def test_trim_streams_and_fractional_range(clip, messages, tmp_path, mode, expected):
    src = clip
    audio = mode not in ("video", "gif")
    if audio:
        src = tmp_path / f"Звук.{mode}"
        subprocess.run([binary("ffmpeg"), "-v", "error", "-i", str(clip), "-vn", str(src)],
                       check=True, timeout=15)
    dialog = ft.VideoCutterDialog(str(src), binary("ffmpeg"))
    try:
        assert dialog.btn_gif.isEnabled() == (not audio)
        assert dialog.format_time(160) == "00:00:00.160"
        dialog.start_input.setText("00:00:00.120")
        dialog.end_input.setText("00:00:00,720")
        if mode == "gif":
            dialog.btn_gif.click()
            output = src.with_name(src.stem + "_clip.gif")
        else:
            dialog.btn_cut.click()
            output = src.with_name(src.stem + "_cut" + src.suffix)
        finish(dialog, messages)
        streams, duration = probe(output)
        assert streams == expected
        assert duration == pytest.approx(0.6, abs=0.085)
    finally:
        dialog.media_player.setSource(QUrl())
        dialog.close()


def test_invalid_ranges_and_output_names(clip, messages):
    cutter = ft.VideoCutterDialog(str(clip), binary("ffmpeg"))
    cutter.start_input.setText("00:00:01")
    for value in ("00:00:00", "00:00:01", "00:61:00", "bad"):
        cutter.end_input.setText(value)
        cutter.btn_cut.click()
        cutter.btn_gif.click()
    cutter.close()
    dialog = AudioConvertDialog(str(clip), binary("ffmpeg"), Translator())
    dialog.input_name.setText("../outside")
    dialog.btn_convert.click()
    assert [m[0] for m in messages] == ["warning"] * 9


def test_short_thumbnail_and_end_time(tmp_path, messages, monkeypatch):
    monkeypatch.setattr(ft, "get_data_dir", lambda: str(tmp_path))
    path = tmp_path / "short.mp4"
    subprocess.run([binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x90:rate=25", "-t", "0.16", str(path)], timeout=15, check=True)
    entry = ft.FileEntry(str(path), 0, path.stat().st_size)
    worker = ft.LocalThumbWorker(entry, binary("ffprobe"), binary("ffmpeg"))
    assert not worker.thumbnail().isNull()
    assert worker.metadata()["duration_text"] == "00:00.160"
    dialog = ft.VideoCutterDialog(str(path), binary("ffmpeg"))
    dialog.duration_changed(160)
    assert dialog.end_input.text() == "00:00:00.160"
    dialog.btn_cut.click()
    finish(dialog, messages)
    streams, duration = probe(tmp_path / "short_cut.mp4")
    assert streams == ["h264"]
    assert duration == pytest.approx(0.16, abs=0.02)


def test_no_audio_stream_does_not_replace_neighbor(tmp_path, messages):
    src = tmp_path / "silent.mp4"
    subprocess.run([binary("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x90:rate=25", "-t", "0.4", str(src)], timeout=15, check=True)
    neighbor = src.with_suffix(".mp3")
    neighbor.write_bytes(b"keep")
    dialog = AudioConvertDialog(str(src), binary("ffmpeg"), Translator())
    dialog.btn_convert.click()
    assert QThreadPool.globalInstance().waitForDone(15000)
    QTest.qWait(50)
    assert messages[0][0] == "critical"
    assert dialog.translator.translate("audio_no_stream") in messages[0][1]
    assert neighbor.read_bytes() == b"keep"
    assert dialog.btn_convert.isEnabled()
    assert not list(tmp_path.glob(".umd-*"))


@pytest.mark.parametrize("language", ["ru", "en", "uk"])
def test_probe_report_language_and_cover(clip, media_app, language, monkeypatch):
    from app.media_info_dialog import MediaInfoDialog, InfoBar
    from PyQt6.QtWidgets import QLabel

    tr = Translator()
    tr.set_language(language)
    dialog = MediaInfoDialog(str(clip), binary("ffprobe"), tr)
    assert QThreadPool.globalInstance().waitForDone(15000)
    QTest.qWait(40)
    assert dialog.btn_copy.isEnabled()
    monkeypatch.setattr(InfoBar, "success", lambda **kwargs: None)
    dialog.btn_copy.click()
    report = media_app.clipboard().text()
    for key in ("probe_file", "probe_path", "file_size", "duration", "video_stream", "audio_stream"):
        assert tr.translate(key) + ":" in report
    assert "h264" in report and "aac" in report

    dialog._on_data_ready({
        "format": {"duration": "N/A", "size": None, "bit_rate": "N/A"},
        "streams": [
            {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
            {"codec_type": "audio", "codec_name": "mp3", "bit_rate": "N/A"},
        ],
    })
    dialog.btn_copy.click()
    assert "mjpeg" not in media_app.clipboard().text()
    assert all(label.text() != tr.translate("video_stream")
               for label in dialog.grid_container.findChildren(QLabel))
    dialog.close()
