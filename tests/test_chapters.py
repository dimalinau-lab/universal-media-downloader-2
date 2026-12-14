"""Chapter markers should not create extra files without explicit opt-in."""
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from app.download_task import DownloadTask
from app.threads import DownloadWorker, yt_dlp
from app.translation import Translator


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


def make_worker(folder, **options):
    task = DownloadTask("https://example.org/watch")
    task.title = "Sample"
    return DownloadWorker(task, {"save_path": str(folder), "embed_thumbnail": False, **options},
                          str(Path("assets/ffmpeg/bin/ffmpeg.exe").resolve()), Translator())


@pytest.mark.parametrize("split,embed,clip", [
    (None, True, False), ("false", True, False), (True, True, False),
    (True, False, False), (False, False, False), (True, True, True),
])
def test_chapter_options(qt, tmp_path, monkeypatch, split, embed, clip):
    options = {"embed_chapters": embed}
    if split is not None:
        options["split_chapters"] = split
    worker = make_worker(tmp_path, **options)
    if clip:
        worker.task.time_range = (0, 1)
    factory = MagicMock()
    monkeypatch.setattr(yt_dlp, "YoutubeDL", factory)
    target = tmp_path / "Sample.mp4"
    target.write_bytes(b"x" * 2048)
    worker._last_downloaded_filename = str(target)
    monkeypatch.setattr(worker, "_apply_video_height", lambda p: p)
    monkeypatch.setattr(worker, "_trim_media_file", lambda p, *_: p)
    factory.return_value.__enter__.return_value.download.return_value = 0
    worker._run_standard_vod(str(tmp_path))
    opts = factory.call_args.args[0]
    processors = {pp["key"]: pp for pp in opts.get("postprocessors", [])}
    expected = split is True and not clip
    assert ("FFmpegSplitChapters" in processors) == expected
    assert (isinstance(opts["outtmpl"], dict) and "chapter" in opts["outtmpl"]) == expected
    assert processors.get("FFmpegMetadata", {}).get("add_chapters", False) is embed


@pytest.mark.parametrize("split", [False, True])
def test_chapter_files_with_ffmpeg(qt, tmp_path, monkeypatch, split):
    worker = make_worker(tmp_path, split_chapters=split, embed_chapters=True)
    ffmpeg = Path(worker.ffmpeg_path)
    probe = ffmpeg.with_name("ffprobe.exe")
    if not ffmpeg.exists() or not probe.exists():
        pytest.skip("Bundled FFmpeg and FFprobe required")
    source = tmp_path / "source.mp4"
    subprocess.run([str(ffmpeg), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x240:rate=10", "-t", "4", "-g", "10",
                    "-c:v", "libx264", str(source)], check=True, timeout=30)

    def local_download(ydl, urls):
        # Exercise the real yt-dlp postprocessors with offline chapter metadata.
        output = tmp_path / "Sample.mp4"
        source.rename(output)
        ydl.post_process(str(output), dict(id="test", title="Sample", duration=4,
                         ext="mp4", filepath=str(output), chapters=[
                             dict(start_time=0, end_time=2, title="First"),
                             dict(start_time=2, end_time=4, title="Second"),
                         ]))
        return 0

    monkeypatch.setattr(yt_dlp.YoutubeDL, "download", local_download)
    worker._run_standard_vod(str(tmp_path))
    output = Path(worker.task.final_filepath)
    assert len(list(tmp_path.rglob("*.mp4"))) == (3 if split else 1)
    info = subprocess.check_output([str(probe), "-v", "error", "-show_chapters",
                                    "-of", "json", str(output)], timeout=15)
    assert [c["tags"]["title"] for c in json.loads(info)["chapters"]] == ["First", "Second"]
