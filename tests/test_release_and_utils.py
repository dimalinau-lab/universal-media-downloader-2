import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QStackedWidget, QWidget

from app.playlist_dialog import PlaylistDialog, parse_range_spec
from app.stream_helper import StreamResolverHelper
from app.threads import is_youtube_mix_url, strip_youtube_playlist_params
from app.translation import Translator
from app.update_checker import extract_asset_sha256, verify_file_sha256


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


class TestUpdateIntegrity(unittest.TestCase):
    def test_extract_sha256_from_github_digest_and_sums(self):
        digest_hex = "a" * 64
        asset = {"name": "Universal_Media_Downloader_v3.4.1_Setup.exe", "digest": f"sha256:{digest_hex.upper()}"}
        self.assertEqual(extract_asset_sha256(asset), digest_hex)

        sums_hex = "b" * 64
        sums_text = f"{sums_hex}  Universal_Media_Downloader_v3.4.1_Setup.exe\n"
        asset_no_digest = {"name": "Universal_Media_Downloader_v3.4.1_Setup.exe"}
        self.assertEqual(extract_asset_sha256(asset_no_digest, sums_text), sums_hex)

    def test_verify_file_sha256_pass_and_mismatch_cleanup(self):
        payload = b"umd-release-payload-test"
        expected = hashlib.sha256(payload).hexdigest()

        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(payload)
            path = tf.name

        try:
            ok, actual = verify_file_sha256(path, expected)
            self.assertTrue(ok)
            self.assertEqual(actual, expected)
            self.assertTrue(os.path.exists(path))

            bad_expected = "0" * 64
            ok_bad, msg = verify_file_sha256(path, bad_expected)
            self.assertFalse(ok_bad)
            self.assertIn("SHA-256", msg)
            self.assertFalse(os.path.exists(path))
        finally:
            if os.path.exists(path):
                os.remove(path)


class TestYouTubeMixHelpers(unittest.TestCase):
    def test_detects_mix_but_not_regular_playlist(self):
        mix_url = "https://www.youtube.com/watch?v=zczjerfFrSI&list=RDMM&start_radio=1"
        self.assertTrue(is_youtube_mix_url(mix_url))
        self.assertEqual(
            strip_youtube_playlist_params(mix_url),
            "https://www.youtube.com/watch?v=zczjerfFrSI",
        )

        mix_with_t = "https://www.youtube.com/watch?v=abc123&list=RDabc123&index=2&t=45"
        self.assertTrue(is_youtube_mix_url(mix_with_t))
        self.assertEqual(
            strip_youtube_playlist_params(mix_with_t),
            "https://www.youtube.com/watch?v=abc123&t=45",
        )

        regular_pl = "https://www.youtube.com/watch?v=abc123&list=PL1234567890"
        self.assertFalse(is_youtube_mix_url(regular_pl))

        pure_pl = "https://www.youtube.com/playlist?list=RDCLAK5uy_test"
        self.assertTrue(is_youtube_mix_url(pure_pl))
        self.assertEqual(strip_youtube_playlist_params(pure_pl), pure_pl)


class TestPlaylistDialogAndRange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_parse_range_spec(self):
        self.assertEqual(parse_range_spec("1-3, 5; 8-6"), {1, 2, 3, 5, 6, 7, 8})
        self.assertEqual(parse_range_spec(""), set())
        with self.assertRaises(ValueError):
            parse_range_spec("1-abc")

    def test_dialog_uses_translation_and_theme_styles(self):
        settings = QSettings("TestOrg", "TestPlaylistDialog")
        settings.setValue("theme", "light")
        translator = Translator()
        translator.set_language("en")

        parent_stub = SimpleNamespace(settings=settings, translator=translator)
        entries = [
            {"title": "Track 1", "id": "id1"},
            {"title": "Track 2", "id": "id2"},
        ]

        dlg = PlaylistDialog(entries, parent=None, translator=translator)
        # Verify EN translation applied (not hardcoded Russian)
        self.assertIn("Selected: 2 of 2", dlg.count_label.text())

        # Verify light vs dark stylesheet helper
        dlg.parent = lambda: parent_stub
        self.assertFalse(dlg._is_dark_theme())
        settings.setValue("theme", "dark")
        self.assertTrue(dlg._is_dark_theme())


