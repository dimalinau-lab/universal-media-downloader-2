import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from app.__version__ import __version__ as APP_VERSION
from app.download_task import DownloadTask
from app.queue_store import (
    check_disk_space_for_task,
    cleanup_temp_download_files,
    is_retryable_download_error,
    load_queue_file,
    save_queue_file,
    serialize_queue_tasks,
)
from app.telegram_bot import TelegramBotManager
from app.update_checker import _safe_extract_zip, update_ytdlp_wheel


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


class TestQueueStoreAndDiskFeatures(unittest.TestCase):
    def setUp(self):
        _ensure_qapp()

    def test_serialize_excludes_completed_and_maps_active_to_pending(self):
        t_downloading = DownloadTask("https://example.com/1")
        t_downloading.title = "Downloading Video"
        t_downloading.set_status(DownloadTask.Status.DOWNLOADING)

        t_processing = DownloadTask("https://example.com/2")
        t_processing.title = "Processing Video"
        t_processing.set_status(DownloadTask.Status.PROCESSING)

        t_fetching = DownloadTask("https://example.com/3")
        t_fetching.set_status(DownloadTask.Status.FETCHING_INFO)

        t_stopped = DownloadTask("https://example.com/4")
        t_stopped.set_status(DownloadTask.Status.STOPPED)

        t_error = DownloadTask("https://example.com/5")
        t_error.error_message = "Timeout"
        t_error.set_status(DownloadTask.Status.ERROR)

        t_completed = DownloadTask("https://example.com/6")
        t_completed.set_completed("video.mp4")

        t_removed = DownloadTask("https://example.com/7")
        t_removed.is_removed = True

        serialized = serialize_queue_tasks([
            t_downloading, t_processing, t_fetching, t_stopped, t_error, t_completed, t_removed
        ])
        urls = [item["url"] for item in serialized]
        self.assertEqual(urls, [
            "https://example.com/1",
            "https://example.com/2",
            "https://example.com/3",
            "https://example.com/4",
            "https://example.com/5",
        ])
        statuses = {item["url"]: item["status"] for item in serialized}
        self.assertEqual(statuses["https://example.com/1"], "pending")
        self.assertEqual(statuses["https://example.com/2"], "pending")
        self.assertEqual(statuses["https://example.com/3"], "pending")
        self.assertEqual(statuses["https://example.com/4"], "stopped")
        self.assertEqual(statuses["https://example.com/5"], "error")

    def test_save_and_load_queue_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            qpath = os.path.join(td, "queue.json")
            task = DownloadTask("https://youtube.com/watch?v=abc123")
            task.title = "Test Clip"
            task.quality_badge = "1080p"
            task.set_time_range(10.0, 25.0, "00:00:10 - 00:00:25")
            task.set_status(DownloadTask.Status.PENDING)

            self.assertTrue(save_queue_file(qpath, [task]))
            self.assertTrue(os.path.exists(qpath))

            loaded = load_queue_file(qpath)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["url"], "https://youtube.com/watch?v=abc123")
            self.assertEqual(loaded[0]["title"], "Test Clip")
            self.assertEqual(loaded[0]["quality_badge"], "1080p")
            self.assertEqual(loaded[0]["time_range"], [10.0, 25.0])

    def test_is_retryable_download_error(self):
        self.assertTrue(is_retryable_download_error("Read timed out"))
        self.assertTrue(is_retryable_download_error("HTTP Error 503: Service Unavailable"))
        self.assertTrue(is_retryable_download_error("Connection reset by peer"))

        self.assertFalse(is_retryable_download_error("Остановлено юзером"))
        self.assertFalse(is_retryable_download_error("DRM Widevine detected"))
        self.assertFalse(is_retryable_download_error("HTTP Error 403: Forbidden"))
        self.assertFalse(is_retryable_download_error("HTTP Error 404: Not Found"))
        self.assertFalse(is_retryable_download_error("Private video. Sign in if you've been granted access"))
        self.assertFalse(is_retryable_download_error("Недостаточно места на диске"))

    def test_check_disk_space_for_task(self):
        with tempfile.TemporaryDirectory() as td:
            fake_usage = SimpleNamespace(total=100 * 1024**3, used=99 * 1024**3, free=500 * 1024 * 1024)
            with patch("app.queue_store.shutil.disk_usage", return_value=fake_usage):
                ok_small, req_small, free_small = check_disk_space_for_task(td, 100 * 1024 * 1024, margin_bytes=100 * 1024 * 1024)
                self.assertTrue(ok_small)
                self.assertEqual(req_small, 200 * 1024 * 1024)
                self.assertEqual(free_small, 500 * 1024 * 1024)

                ok_big, req_big, _ = check_disk_space_for_task(td, 450 * 1024 * 1024, margin_bytes=100 * 1024 * 1024)
                self.assertFalse(ok_big)
                self.assertEqual(req_big, 550 * 1024 * 1024)

    def test_cleanup_temp_download_files(self):
        with tempfile.TemporaryDirectory() as td:
            sub = os.path.join(td, "Series")
            os.makedirs(sub, exist_ok=True)
            keep_mp4 = os.path.join(td, "movie.mp4")
            keep_active = os.path.join(td, "active_task.mp4.part")
            del_part = os.path.join(td, "broken.mp4.part")
            del_ytdl = os.path.join(td, "broken.mp4.ytdl")
            del_frag = os.path.join(sub, "ep1.mp4.part-Frag12")
            del_temp = os.path.join(sub, "ep1.temp.mkv")

            for fp, sz in [
                (keep_mp4, 100),
                (keep_active, 200),
                (del_part, 300),
                (del_ytdl, 50),
                (del_frag, 150),
                (del_temp, 250),
            ]:
                with open(fp, "wb") as f:
                    f.write(b"x" * sz)

            removed, freed = cleanup_temp_download_files(td, active_prefixes={"active_task"})
            self.assertEqual(removed, 4)
            self.assertEqual(freed, 750)
            self.assertTrue(os.path.exists(keep_mp4))
            self.assertTrue(os.path.exists(keep_active))
            self.assertFalse(os.path.exists(del_part))
            self.assertFalse(os.path.exists(del_ytdl))
            self.assertFalse(os.path.exists(del_frag))
            self.assertFalse(os.path.exists(del_temp))


