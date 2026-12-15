"""Local FFmpeg output handling. Run these operations on a worker thread."""
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QRunnable, pyqtSignal


def run_ffmpeg(cmd, output, *, timeout=None, should_publish=None, keep_existing=False):
    """Publish only this invocation's successful output on the same filesystem."""
    target = Path(output).absolute()
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".umd-") as folder:
        staged = Path(folder) / ("result" + target.suffix)
        result = subprocess.run(
            [*cmd[:-1], str(staged)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or f"FFmpeg ({result.returncode})")
        if not staged.is_file() or not staged.stat().st_size:
            raise RuntimeError("FFmpeg: 0 B")
        if should_publish is None or should_publish():
            if keep_existing:
                # A second export can finish while the same target is being encoded.
                # Publish without replacing a previous result, even in that race.
                candidate = target
                number = 1
                while True:
                    try:
                        if os.name == 'nt':
                            os.rename(staged, candidate)
                        else:
                            os.link(staged, candidate)
                        return str(candidate)
                    except FileExistsError:
                        number += 1
                        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
            os.replace(staged, target)


class MediaSignals(QObject):
    finished = pyqtSignal(str)
    error = pyqtSignal(str)


class MediaWorker(QRunnable):
    def __init__(self, cmd, out_path, *, keep_existing=False):
        super().__init__()
        self.cmd = cmd
        self.keep_existing = keep_existing
        self.out_path = out_path
        self.signals = MediaSignals()

    def run(self):
        try:
            result = run_ffmpeg(self.cmd, self.out_path, keep_existing=self.keep_existing)
        except Exception as exc:
            self.signals.error.emit(str(exc))
        else:
            self.signals.finished.emit(result or str(self.out_path))


def url_height(url):
    """Treat only explicit resolution labels in the path as hints."""
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    match = re.search(r"(?<![a-z0-9])(\d{3,4})p(?![a-z0-9])", path, re.I)
    return int(match[1]) if match else None


def video_height(filepath, ffmpeg_path):
    if not ffmpeg_path:
        return None
    try:
        stat = os.stat(filepath)
        return _probe_height(filepath, ffmpeg_path, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=1024)
def _probe_height(filepath, ffmpeg_path, mtime_ns, size):
    # The file signature invalidates cached heights after a replacement.
    executable = Path(ffmpeg_path)
    probe = executable.with_name("ffprobe" + executable.suffix)
    result = subprocess.run(
        [str(probe), "-v", "error", "-select_streams", "V:0",
         "-show_entries", "stream=height", "-of", "csv=p=0", str(filepath)],
        capture_output=True, timeout=10, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    height = int(result.stdout.strip())
    return height if height > 0 else None