class TestStreamResolverHelper(unittest.TestCase):
    def test_clean_replace_quality_and_referer(self):
        raw = "https://cloud2.solodcdn.com/video/1080.mp4:hls:manifest.m3u8;"
        cleaned = StreamResolverHelper.clean_stream_url(raw)
        self.assertEqual(cleaned, "https://cloud2.solodcdn.com/video/1080.mp4")

        self.assertEqual(
            StreamResolverHelper.replace_quality(raw, "MP3", is_audio=True),
            "https://cloud2.solodcdn.com/video/360.mp4",
        )
        self.assertEqual(
            StreamResolverHelper.replace_quality(raw, "720p", is_audio=False),
            "https://cloud2.solodcdn.com/video/720.mp4",
        )
        self.assertEqual(
            StreamResolverHelper.get_stream_referer(cleaned),
            "https://kodikplayer.com/",
        )


class TestFilesTabSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_first_click_activates_files_tab_widget(self):
        from app.files_tab import FilesTab

        settings = QSettings("TestOrg", "TestFilesTabSwitch")
        translator = Translator()
        stack = QStackedWidget()
        placeholders = [QWidget() for _ in range(3)]
        for p in placeholders:
            stack.addWidget(p)
        stack.setCurrentIndex(0)

        parent_stub = QWidget()
        parent_stub.settings = settings
        parent_stub.translator = translator
        files_page = FilesTab(translator, parent_stub)

        # Порядок как в исправленном _show_files_tab: сначала подменяем placeholder, потом переключаем
        stack.removeWidget(placeholders[2])
        stack.insertWidget(2, files_page)
        stack.setCurrentWidget(files_page)

        self.assertIs(stack.currentWidget(), files_page)
        self.assertEqual(stack.currentIndex(), 2)


class TestPerformanceAndUIPolish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_file_scan_worker_scandir_and_audio_skips_ffmpeg(self):
        from app.files_tab import FileScanWorker, LocalFileItemWidget, FilesTab
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            mp3_path = os.path.join(tmpdir, "song.mp3")
            mp4_path = os.path.join(tmpdir, "clip.mp4")
            hidden_dir = os.path.join(tmpdir, ".hidden")
            os.makedirs(hidden_dir, exist_ok=True)
            hidden_mp4 = os.path.join(hidden_dir, "ignored.mp4")

            with open(mp3_path, "wb") as f:
                f.write(b"12345")
            with open(mp4_path, "wb") as f:
                f.write(b"1234567890")
            with open(hidden_mp4, "wb") as f:
                f.write(b"123")

            results = []
            worker = FileScanWorker(tmpdir, (".mp4", ".mp3"), generation=7)
            worker.signals.finished.connect(lambda gen, items: results.append((gen, items)))
            worker.run()

            self.assertEqual(len(results), 1)
            gen, items = results[0]
            self.assertEqual(gen, 7)
            paths_sizes = {fp: sz for fp, _, sz in items}
            self.assertEqual(paths_sizes[mp3_path], 5)
            self.assertEqual(paths_sizes[mp4_path], 10)
            self.assertNotIn(hidden_mp4, paths_sizes)

            settings = QSettings("TestOrg", "TestPerfAudio")
            translator = Translator()
            parent_stub = QWidget()
            parent_stub.settings = settings
            parent_stub.translator = translator
            parent_stub.ffmpeg_path = "ffmpeg"
            tab = FilesTab(translator, parent_stub)

            with patch("app.files_tab.LocalThumbWorker") as mock_thumb:
                audio_w = LocalFileItemWidget(mp3_path, tab, size_bytes=5)
                mock_thumb.assert_not_called()
                self.assertEqual(audio_w.thumbnail_label.text(), "♫")

    def test_sniffer_domain_cache_skips_fast_on_second_call(self):
        from app import universal_sniffer as us
        from unittest.mock import patch

        us.clear_domain_sniffer_cache()
        fake_edge = {
            "url": "https://cdn.example.com/master.m3u8",
            "title": "Ep1",
            "headers": {},
            "cookies": {},
            "is_hls": True,
            "is_dash": False,
            "method": "headless_edge_media_resp",
        }
        with patch.object(us.FastMetaSniffer, "sniff", return_value=None) as m_fast, \
             patch.object(us.HeadlessEdgeSniffer, "sniff", return_value=fake_edge) as m_edge:
            res1 = us.sniff_media_stream("https://demo.site.org/ep1")
            self.assertIsNotNone(res1)
            self.assertEqual(m_fast.call_count, 1)
            self.assertEqual(m_edge.call_count, 1)
            self.assertEqual(us.get_domain_sniffer_hint("https://demo.site.org/ep2"), "edge")

            res2 = us.sniff_media_stream("https://demo.site.org/ep2")
            self.assertIsNotNone(res2)
            # Second call on same domain skips FastMetaSniffer
            self.assertEqual(m_fast.call_count, 1)
            self.assertEqual(m_edge.call_count, 2)
        us.clear_domain_sniffer_cache()

    def test_drag_overlay_and_countdown_i18n(self):
        from app.main_window import DragOverlayWidget, CountdownShutdownDialog

        translator = Translator()
        translator.set_language("en")
        overlay = DragOverlayWidget(translator=translator, is_dark=False)
        self.assertEqual(overlay.lbl_title.text(), "Drop links or .txt files here")
        self.assertIn("245, 248, 255", overlay.styleSheet())

        dlg = CountdownShutdownDialog("shutdown", translator)
        dlg.timer.stop()
        self.assertEqual(dlg.windowTitle(), "Auto Shutdown")
        self.assertIn("PC will shut down in 30 sec.", dlg.lbl_msg.text())


class TestNewFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_files_tab_filter_and_sort(self):
        from app.files_tab import filter_and_sort_file_entries

        entries = [
            (r"C:\dl\zeta.mp4", 100.0, 500),
            (r"C:\dl\alpha.mp3", 300.0, 200),
            (r"C:\dl\beta.mkv", 200.0, 900),
        ]
        # All sorted newest
        self.assertEqual(
            [os.path.basename(x[0]) for x in filter_and_sort_file_entries(entries)],
            ["alpha.mp3", "beta.mkv", "zeta.mp4"],
        )
        # Video only sorted largest
        self.assertEqual(
            [os.path.basename(x[0]) for x in filter_and_sort_file_entries(entries, media_type="video", sort_mode="size_desc")],
            ["beta.mkv", "zeta.mp4"],
        )
        # Audio + query
        self.assertEqual(
            [os.path.basename(x[0]) for x in filter_and_sort_file_entries(entries, query="alp", media_type="audio")],
            ["alpha.mp3"],
        )
        # Name ascending
        self.assertEqual(
            [os.path.basename(x[0]) for x in filter_and_sort_file_entries(entries, sort_mode="name_asc")],
            ["alpha.mp3", "beta.mkv", "zeta.mp4"],
        )

    def test_export_and_import_backup_roundtrip(self):
        from app.settings_tab import export_app_backup, import_app_backup

        with tempfile.TemporaryDirectory() as tmp:
            ini1 = os.path.join(tmp, "s1.ini")
            ini2 = os.path.join(tmp, "s2.ini")
            data1 = os.path.join(tmp, "d1")
            data2 = os.path.join(tmp, "d2")
            os.makedirs(data1, exist_ok=True)
            with open(os.path.join(data1, "history.json"), "w", encoding="utf-8") as f:
                f.write('[{"id": 1, "title": "Sample"}]')
            with open(os.path.join(data1, "archive.txt"), "w", encoding="utf-8") as f:
                f.write("youtube abc123\n")

            s1 = QSettings(ini1, QSettings.Format.IniFormat)
            s1.setValue("theme", "light")
            s1.setValue("embed_chapters", True)
            s1.sync()

            zip_path = os.path.join(tmp, "backup.zip")
            ok_exp, _ = export_app_backup(s1, data1, zip_path)
            self.assertTrue(ok_exp)
            self.assertTrue(os.path.exists(zip_path))

            s2 = QSettings(ini2, QSettings.Format.IniFormat)
            ok_imp, count = import_app_backup(s2, data2, zip_path)
            self.assertTrue(ok_imp)
            self.assertGreaterEqual(count, 2)
            self.assertEqual(s2.value("theme"), "light")
            self.assertTrue(os.path.exists(os.path.join(data2, "history.json")))
            self.assertTrue(os.path.exists(os.path.join(data2, "archive.txt")))

    def test_ytdl_logger_detects_archive_skip(self):
        import logging
        from app.threads import _YtdlLogger

        yl = _YtdlLogger(logging.getLogger("test_ytdl"))
        self.assertFalse(yl.skipped_archive)
        yl.debug("[download] abc123 has already been recorded in the archive")
        self.assertTrue(yl.skipped_archive)


