import json
import logging
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, QThreadPool
from PyQt6.QtWidgets import QApplication


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


class TestThreadsAndTlsFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_settings_snapshot_is_thread_safe_and_typed(self):
        from app.threads import SettingsSnapshot

        with tempfile.TemporaryDirectory() as tmp:
            ini = os.path.join(tmp, "s.ini")
            qs = QSettings(ini, QSettings.Format.IniFormat)
            qs.setValue("use_cookies", True)
            qs.setValue("speed_limit", 1048576)
            qs.setValue("audio_format", "flac")
            qs.sync()

            snap = SettingsSnapshot(qs)
            self.assertTrue(snap.value("use_cookies", False, type=bool))
            self.assertEqual(snap.value("speed_limit", 0, type=int), 1048576)
            self.assertEqual(snap.value("audio_format", "mp3", type=str), "flac")
            self.assertEqual(snap.value("missing_key", "fallback"), "fallback")

    def test_request_with_tls_fallback_uses_verify_true_first(self):
        import requests
        from app.threads import _request_with_tls_fallback

        mock_session = MagicMock()
        ok_resp = MagicMock(status_code=200)
        mock_session.request.return_value = ok_resp

        res = _request_with_tls_fallback(mock_session, "GET", "https://cdn.example.com/v.mp4", timeout=5)
        self.assertIs(res, ok_resp)
        mock_session.request.assert_called_once_with("GET", "https://cdn.example.com/v.mp4", verify=True, timeout=5)

        mock_session.reset_mock()
        mock_session.request.side_effect = [requests.exceptions.SSLError("self-signed"), ok_resp]
        res2 = _request_with_tls_fallback(mock_session, "GET", "https://bad-ssl.example.com/v.mp4", timeout=5)
        self.assertIs(res2, ok_resp)
        self.assertEqual(mock_session.request.call_count, 2)
        self.assertEqual(mock_session.request.call_args_list[0].kwargs["verify"], True)
        self.assertEqual(mock_session.request.call_args_list[1].kwargs["verify"], False)

    def test_direct_stream_initializes_http_adapter_without_name_error(self):
        from app.download_task import DownloadTask
        from app.threads import DownloadWorker
        from app.translation import Translator

        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(os.path.join(tmp, "s.ini"), QSettings.Format.IniFormat)
            settings.setValue("save_path", tmp)
            task = DownloadTask("https://cdn.example.com/720.mp4")
            task.title = "Clip"
            worker = DownloadWorker(task, settings, "ffmpeg", Translator())

            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.headers = {"Content-Length": "2048"}
            fake_resp.iter_content.return_value = [b"x" * 2048]
            fake_resp.raise_for_status.return_value = None

            fake_session = MagicMock()
            fake_session.request.return_value = fake_resp

            with patch("requests.Session", return_value=fake_session):
                worker._download_direct_stream(tmp, os.path.join(tmp, "clip.%(ext)s"), "https://cdn.example.com/")

            self.assertEqual(task.status, DownloadTask.Status.COMPLETED)
            self.assertTrue(os.path.isfile(task.final_filepath))