class TestSecurityAndReliabilityFixes(unittest.TestCase):
    def setUp(self):
        _ensure_qapp()

    def test_telegram_admin_vs_whitelist_and_pin_and_session_pruning(self):
        with tempfile.TemporaryDirectory() as td:
            ini = os.path.join(td, "settings.ini")
            settings = QSettings(ini, QSettings.Format.IniFormat)
            settings.setValue("tg_admin_chat_id", "1001")
            settings.setValue("tg_whitelist_users", "2002")
            settings.sync()

            mgr = TelegramBotManager(settings)
            self.assertTrue(mgr.is_admin("1001"))
            self.assertTrue(mgr.is_user_authorized("1001"))

            # Whitelisted user is authorized for downloads, NOT admin for /power or /unbind
            self.assertTrue(mgr.is_user_authorized("2002"))
            self.assertFalse(mgr.is_admin("2002"))

            pin = mgr.generate_new_pin()
            self.assertEqual(len(pin), 6)
            self.assertTrue(pin.isdigit())

            mgr._search_sessions["expired"] = {"url": "https://x", "title": "old", "time": time.time() - 5000}
            mgr._search_sessions["fresh"] = {"url": "https://y", "title": "new", "time": time.time()}
            mgr._prune_sessions(mgr._search_sessions, ttl_seconds=3600, max_items=100)
            self.assertNotIn("expired", mgr._search_sessions)
            self.assertIn("fresh", mgr._search_sessions)

    def test_safe_extract_zip_blocks_zip_slip(self):
        with tempfile.TemporaryDirectory() as td:
            zip_path = os.path.join(td, "evil.zip")
            extract_dir = os.path.join(td, "out")
            os.makedirs(extract_dir, exist_ok=True)
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../evil.txt", "pwn")

            with zipfile.ZipFile(zip_path, "r") as zf:
                with self.assertRaises(ValueError):
                    _safe_extract_zip(zf, extract_dir)
            self.assertFalse(os.path.exists(os.path.join(td, "evil.txt")))

    def test_update_ytdlp_wheel_rejects_bad_sha256_and_cleans_temp(self):
        class _FakeResp:
            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size=65536):
                yield b"fake-wheel-bytes"

        with tempfile.TemporaryDirectory() as td:
            with patch("requests.get", return_value=_FakeResp()):
                ok, msg = update_ytdlp_wheel(
                    "https://example.com/yt_dlp-2026.1.1-py3-none-any.whl",
                    td,
                    expected_sha256="f" * 64,
                )
            self.assertFalse(ok)
            self.assertIn("целостности", msg)

    def test_recent_urls_json_roundtrip_with_pipe(self):
        with tempfile.TemporaryDirectory() as td:
            ini = os.path.join(td, "settings.ini")
            settings = QSettings(ini, QSettings.Format.IniFormat)
            url_with_pipe = "https://example.com/watch?a=1|2&b=3"
            items = [url_with_pipe, "https://example.com/2"]
            settings.setValue("recent_urls", json.dumps(items, ensure_ascii=False))
            settings.sync()

            raw = settings.value("recent_urls", "")
            parsed = json.loads(raw)
            self.assertEqual(parsed, items)


class TestLocalizationAndVersionConsistency(unittest.TestCase):
    def test_translation_parity_and_new_keys(self):
        root = Path(__file__).resolve().parent.parent / "assets"
        locales = {}
        for lang in ("ru", "en", "uk"):
            data = json.loads((root / f"{lang}.json").read_text(encoding="utf-8"))
            locales[lang] = set(data.keys())

        self.assertEqual(locales["ru"], locales["en"])
        self.assertEqual(locales["ru"], locales["uk"])

        required_keys = {
            "more_actions",
            "auto_retry_label",
            "auto_retry_tooltip",
            "auto_retry_status",
            "insufficient_disk_space_error",
            "cleanup_temp_label",
            "cleanup_temp_btn",
            "cleanup_temp_tooltip",
            "cleanup_temp_active_warn",
            "cleanup_temp_done",
            "cleanup_temp_none",
            "queue_restored_info",
        }
        self.assertTrue(required_keys.issubset(locales["ru"]))

    def test_version_consistency_v355(self):
        self.assertEqual(APP_VERSION, "3.5.5")
        iss_text = (Path(__file__).resolve().parent.parent / "installer.iss").read_text(encoding="utf-8")
        self.assertIn('#define MyAppVersion "3.5.5"', iss_text)
        self.assertIn("Universal_Media_Downloader_v3.5.5_Setup", iss_text)