class TestUniversalSnifferUpgrades(unittest.TestCase):
    def test_extract_streams_jsonld_escaped_and_protocol_relative(self):
        from app.universal_sniffer import extract_streams_from_html

        html = r"""
        <html><head><title>Sample Movie</title>
        <script type="application/ld+json">
        {"@type": "VideoObject", "contentUrl": "https:\/\/cdn.site.org\/video\/master.m3u8?token=abc", "embedUrl": "//player.site.org/embed/1"}
        </script>
        </head><body>
        <video data-src="//cdn.site.org/fallback.mp4"></video>
        </body></html>
        """
        title, cands, iframes = extract_streams_from_html(html, "https://site.org/watch/1")
        self.assertEqual(title, "Sample Movie")
        urls = [c["url"] for c in cands]
        self.assertIn("https://cdn.site.org/video/master.m3u8?token=abc", urls)
        self.assertIn("https://cdn.site.org/fallback.mp4", urls)
        self.assertIn("https://player.site.org/embed/1", iframes)
        # HLS master ranks above mp4
        self.assertEqual(cands[0]["url"], "https://cdn.site.org/video/master.m3u8?token=abc")

    def test_parse_hls_master_qualities_and_scoring(self):
        from app.universal_sniffer import (
            parse_hls_master_qualities,
            score_captured_stream,
            estimate_hls_duration,
            build_preserved_headers,
        )

        master = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720
720p/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4500000,RESOLUTION=1920x1080
https://cdn.example.com/1080p/index.m3u8
"""
        variants = parse_hls_master_qualities(master, "https://cdn.example.com/hls/master.m3u8")
        self.assertEqual(list(variants.keys()), ["1080p", "720p"])
        self.assertEqual(variants["720p"], "https://cdn.example.com/hls/720p/index.m3u8")
        self.assertEqual(variants["1080p"], "https://cdn.example.com/1080p/index.m3u8")

        short_preview = "#EXTM3U\n#EXTINF:4.0,\nseg1.ts\n#EXTINF:4.0,\nseg2.ts\n#EXT-X-ENDLIST"
        dur = estimate_hls_duration(short_preview)
        self.assertAlmostEqual(dur, 8.0)

        s_preview = {"url": "https://cdn.example.com/preview.m3u8", "is_hls": True, "hls_duration": dur}
        s_main = {"url": "https://cdn.example.com/stream/play?id=1", "is_hls": True, "is_master": True}
        self.assertGreater(score_captured_stream(s_main), score_captured_stream(s_preview))

        hdrs = build_preserved_headers(
            {"referer": "https://player.example.com/", "authorization": "Bearer xyz", "x-custom-ignore": "no", "x-token": "t1"},
            "https://site.example.com/page",
        )
        self.assertEqual(hdrs["Authorization"], "Bearer xyz")
        self.assertEqual(hdrs["x-token"], "t1")
        self.assertNotIn("x-custom-ignore", hdrs)

    def test_drm_detection_failure_classification_and_skip_selenium(self):
        from app import universal_sniffer as us
        from unittest.mock import patch

        mpd_drm = '<MPD><Period><AdaptationSet><ContentProtection schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"/></AdaptationSet></Period></MPD>'
        self.assertEqual(us.detect_drm_in_manifest(mpd_drm), "Widevine/PlayReady")

        hls_fairplay = '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key"\n'
        self.assertEqual(us.detect_drm_in_manifest(hls_fairplay), "FairPlay/Widevine")

        # Standard AES-128 HLS is decrypted natively by yt-dlp/ffmpeg and must not trigger DRM block
        hls_aes = '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://cdn.example.com/key"\n'
        self.assertIsNone(us.detect_drm_in_manifest(hls_aes))

        self.assertEqual(us.classify_sniffer_failure({"drm_detected": "Widevine/PlayReady"})[0], "drm")
        self.assertEqual(us.classify_sniffer_failure({"network_timeout": True})[0], "timeout")
        self.assertEqual(us.classify_sniffer_failure({"challenge_detected": True})[0], "antibot")
        self.assertEqual(us.classify_sniffer_failure({})[0], "not_found")

        us.clear_domain_sniffer_cache()
        diag = {}

        def _timeout_fast(*_a, diagnostics=None, **_kw):
            if diagnostics is not None:
                diagnostics["network_timeout"] = True
            return None

        with patch.object(us.FastMetaSniffer, "sniff", side_effect=_timeout_fast), \
             patch.object(us.HeadlessEdgeSniffer, "sniff", return_value=None), \
             patch.object(us.SeleniumEdgeSniffer, "sniff") as m_sel:
            res = us.sniff_media_stream("https://timeout.example.org/movie", diagnostics=diag)
            self.assertIsNone(res)
            self.assertTrue(diag.get("network_timeout"))
            m_sel.assert_not_called()


if __name__ == "__main__":
    unittest.main()