class TestHistoryManagerAndVirtualization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_history_manager_debounced_save_and_flush(self):
        from app.history_tab import HistoryManager

        with tempfile.TemporaryDirectory() as tmp:
            hm = HistoryManager(tmp)
            hm.add_entry("https://youtube.com/watch?v=1", "Video 1", "YouTube", "completed")
            hm.add_entry("https://youtube.com/watch?v=2", "Video 2", "YouTube", "error")
            self.assertTrue(hm._dirty)
            hm.flush()
            self.assertFalse(hm._dirty)
            with open(os.path.join(tmp, "history.json"), "rb") as f:
                data = json.loads(f.read().decode("utf-8"))
            self.assertEqual(len(data), 2)
            self.assertEqual(data[0]["title"], "Video 2")

    def test_history_tab_virtualizes_and_materializes_on_resize(self):
        from app.history_tab import HistoryTab, HistoryManager, _INITIAL_MATERIALIZE
        from app.translation import Translator

        with tempfile.TemporaryDirectory() as tmp:
            entries = [
                {
                    "id": i + 1,
                    "url": f"https://youtube.com/watch?v={i}",
                    "title": f"Entry {i}",
                    "platform": "YouTube",
                    "status": "completed",
                    "file_path": "",
                    "date": "2026-12-06T12:00:00",
                }
                for i in range(60)
            ]
            with open(os.path.join(tmp, "history.json"), "w", encoding="utf-8") as f:
                json.dump(entries, f)

            hm = HistoryManager(tmp)
            tab = HistoryTab(Translator(), history_manager=hm)
            self.assertEqual(tab.history_list.count(), 60)
            # Initially only up to _INITIAL_MATERIALIZE items have QWidget cards
            self.assertIsNotNone(tab.history_list.itemWidget(tab.history_list.item(0)))
            self.assertIsNone(tab.history_list.itemWidget(tab.history_list.item(50)))

            # Showing and resizing tall viewport triggers _on_history_scroll materialization
            tab.resize(800, 3000)
            tab.show()
            self.app.processEvents()
            self.assertIsNotNone(tab.history_list.itemWidget(tab.history_list.item(_INITIAL_MATERIALIZE + 2)))
            tab.close()


class TestDownloadDedupTelegramUpdaterLogging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_download_manager_dedup_ignores_tracking_params(self):
        from app.download_manager import DownloadManager
        from app.translation import Translator

        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(os.path.join(tmp, "s.ini"), QSettings.Format.IniFormat)
            dm = DownloadManager(settings, "ffmpeg", QThreadPool(), Translator())
            with patch.object(dm, "fetch_video_info"):
                dm.add_urls(["https://www.youtube.com/watch?v=abc123&utm_source=share"])
                dm.add_urls(["https://www.youtube.com/watch?v=abc123&si=xyz999"])
            self.assertEqual(len(dm.tasks), 1)

    def test_telegram_bot_caches_get_me_username_and_closes_wifi_servers(self):
        from app.telegram_bot import TelegramBotManager

        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(os.path.join(tmp, "s.ini"), QSettings.Format.IniFormat)
            mgr = TelegramBotManager(settings)
            fake_srv = MagicMock()
            mgr._wifi_servers.append(fake_srv)
            mgr._bot_username = "umd_test_bot"
            mgr.stop_bot()
            fake_srv.server_close.assert_called_once()
            self.assertEqual(mgr._wifi_servers, [])
            self.assertIsNone(mgr._bot_username)

    def test_onedir_updater_script_preserves_user_dirs(self):
        from app.update_checker import build_onedir_updater_script

        script = build_onedir_updater_script(
            pid=1234,
            source_dir=r"C:\Temp\stage",
            target_dir=r"C:\Program Files\UMD",
            launch_exe=r"C:\Program Files\UMD\Windows3.3.UMD.exe",
            launch_args=["--minimized"],
        )
        self.assertIn("robocopy", script)
        self.assertIn("/XD data logs updates downloads", script)
        self.assertIn("Windows3.3.UMD.exe", script)

    def test_setup_logging_defaults_to_info_and_debug_with_flag(self):
        import main as app_main

        root = logging.getLogger()
        old_handlers = list(root.handlers)
        old_level = root.level
        old_argv = list(sys.argv)
        try:
            root.handlers.clear()
            sys.argv = ["main.py"]
            with patch("main.get_logs_dir", return_value=tempfile.gettempdir()):
                app_main.setup_logging()
            self.assertEqual(root.level, logging.INFO)

            root.handlers.clear()
            sys.argv = ["main.py", "--debug"]
            with patch("main.get_logs_dir", return_value=tempfile.gettempdir()):
                app_main.setup_logging()
            self.assertEqual(root.level, logging.DEBUG)
        finally:
            for h in list(root.handlers):
                try:
                    h.close()
                except Exception:
                    pass
            root.handlers[:] = old_handlers
            root.setLevel(old_level)
            sys.argv = old_argv


if __name__ == "__main__":
    unittest.main()
