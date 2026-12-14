import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, QThreadPool
from PyQt6.QtWidgets import QApplication

from app.download_manager import DownloadManager
from app.download_task import DownloadTask
from app.threads import DownloadWorker
from app.translation import Translator


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


def _make_yt_info(heights, duration=120):
    formats = [
        {"format_id": "140", "vcodec": "none", "acodec": "m4a", "abr": 128, "filesize": 1_920_000},
    ]
    for h in heights:
        formats.append({
            "format_id": f"v{h}",
            "height": h,
            "vcodec": "avc1",
            "acodec": "none",
            "filesize": h * 50_000,
        })
    return {
        "title": f"Video {max(heights) if heights else 'empty'}",
        "duration": duration,
        "height": max(heights) if heights else None,
        "formats": formats,
        "extractor_key": "Youtube",
    }


class TestBatchQuality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def setUp(self):
        self.settings = QSettings("TestOrg", "TestBatchQuality")
        self.settings.clear()
        self.translator = Translator()
        self.pool = QThreadPool()
        self.manager = DownloadManager(self.settings, ffmpeg_path="ffmpeg", thread_pool=self.pool, translator=self.translator)

    def _add_task(self, url, status, info=None, quality_badge="2160p", available_streams=None):
        task = DownloadTask(url)
        task.set_status(status)
        if info is not None:
            task.info = info
        if available_streams is not None:
            task.available_streams = available_streams
        task.quality_badge = quality_badge
        task.custom_quality = quality_badge
        self.manager.tasks.append(task)
        return task

    def test_collect_discovers_metadata_resolutions_and_audio(self):
        self._add_task("https://youtube.com/watch?v=1", DownloadTask.Status.PENDING, info=_make_yt_info([2160, 1080, 720, 480]))
        self._add_task("https://youtube.com/watch?v=2", DownloadTask.Status.PENDING, info=_make_yt_info([720, 480, 360]))
        self._add_task("https://youtube.com/watch?v=done", DownloadTask.Status.COMPLETED, info=_make_yt_info([4320]))

        items = self.manager.collect_available_batch_qualities()
        keys = [it["key"] for it in items]

        self.assertEqual(keys[0], "best")
        self.assertIn("2160p", keys)
        self.assertIn("1080p", keys)
        self.assertIn("720p", keys)
        self.assertIn("480p", keys)
        self.assertIn("360p", keys)
        # 4320p belongs only to COMPLETED task, so it must not appear
        self.assertNotIn("4320p", keys)
        self.assertEqual(keys[-2:], ["audio_only", "audio_mp3"])

        opt_1080 = next(it for it in items if it["key"] == "1080p")
        self.assertEqual(opt_1080["supported_count"], 1)
        self.assertEqual(opt_1080["known_meta_count"], 2)

    def test_apply_batch_quality_scope_and_nearest_fallback(self):
        t_pending_4k = self._add_task("https://youtube.com/watch?v=1", DownloadTask.Status.PENDING, info=_make_yt_info([2160, 1080, 720]))
        t_pending_720 = self._add_task("https://youtube.com/watch?v=2", DownloadTask.Status.PENDING, info=_make_yt_info([720, 480, 360]))
        t_stopped = self._add_task("https://youtube.com/watch?v=3", DownloadTask.Status.STOPPED, info=_make_yt_info([1440, 1080, 720]))
        t_error = self._add_task("https://youtube.com/watch?v=4", DownloadTask.Status.ERROR, info=_make_yt_info([480, 360]))
        t_fetching = self._add_task("https://youtube.com/watch?v=5", DownloadTask.Status.FETCHING_INFO, info=None, quality_badge="2160p")

        t_downloading = self._add_task("https://youtube.com/watch?v=6", DownloadTask.Status.DOWNLOADING, info=_make_yt_info([2160, 1080]), quality_badge="2160p")
        t_processing = self._add_task("https://youtube.com/watch?v=7", DownloadTask.Status.PROCESSING, info=_make_yt_info([2160, 1080]), quality_badge="2160p")
        t_completed = self._add_task("https://youtube.com/watch?v=8", DownloadTask.Status.COMPLETED, info=_make_yt_info([2160, 1080]), quality_badge="2160p")

        items = self.manager.collect_available_batch_qualities()
        opt_1080 = next(it for it in items if it["key"] == "1080p")
        updated = self.manager.apply_batch_quality(opt_1080)

        self.assertEqual(updated, 5)
        self.assertEqual(t_pending_4k.quality_badge, "1080p")
        self.assertEqual(t_pending_4k.quality_override, "1080p")
        # Video with max 720p falls back to nearest <= 1080p -> 720p
        self.assertEqual(t_pending_720.quality_badge, "720p")
        self.assertEqual(t_pending_720.quality_override, "720p")
        self.assertEqual(t_stopped.quality_badge, "1080p")
        self.assertEqual(t_error.quality_badge, "480p")
        self.assertEqual(t_fetching.quality_override, "1080p")

        # Active & completed tasks remain untouched
        self.assertEqual(t_downloading.quality_badge, "2160p")
        self.assertEqual(t_processing.quality_badge, "2160p")
        self.assertEqual(t_completed.quality_badge, "2160p")

        # When FETCHING_INFO task later receives metadata with max 720p, update_info clamps it <= 1080p
        t_fetching.update_info(_make_yt_info([720, 480]))
        self.assertEqual(t_fetching.quality_badge, "720p")
        self.assertEqual(t_fetching.quality_override, "720p")

    def test_apply_batch_audio_and_best_and_worker_format(self):
        t1 = self._add_task("https://youtube.com/watch?v=1", DownloadTask.Status.PENDING, info=_make_yt_info([1440, 1080, 720]))
        items = self.manager.collect_available_batch_qualities()

        opt_mp3 = next(it for it in items if it["key"] == "audio_mp3")
        self.manager.apply_batch_quality(opt_mp3)
        self.assertTrue(t1.audio_only)
        self.assertEqual(t1.quality_badge, "MP3")
        self.assertEqual(t1.quality_override, "audio_mp3")

        worker = DownloadWorker(t1, self.settings, "ffmpeg", self.translator)
        fmt, merge_fmt, pps = worker._resolve_format_and_pps()
        self.assertEqual(fmt, "bestaudio/best")
        self.assertIsNone(merge_fmt)
        self.assertEqual(pps[0]["preferredcodec"], "mp3")

        opt_best = next(it for it in items if it["key"] == "best")
        self.manager.apply_batch_quality(opt_best)
        self.assertFalse(t1.audio_only)
        self.assertEqual(t1.quality_badge, "1440p")
        self.assertEqual(t1.quality_override, "best")

        worker2 = DownloadWorker(t1, self.settings, "ffmpeg", self.translator)
        fmt2, merge_fmt2, pps2 = worker2._resolve_format_and_pps()
        self.assertIn("bestvideo", fmt2)
        self.assertEqual(merge_fmt2, "mp4")
        self.assertEqual(pps2, [])

    def test_apply_batch_quality_available_streams(self):
        streams = {
            "1080p Ultra": "https://cdn.example.com/1080u.m3u8",
            "720p": "https://cdn.example.com/720.m3u8",
            "480p": "https://cdn.example.com/480.m3u8",
        }
        t = self._add_task(
            "https://cdn.example.com/1080u.m3u8",
            DownloadTask.Status.PENDING,
            info={"available_streams": streams},
            quality_badge="1080p Ultra",
            available_streams=streams,
        )
        items = self.manager.collect_available_batch_qualities()
        opt_720 = next(it for it in items if it["key"] == "720p")
        self.manager.apply_batch_quality(opt_720)
        self.assertEqual(t.quality_badge, "720p")
        self.assertEqual(t.url, "https://cdn.example.com/720.m3u8")


if __name__ == "__main__":
    unittest.main()
