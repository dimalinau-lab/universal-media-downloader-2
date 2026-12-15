import os
import re
import json
import time
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
import subprocess
import hashlib
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QListWidget, QListWidgetItem, QPushButton, QLabel, QMessageBox,
                             QDialog, QMenu, QFrame, QInputDialog, QScrollArea, QSplitter,
                             QCheckBox, QSizePolicy, QStackedWidget)
from PyQt6.QtCore import Qt, QUrl, QRunnable, pyqtSignal, QObject, QThreadPool, QTimer, QSize, QSettings, QSignalBlocker, QEvent
from PyQt6.QtGui import QDesktopServices, QPixmap, QImage, QShortcut, QKeySequence
from qfluentwidgets import (TransparentToolButton, FluentIcon, Slider,
                            PushButton, PrimaryPushButton, LineEdit, BodyLabel,
                            ComboBox, StrongBodyLabel, CaptionLabel, SwitchButton, SearchLineEdit,
                            Theme, isDarkTheme, SubtitleLabel, setCustomStyleSheet)
from .translation import Translator
from .media_output import MediaWorker
from .ui_components import EmptyStateCard
from .path_manager import get_data_dir, get_downloads_dir

QMediaPlayer = None
QAudioOutput = None
QVideoWidget = None
_FILES_ICON_CACHE: dict[bool, dict[str, object]] = {}


def _suppress_ffmpeg_log_noise():
    try:
        import ctypes
        from PyQt6.QtCore import QLibraryInfo
        qt_bin = QLibraryInfo.path(QLibraryInfo.LibraryPath.BinariesPath)
        for dll in ('avutil-59.dll', 'avutil-58.dll'):
            dll_path = os.path.join(qt_bin, dll)
            if os.path.exists(dll_path):
                ctypes.CDLL(dll_path).av_log_set_level(16)
                break
    except Exception:
        pass


def _ensure_multimedia():
    global QMediaPlayer, QAudioOutput, QVideoWidget
    if QMediaPlayer is None:
        _suppress_ffmpeg_log_noise()
        from PyQt6.QtMultimedia import QMediaPlayer as _MP, QAudioOutput as _AO
        from PyQt6.QtMultimediaWidgets import QVideoWidget as _VW
        QMediaPlayer = _MP
        QAudioOutput = _AO
        QVideoWidget = _VW


def _get_files_icons(is_dark: bool) -> dict[str, object]:
    cached = _FILES_ICON_CACHE.get(is_dark)
    if cached is not None:
        return cached
    theme = Theme.DARK if is_dark else Theme.LIGHT
    icons = {
        'play': FluentIcon.PLAY.icon(theme),
        'cut': FluentIcon.CUT.icon(theme),
        'save': FluentIcon.SAVE.icon(theme),
        'music': FluentIcon.MUSIC.icon(theme),
        'info': FluentIcon.INFO.icon(theme),
        'folder': FluentIcon.FOLDER.icon(theme),
        'delete': FluentIcon.DELETE.icon(theme),
        'list': FluentIcon.MENU.icon(theme),
        'grid': FluentIcon.TILES.icon(theme),
        'checkbox': FluentIcon.CHECKBOX.icon(theme),
        'sync': FluentIcon.SYNC.icon(theme),
        'edit': FluentIcon.EDIT.icon(theme),
        'reset': FluentIcon.RETURN.icon(theme),
    }
    _FILES_ICON_CACHE[is_dark] = icons
    return icons

AUDIO_EXTENSIONS = ('.mp3', '.m4a', '.wav', '.flac', '.aac', '.opus', '.ogg')
VIDEO_EXTENSIONS = ('.mp4', '.mkv', '.avi', '.webm', '.mov')


def filter_and_sort_file_entries(
    entries: list[tuple[str, float, int]],
    query: str = "",
    media_type: str = "all",
    sort_mode: str = "date_desc",
) -> list[tuple[str, float, int]]:
    """Фильтрует и сортирует список записей (filepath, ctime, size_bytes) для вкладки Файлы."""
    q = (query or "").strip().lower()
    filtered = []
    for fp, ctime, size_bytes in entries:
        ext = os.path.splitext(fp)[1].lower()
        if media_type == "video" and ext not in VIDEO_EXTENSIONS:
            continue
        if media_type == "audio" and ext not in AUDIO_EXTENSIONS:
            continue
        if q and q not in os.path.basename(fp).lower():
            continue
        filtered.append((fp, ctime, size_bytes))

    if sort_mode == "size_desc":
        filtered.sort(key=lambda x: x[2], reverse=True)
    elif sort_mode == "name_asc":
        filtered.sort(key=lambda x: os.path.basename(x[0]).lower())
    else:
        filtered.sort(key=lambda x: x[1], reverse=True)
    return filtered


class CutWorker(MediaWorker):
    """Video compression, trimming and GIF export."""


def is_video_file(filepath):
    return filepath.lower().endswith(VIDEO_EXTENSIONS)


def is_audio_file(filepath):
    return filepath.lower().endswith(AUDIO_EXTENSIONS)


def format_file_size(size_bytes, translator=None):
    units = translator.translate("files_units").split() if translator else "B KB MB GB TB PB".split()
    value = size_bytes
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{round(value, 2):g} {unit}"
        value /= 1024


def format_file_date(timestamp, now_ts=None, translator=None):
    date = datetime.fromtimestamp(timestamp)
    now = datetime.now() if now_ts is None else datetime.fromtimestamp(now_ts)
    days = (now.date() - date.date()).days
    if days in (0, 1):
        label = ("Today", "Yesterday")[days]
        if translator:
            label = translator.translate("files_date_" + label.lower())
        return f"{label}, {date:%H:%M}"
    return date.strftime("%d.%m.%Y %H:%M")


@dataclass(slots=True)
class FileEntry:
    filepath: str
    ctime: float
    size_bytes: int
    quality_badge: str = ""
    video_height: int | None = None
    duration_text: str = ""
    codec: str = ""
    bitrate: int = 0

    @property
    def filename(self):
        return os.path.basename(self.filepath)

    @property
    def ext(self):
        return os.path.splitext(self.filename)[1][1:].upper()

    @property
    def media_type(self):
        return "audio" if is_audio_file(self.filepath) else "video"

    def quality(self, translator):
        if self.media_type == "audio":
            return f"{self.bitrate} {translator.translate('files_kbps')}" if self.bitrate else ""
        if self.video_height:
            return f"{self.video_height}p"
        match = re.search(r"(?<!\d)(\d{3,4})p(?![a-z])|(?<!\w)4k\b", self.filename, re.I)
        return (match.group(1) or "2160") + "p" if match else self.quality_badge


@dataclass(slots=True)
class FilesSummary:
    total_count: int
    video_count: int
    audio_count: int
    total_size_bytes: int
    filtered_count: int
    filtered_size_bytes: int


@dataclass
class BatchSelectionState:
    enabled: bool = False
    selected_paths: set[str] = field(default_factory=set)
    selected_size_bytes: int = 0

    @property
    def selected_count(self):
        return len(self.selected_paths)


def compute_files_summary(all_entries, filtered_entries=None):
    visible = all_entries if filtered_entries is None else filtered_entries
    return FilesSummary(
        len(all_entries), sum(is_video_file(p) for p, _, _ in all_entries),
        sum(is_audio_file(p) for p, _, _ in all_entries), sum(e[2] for e in all_entries),
        len(visible), sum(e[2] for e in visible),
    )


def compute_selection_size(all_entries, selected_paths):
    sizes = [size for path, _, size in all_entries if path in selected_paths]
    return len(sizes), sum(sizes)


class ThumbSignals(QObject):
    finished = pyqtSignal(object, dict, QImage)


class MediaProbeWorker(QRunnable):
    """Read a single stream, excluding embedded artwork. Audio never needs FFmpeg."""
    def __init__(self, entry, ffprobe_path):
        super().__init__()
        self.entry = entry
        self.path = entry.filepath
        self.probe = ffprobe_path
        self.signals = ThumbSignals()

    def metadata(self):
        if not self.probe:
            return {}
        audio = is_audio_file(self.path)
        result = subprocess.run(
            [self.probe, "-v", "error", "-select_streams", "a:0" if audio else "V:0",
             "-show_entries", "stream=height,codec_name,bit_rate:format=duration,bit_rate",
             "-of", "json", self.path],
            capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout)
        stream = (data.get("streams") or [{}])[0]
        fmt = data.get("format", {})
        duration = str(fmt.get("duration", ""))
        seconds = int(float(duration)) if re.fullmatch(r"\d+(\.\d+)?", duration) else 0
        duration_text = ""
        if not seconds and re.fullmatch(r"0\.\d+", duration) and float(duration) > 0:
            duration_text = f"00:00.{int(float(duration) * 1000):03d}"
        if seconds:
            minutes, sec = divmod(seconds, 60)
            hours, minutes = divmod(minutes, 60)
            duration_text = (f"{hours}:" if hours else "") + f"{minutes:02}:{sec:02}"
        rate = str(stream.get("bit_rate") or fmt.get("bit_rate"))
        return dict(video_height=stream.get("height"), codec=stream.get("codec_name", "").upper(),
                    duration_text=duration_text, bitrate=round(int(rate) / 1000) if rate.isdigit() else 0)

    def thumbnail(self):
        return QImage()

    def run(self):
        try:
            meta = self.metadata()
        except (OSError, ValueError, subprocess.SubprocessError):
            meta = {}
        try:
            image = self.thumbnail()
        except (OSError, ValueError, subprocess.SubprocessError):
            image = QImage()
        self.signals.finished.emit(self.entry, meta, image)


class LocalThumbWorker(MediaProbeWorker):
    def __init__(self, entry, ffprobe_path, ffmpeg_path):
        super().__init__(entry, ffprobe_path)
        self.ffmpeg = ffmpeg_path

    def thumbnail(self):
        folder = os.path.join(get_data_dir(), 'thumbs_cache')
        signature = f"{self.path}_{os.path.getmtime(self.path)}"
        cache = os.path.join(folder, hashlib.md5(signature.encode()).hexdigest() + ".jpg")
        if os.path.isfile(cache):
            image = QImage(cache)
            if not image.isNull():
                return image.scaled(576, 324, Qt.AspectRatioMode.KeepAspectRatio)
        if not self.ffmpeg:
            return QImage()
        result = subprocess.run(
            [self.ffmpeg, "-v", "error", "-i", self.path, "-frames:v", "1",
             "-vf", "scale=576:324:force_original_aspect_ratio=decrease",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            capture_output=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        image = QImage.fromData(result.stdout)
        if not image.isNull():
            with suppress(OSError):
                os.makedirs(folder, exist_ok=True)
                image.save(cache, "JPG")
        return image


def _label(name, text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    return label


def _button(name, callback):
    button = QPushButton()
    button.setObjectName(name)
    button.setFixedHeight(30)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(callback)
    return button


class ElidedLabel(QLabel):
    def __init__(self, name, lines=1):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lines = lines
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

    def setText(self, text):
        self.full_text = text
        self.setToolTip(text)
        self._fit()

    def resizeEvent(self, event):
        self._fit()
        super().resizeEvent(event)

    def _fit(self):
        text = getattr(self, 'full_text', '')
        fm = self.fontMetrics()
        width = max(1, self.contentsRect().width())
        lines = []
        for _ in range(self.lines - 1):
            if fm.horizontalAdvance(text) <= width:
                break
            line = fm.elidedText(text, Qt.TextElideMode.ElideRight, width).rstrip("…")
            split = line.rfind(" ")
            length = split if split > len(line) // 2 else len(line)
            lines.append(text[:length])
            text = text[length:].lstrip()
        lines.append(fm.elidedText(text, Qt.TextElideMode.ElideRight, width))
        super().setText("\n".join(lines))


class PreviewFrame(QLabel):
    def __init__(self, callback, inspector=False):
        super().__init__()
        self.setObjectName("MediaThumb")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.source = None
        self.duration = _label("FileDuration")
        self.duration.setParent(self)
        self.play = None
        if inspector:
            self.play = _button("PreviewPlay", callback)
            self.play.setParent(self)
            self.play.setFixedSize(38, 38)
            self.play.setIcon(_get_files_icons(True)["play"])

    def display(self, entry, pixmap):
        self.source = pixmap
        self.setText("♫" if entry.media_type == "audio" else "▶")
        self.duration.setText(entry.duration_text)
        self.duration.setVisible(bool(entry.duration_text))
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        if self.source is not None and not self.source.isNull():
            self.setPixmap(self.source.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))
        self.duration.ensurePolished()
        self.duration.adjustSize()
        self.duration.move(self.width() - self.duration.width() - 4, self.height() - self.duration.height() - 3)
        if self.play:
            self.play.move((self.width()-38)//2, (self.height()-38)//2)


class FileMasterRowWidget(QFrame):
    grid = False

    def __init__(self, filepath, parent_tab, size_bytes=None):
        super().__init__(parent_tab.files_list.viewport())
        self.tab = parent_tab
        self.filepath = filepath
        self.entry = parent_tab._meta_cache.get(filepath) or FileEntry(filepath, 0, size_bytes or 0)
        self.setObjectName("FileGridCard" if self.grid else "FileMasterRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip(filepath)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_context_menu)
        self.check = QCheckBox()
        self.check.setObjectName("RowCheck")
        self.check.setAccessibleName(self.entry.filename)
        self.check.toggled.connect(self._toggle)
        self.thumbnail_label = PreviewFrame(None)
        self.thumbnail_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.title_label = ElidedLabel("FileName", 2 if self.grid else 1)
        self.title_label.setText(self.entry.filename)
        self.badge = _label("BadgeAudio" if is_audio_file(filepath) else "BadgeQuality")
        self.date = ElidedLabel("FileMuted")
        self.size_label = _label("FileSize")
        self.btn_open = _button("QuickPlayBtn", self.preview_file)
        self.btn_open.setFixedSize(30, 30)
        self.btn_open.setIcon((_get_files_icons(True) if self.grid else parent_tab.icons)["play"])
        meta = QHBoxLayout()
        meta.setSpacing(5)
        if self.grid:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(9, 7, 9, 6)
            outer.setSpacing(2)
            outer.addWidget(self.thumbnail_label, 0, Qt.AlignmentFlag.AlignHCenter)
            self.check.setParent(self.thumbnail_label)
            self.check.move(6, 5)
            self.check.setObjectName("GridCheck")
            self.badge.setParent(self.thumbnail_label)
            self.badge.setObjectName("GridQuality")
            self.btn_open.setParent(self.thumbnail_label)
            self.fit_grid(parent_tab._grid_size)
            self.btn_open.setObjectName("GridPlay")
            self.title_label.setFixedHeight(36)
            outer.addWidget(self.title_label)
            outer.addLayout(meta)
        else:
            outer = QHBoxLayout(self)
            outer.setContentsMargins(10, 5, 10, 5)
            outer.setSpacing(10)
            outer.addWidget(self.check)
            self.thumbnail_label.setFixedSize(96, 54)
            outer.addWidget(self.thumbnail_label)
            details = QVBoxLayout()
            details.setSpacing(3)
            details.addStretch()
            details.addWidget(self.title_label)
            details.addLayout(meta)
            details.addStretch()
            outer.addLayout(details, 1)
            outer.addWidget(self.btn_open)
            meta.addWidget(self.badge)
        meta.addWidget(_label("BadgeExt", self.entry.ext))
        meta.addWidget(self.size_label)
        meta.addWidget(self.date, 1)
        self.refresh()
        self.sync_state()

    def _toggle(self, checked):
        self.tab.mark(self.filepath, checked)

    def sync_state(self):
        active = self.tab._active_filepath == self.filepath
        selected = self.filepath in self.tab.batch.selected_paths
        self.check.setVisible(self.tab.batch.enabled)
        with QSignalBlocker(self.check):
            self.check.setChecked(selected)
        if self.property("active") != active or self.property("selected") != selected:
            self.setProperty("active", active)
            self.setProperty("selected", selected)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def refresh(self):
        tr = self.tab.translator
        self.btn_open.setToolTip(tr.translate("quick_preview"))
        self.size_label.setText(format_file_size(self.entry.size_bytes, tr))
        date = format_file_date(self.entry.ctime, translator=tr)
        self.date.setText(date.split(",")[0] if self.grid else date)
        self.date.setToolTip(date)
        self.set_quality_badge(self.entry.quality(tr))
        self.thumbnail_label.display(self.entry, self.tab._thumb_cache.get(self.filepath))

    def set_quality_badge(self, text):
        self.badge.setVisible(bool(text))
        self.badge.setText(text)
        if self.grid:
            self.badge.ensurePolished()
            self.badge.adjustSize()
            self.badge.move(4, self.thumbnail_label.height() - 4 - self.badge.height())

    def set_video_height(self, height):
        self.set_quality_badge(f"{height}p")

    def set_thumbnail(self, image):
        pixmap = QPixmap.fromImage(image) if isinstance(image, QImage) else image
        self.thumbnail_label.setPixmap(pixmap.scaled(96, 54, Qt.AspectRatioMode.KeepAspectRatio))

    def preview_file(self):
        self.tab.perform("play", self.filepath)

    def show_context_menu(self, pos):
        self.tab.context_menu(self.filepath, self.mapToGlobal(pos))


class FileGridCardWidget(FileMasterRowWidget):
    grid = True

    def fit_grid(self, size):
        self.thumbnail_label.setFixedSize(size.width() - 20, size.height() - 76)
        self.btn_open.move(self.thumbnail_label.width() - 35, 5)
        self.badge.move(4, self.thumbnail_label.height() - 4 - self.badge.height())


LocalFileItemWidget = FileMasterRowWidget


_PRIMARY_STYLE = """
#FilePrimaryPlay { background: #005fb8; color: white; border-radius: 6px; }
#FilePrimaryPlay:hover { background: #126fc7; }
#FilePrimaryPlay:pressed { background: #004e98; }
"""


class FileInspectorPanel(QFrame):
    actions = {"play": "play", "cut": "cut", "compress": "save", "audio": "music",
               "ffprobe": "info", "folder": "folder", "rename": "edit", "delete": "delete"}

    def __init__(self, tab):
        super().__init__()
        self.tab = tab
        self.filepath = None
        self.setObjectName("FileInspectorCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 11, 11, 10)
        layout.setSpacing(6)
        self.preview = PreviewFrame(partial(tab.perform, "play"), True)
        layout.addWidget(self.preview)
        self.title = ElidedLabel("InspectorName", 3)
        layout.addWidget(self.title)
        self.path = _button("FilePath", partial(tab.perform, "folder"))
        self.path.setFixedHeight(17)
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.path)
        specs = QFrame()
        specs.setObjectName("FileSpecsGrid")
        grid = QGridLayout(specs)
        grid.setContentsMargins(9, 5, 9, 5)
        grid.setVerticalSpacing(1)
        self.labels = {}
        self.values = {}
        for i, key in enumerate(("format", "quality", "size", "added")):
            self.labels[key] = _label("FileMuted")
            self.values[key] = ElidedLabel("FileSize" if key == "quality" else "FileValue")
            grid.addWidget(self.labels[key], i//2*2, i%2)
            grid.addWidget(self.values[key], i//2*2+1, i%2)
            grid.setColumnStretch(i%2, 1)
        layout.addWidget(specs)
        self.btn_play = PrimaryPushButton()
        self.btn_play.setObjectName("FilePrimaryPlay")
        self.btn_play.clicked.connect(partial(tab.perform, "play"))
        setCustomStyleSheet(self.btn_play, _PRIMARY_STYLE, _PRIMARY_STYLE)
        layout.addWidget(self.btn_play)
        tools = QGridLayout()
        tools.setSpacing(5)
        layout.addLayout(tools)
        layout.addStretch()
        bottom = QHBoxLayout()
        bottom.setSpacing(4)
        layout.addLayout(bottom)
        for i, key in enumerate(list(self.actions)[1:]):
            btn = _button("InspectorDangerBtn" if key == "delete" else "FileTool", partial(tab.perform, key))
            setattr(self, "btn_" + key, btn)
            if i < 4:
                tools.addWidget(btn, i//2, i%2)
            else:
                bottom.addWidget(btn)

    def translate(self):
        tr = self.tab.translator.translate
        for key, label in self.labels.items():
            label.setText(tr("files_inspector_" + key).upper())
        for key in self.actions:
            btn = getattr(self, "btn_" + key)
            btn.setText(tr("files_inspector_" + key))
        self.preview.play.setToolTip(tr("quick_preview"))
        self.btn_rename.setToolTip(tr("rename_file_menu"))
        self.btn_ffprobe.setToolTip(tr("mediainfo_tooltip"))
        self.display(self.filepath)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_path()

    def _fit_path(self):
        text = self.path.fontMetrics().elidedText(self.filepath or "", Qt.TextElideMode.ElideMiddle,
                                                 max(1, self.width()-28))
        self.path.setText(text.replace("&", "&&"))

    def display(self, path):
        self.filepath = path
        if not path:
            return
        entry = self.tab._meta_cache[path]
        tr = self.tab.translator
        self.preview.display(entry, self.tab._thumb_cache.get(path))
        self.title.setText(entry.filename)
        self.path.setToolTip(path)
        self._fit_path()
        codec = entry.codec
        self.values["format"].setText(entry.ext + (f" · {codec}" if codec and codec != entry.ext else ""))
        self.values["quality"].setText(entry.quality(tr) or "—")
        self.values["size"].setText(format_file_size(entry.size_bytes, tr))
        self.values["added"].setText(datetime.fromtimestamp(entry.ctime).strftime("%d.%m.%y %H:%M"))
        video = entry.media_type == "video"
        for btn, hint in ((self.btn_compress, "compress_video"), (self.btn_audio, "extract_audio_tooltip")):
            btn.setEnabled(video)
            btn.setToolTip(tr.translate(hint if video else "files_video_only_hint"))


class FilesBatchBar(QFrame):
    def __init__(self, tab):
        super().__init__()
        self.setObjectName("FileBatchBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        self.summary = _label("FileValue")
        layout.addWidget(self.summary, 1)
        self.select_all = _button("FileTool", tab.select_all)
        self.folder = _button("FileTool", tab.show_selected)
        self.delete = _button("InspectorDangerBtn", tab.delete_selected)
        self.clear = _button("FileTool", tab.clear_selection)
        for button in (self.select_all, self.folder, self.delete, self.clear):
            layout.addWidget(button)
        self.hide()


class VideoPreviewDialog(QDialog):
    """
    Встроенный быстрый медиаплеер Fluent UI для мгновенного предпросмотра
    скачанных видео и аудио прямо в приложении.
    """
    def __init__(self, filepath, ffmpeg_path=None, translator=None, parent=None):
        super().__init__(parent)
        _ensure_multimedia()
        self.filepath = filepath
        self.ffmpeg_path = ffmpeg_path
        self.translator = translator or Translator()
        self.is_muted = False
        self.last_volume = 70
        self.initUI()
        self.init_player()

    def initUI(self):
        filename = os.path.basename(self.filepath)
        self.setWindowTitle(self.translator.translate('file_preview_title').format(filename=filename))
        self.setMinimumSize(820, 560)
        self.resize(880, 580)
        self.setStyleSheet("""
            QDialog {
                background-color: #1e1e1e;
                color: #ffffff;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        # 1. Экран видео (обернут в QFrame для исключения артефактов HWND в DirectShow/WMF)
        self.video_frame = QFrame()
        self.video_frame.setStyleSheet("QFrame { background-color: #0c0c0c; border-radius: 8px; }")
        vf_layout = QVBoxLayout(self.video_frame)
        vf_layout.setContentsMargins(0, 0, 0, 0)
        self.video_widget = QVideoWidget()
        self.video_widget.setCursor(Qt.CursorShape.PointingHandCursor)
        vf_layout.addWidget(self.video_widget)
        layout.addWidget(self.video_frame, stretch=1)

        # 2. Ползунок позиции
        self.slider = Slider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self.set_position)
        layout.addWidget(self.slider)

        # 3. Панель управления воспроизведением
        controls_layout = QHBoxLayout()
        controls_layout.setSpacing(10)

        self.btn_play = PrimaryPushButton(FluentIcon.PLAY, self.translator.translate('file_pause'))
        self.btn_play.setFixedHeight(34)
        self.btn_play.clicked.connect(self.toggle_play)
        controls_layout.addWidget(self.btn_play)

        self.btn_rewind = TransparentToolButton(FluentIcon.LEFT_ARROW)
        self.btn_rewind.setToolTip(self.translator.translate('file_rewind'))
        self.btn_rewind.setFixedSize(34, 34)
        self.btn_rewind.clicked.connect(lambda: self.seek_relative(-5000))
        controls_layout.addWidget(self.btn_rewind)

        self.btn_forward = TransparentToolButton(FluentIcon.RIGHT_ARROW)
        self.btn_forward.setToolTip(self.translator.translate('file_forward'))
        self.btn_forward.setFixedSize(34, 34)
        self.btn_forward.clicked.connect(lambda: self.seek_relative(5000))
        controls_layout.addWidget(self.btn_forward)

        self.lbl_time = BodyLabel("00:00:00 / 00:00:00")
        self.lbl_time.setStyleSheet("color: #cccccc; font-family: monospace; font-size: 13px;")
        controls_layout.addWidget(self.lbl_time)

        controls_layout.addStretch()

        # Выбор скорости
        self.speed_combo = ComboBox()
        self.speed_combo.setFixedWidth(85)
        self.speed_combo.addItem("0.5x", userData=0.5)
        self.speed_combo.addItem("0.75x", userData=0.75)
        self.speed_combo.addItem("1.0x", userData=1.0)
        self.speed_combo.addItem("1.25x", userData=1.25)
        self.speed_combo.addItem("1.5x", userData=1.5)
        self.speed_combo.addItem("2.0x", userData=2.0)
        self.speed_combo.setCurrentIndex(2)
        self.speed_combo.currentIndexChanged.connect(self.on_speed_changed)
        controls_layout.addWidget(self.speed_combo)

        # Звук и громкость
        self.btn_mute = TransparentToolButton(FluentIcon.VOLUME)
        self.btn_mute.setFixedSize(34, 34)
        self.btn_mute.clicked.connect(self.toggle_mute)
        controls_layout.addWidget(self.btn_mute)

        self.volume_slider = Slider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.valueChanged.connect(self.set_volume)
        controls_layout.addWidget(self.volume_slider)

        # Полноэкранный режим
        self.btn_fs = TransparentToolButton(FluentIcon.ZOOM)
        self.btn_fs.setToolTip(self.translator.translate('file_fullscreen'))
        self.btn_fs.setFixedSize(34, 34)
        self.btn_fs.clicked.connect(self.toggle_fullscreen)
        controls_layout.addWidget(self.btn_fs)

        layout.addLayout(controls_layout)

        # 4. Панель дополнительных действий
        tools_layout = QHBoxLayout()
        tools_layout.setSpacing(10)

        self.btn_ext_player = PushButton(FluentIcon.SHARE, self.translator.translate('file_external'))
        self.btn_ext_player.clicked.connect(self.open_external)
        tools_layout.addWidget(self.btn_ext_player)

        if self.ffmpeg_path:
            self.btn_cut = PushButton(FluentIcon.CUT, self.translator.translate('audio_cut_title' if is_audio_file(self.filepath) else 'file_cut_short'))
            self.btn_cut.clicked.connect(self.open_cut)
            tools_layout.addWidget(self.btn_cut)

        tools_layout.addStretch()

        self.btn_close = PushButton(self.translator.translate('close'))
        self.btn_close.clicked.connect(self.close)
        tools_layout.addWidget(self.btn_close)

        layout.addLayout(tools_layout)

    def init_player(self):
        self.media_player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.audio_output.setVolume(0.7)

        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)

        self.media_player.positionChanged.connect(self.position_changed)
        self.media_player.durationChanged.connect(self.duration_changed)
        self.media_player.playbackStateChanged.connect(self.playback_state_changed)

        self.media_player.setSource(QUrl.fromLocalFile(self.filepath))
        self.media_player.play()

    def playback_state_changed(self, state):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.btn_play.setText(self.translator.translate('file_pause'))
            self.btn_play.setIcon(FluentIcon.PAUSE)
        else:
            self.btn_play.setText(self.translator.translate('file_play'))
            self.btn_play.setIcon(FluentIcon.PLAY)

    def toggle_play(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def seek_relative(self, delta_ms):
        dur = max(self.media_player.duration(), 0)
        new_pos = max(0, min(dur, self.media_player.position() + delta_ms))
        self.media_player.setPosition(new_pos)

    def position_changed(self, position):
        if not self.slider.isSliderDown():
            self.slider.setValue(position)
        self.update_time_label()

    def duration_changed(self, duration):
        self.slider.setRange(0, duration)
        self.update_time_label()

    def set_position(self, position):
        self.media_player.setPosition(position)

    def on_speed_changed(self):
        rate = float(self.speed_combo.currentData() or 1.0)
        self.media_player.setPlaybackRate(rate)

    def set_volume(self, value):
        self.audio_output.setVolume(value / 100.0)
        if value > 0:
            self.is_muted = False
            self.btn_mute.setIcon(FluentIcon.VOLUME)
        else:
            self.is_muted = True
            self.btn_mute.setIcon(FluentIcon.MUTE)

    def toggle_mute(self):
        if self.is_muted:
            self.volume_slider.setValue(self.last_volume if self.last_volume > 0 else 70)
        else:
            self.last_volume = self.volume_slider.value()
            self.volume_slider.setValue(0)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def update_time_label(self):
        pos = self.format_time(self.media_player.position())
        dur = self.format_time(self.media_player.duration())
        self.lbl_time.setText(f"{pos} / {dur}")

    def format_time(self, ms):
        s = ms // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    def open_external(self):
        self.media_player.pause()
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.filepath))

    def open_cut(self):
        self.media_player.pause()
        if self.ffmpeg_path:
            dialog = VideoCutterDialog(self.filepath, self.ffmpeg_path, self)
            if dialog.exec():
                self.exported = True

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Space:
            self.toggle_play()
        elif key == Qt.Key.Key_Left:
            self.seek_relative(-5000)
        elif key == Qt.Key.Key_Right:
            self.seek_relative(5000)
        elif key == Qt.Key.Key_Up:
            self.volume_slider.setValue(min(100, self.volume_slider.value() + 5))
        elif key == Qt.Key.Key_Down:
            self.volume_slider.setValue(max(0, self.volume_slider.value() - 5))
        elif key == Qt.Key.Key_M:
            self.toggle_mute()
        elif key in (Qt.Key.Key_F, Qt.Key.Key_F11):
            self.toggle_fullscreen()
        elif key == Qt.Key.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.media_player.stop()
        self.media_player.setSource(QUrl())
        super().closeEvent(event)


class VideoCompressDialog(QDialog):
    def __init__(self, filepath, ffmpeg_path, translator=None, parent=None):
        super().__init__(parent)
        self.filepath = filepath
        self.ffmpeg_path = ffmpeg_path
        self.translator = translator or Translator()
        self.setWindowTitle(self.translator.translate('file_compression'))
        self.setMinimumWidth(440)
        self.initUI()

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)

        filename = os.path.basename(self.filepath)
        file_size_mb = os.path.getsize(self.filepath) / (1024 * 1024) if os.path.exists(self.filepath) else 0

        title = StrongBodyLabel(filename)
        title.setWordWrap(True)
        layout.addWidget(title)

        curr_size = CaptionLabel(self.translator.translate('file_size_now').format(file_size_mb=file_size_mb))
        curr_size.setStyleSheet("color: #29b6f6; font-weight: bold;")
        layout.addWidget(curr_size)

        lbl_mode = BodyLabel(self.translator.translate('file_preset'))
        layout.addWidget(lbl_mode)

        self.combo_preset = ComboBox()
        self.combo_preset.addItem(self.translator.translate('file_preset_chat'), userData="telegram_25")
        self.combo_preset.addItem(self.translator.translate('file_preset_medium'), userData="medium_50")
        self.combo_preset.addItem(self.translator.translate('file_preset_balanced'), userData="crf_28")
        self.combo_preset.addItem(self.translator.translate('file_preset_max'), userData="crf_34")
        layout.addWidget(self.combo_preset)

        norm_box = QHBoxLayout()
        lbl_norm = BodyLabel(self.translator.translate('file_normalize'))
        self.switch_norm = SwitchButton()
        self.switch_norm.setOnText(self.translator.translate('on'))
        self.switch_norm.setOffText(self.translator.translate('off'))
        norm_box.addWidget(lbl_norm)
        norm_box.addStretch()
        norm_box.addWidget(self.switch_norm)
        layout.addLayout(norm_box)

        btn_box = QHBoxLayout()
        self.btn_compress = PrimaryPushButton(FluentIcon.SAVE, self.translator.translate('compress_video'))
        self.btn_compress.clicked.connect(self.process_compress)
        self.btn_cancel = PushButton(self.translator.translate('cancel_action'))
        self.btn_cancel.clicked.connect(self.reject)

        btn_box.addStretch()
        btn_box.addWidget(self.btn_cancel)
        btn_box.addWidget(self.btn_compress)
        layout.addLayout(btn_box)

    def process_compress(self):
        preset = self.combo_preset.currentData()
        base, _ = os.path.splitext(self.filepath)
        out_path = f"{base}_compressed.mp4"

        vf = 'scale=trunc(iw/2)*2:trunc(ih/2)*2'
        crf = '28'

        if preset == 'telegram_25':
            vf = 'scale=trunc(min(1280\\,iw)/2)*2:-2'
            crf = '30'
        elif preset == 'medium_50':
            vf = 'scale=trunc(min(1280\\,iw)/2)*2:-2'
            crf = '27'
        elif preset == 'crf_28':
            vf = 'scale=trunc(min(1280\\,iw)/2)*2:-2'
            crf = '28'
        elif preset == 'crf_34':
            vf = 'scale=trunc(min(854\\,iw)/2)*2:-2'
            crf = '34'

        cmd = [
            self.ffmpeg_path, '-y',
            '-fflags', '+genpts+discardcorrupt',
            '-xerror',
            '-i', self.filepath,
            '-vf', vf,
            '-c:v', 'libx264',
            '-preset', 'fast',
            '-crf', crf,
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac',
            '-b:a', '128k',
        ]
        if hasattr(self, 'switch_norm') and self.switch_norm.isChecked():
            cmd.extend(['-af', 'loudnorm=I=-16:TP=-1.5:LRA=11'])
        cmd.extend(['-movflags', '+faststart', out_path])

        self.btn_compress.setText(self.translator.translate('file_compressing'))
        self.btn_compress.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.combo_preset.setEnabled(False)

        worker = CutWorker(cmd, out_path, keep_existing=True)
        worker.signals.finished.connect(self._on_finished)
        worker.signals.error.connect(self._on_error)
        QThreadPool.globalInstance().start(worker)

    def _on_finished(self, out_path):
        new_size_mb = os.path.getsize(out_path) / (1024 * 1024) if os.path.exists(out_path) else 0
        QMessageBox.information(
            self, self.translator.translate('success'),
            self.translator.translate('file_compressed').format(new_size_mb=new_size_mb, filename=os.path.basename(out_path))
        )
        self.accept()

    def _on_error(self, err):
        QMessageBox.critical(self, self.translator.translate('file_compression_error'), self.translator.translate('file_ffmpeg_error').format(err=err))
        self.btn_compress.setText(self.translator.translate('compress_video'))
        self.btn_compress.setEnabled(True)
        self.btn_cancel.setEnabled(True)
        self.combo_preset.setEnabled(True)


class VideoCutterDialog(QDialog):
    def __init__(self, filepath, ffmpeg_path, parent=None):
        super().__init__(parent)
        _ensure_multimedia()
        self.filepath = filepath
        self.audio_only = is_audio_file(filepath)
        self.ffmpeg_path = ffmpeg_path
        self.translator = getattr(parent, "translator", None) or Translator()
        self.initUI()
        self.init_player()

    def initUI(self):
        self.setWindowTitle(self.translator.translate('audio_cut_title' if self.audio_only else 'file_cut_title'))
        self.setMinimumSize(760, 220 if self.audio_only else 500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(15)

        self.video_frame = QFrame()
        self.video_frame.setStyleSheet("QFrame { background-color: black; border-radius: 8px; }")
        vf_layout = QVBoxLayout(self.video_frame)
        vf_layout.setContentsMargins(0, 0, 0, 0)
        self.video_widget = QVideoWidget()
        vf_layout.addWidget(self.video_widget)
        layout.addWidget(self.video_frame, stretch=1)
        self.video_frame.setHidden(self.audio_only)

        self.slider = Slider(Qt.Orientation.Horizontal)
        self.slider.sliderMoved.connect(self.set_position)
        layout.addWidget(self.slider)

        controls_layout = QHBoxLayout()
        self.btn_play = PushButton(FluentIcon.PLAY, self.translator.translate('file_play'))
        self.btn_play.setFixedHeight(32)
        self.btn_play.clicked.connect(self.toggle_play)

        self.btn_restart = TransparentToolButton(FluentIcon.ROTATE)
        self.btn_restart.setFixedSize(32, 32)
        self.btn_restart.setToolTip(self.translator.translate('file_restart'))
        self.btn_restart.clicked.connect(self.rewind_to_start)

        self.lbl_time = BodyLabel("00:00:00 / 00:00:00")

        self.btn_mute = TransparentToolButton(FluentIcon.VOLUME)
        self.btn_mute.setFixedSize(32, 32)
        self.btn_mute.clicked.connect(self.toggle_mute)

        self.volume_slider = Slider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(50)
        self.volume_slider.setFixedWidth(100)
        self.volume_slider.valueChanged.connect(self.set_volume)

        controls_layout.addWidget(self.btn_play)
        controls_layout.addWidget(self.btn_restart)
        controls_layout.addSpacing(10)
        controls_layout.addWidget(self.lbl_time)
        controls_layout.addStretch()
        controls_layout.addWidget(self.btn_mute)
        controls_layout.addWidget(self.volume_slider)
        layout.addLayout(controls_layout)

        times_layout = QHBoxLayout()

        self.btn_set_start = PushButton(FluentIcon.LEFT_ARROW, self.translator.translate('file_from'))
        self.btn_set_start.clicked.connect(self.set_start_time)

        self.start_input = LineEdit()
        self.start_input.setText("00:00:00")
        self.start_input.setFixedWidth(110)
        self.start_input.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_set_end = PushButton(FluentIcon.RIGHT_ARROW, self.translator.translate('file_to'))
        self.btn_set_end.clicked.connect(self.set_end_time)

        self.end_input = LineEdit()
        self.end_input.setText("00:00:00")
        self.end_input.setFixedWidth(110)
        self.end_input.setAlignment(Qt.AlignmentFlag.AlignCenter)

        times_layout.addWidget(self.btn_set_start)
        times_layout.addWidget(self.start_input)
        times_layout.addStretch()
        times_layout.addWidget(self.end_input)
        times_layout.addWidget(self.btn_set_end)
        layout.addLayout(times_layout)

        btn_layout = QHBoxLayout()

        self.btn_gif = PushButton(FluentIcon.PHOTO, self.translator.translate('file_gif'))
        self.btn_gif.setVisible(not self.audio_only)
        self.btn_gif.setEnabled(not self.audio_only)
        self.btn_gif.clicked.connect(self.process_gif)

        self.btn_cut = PrimaryPushButton(FluentIcon.CUT, self.translator.translate('file_trim_save'))
        self.btn_cut.clicked.connect(self.process_cut)

        self.btn_cancel = PushButton(self.translator.translate('cancel_action'))
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_gif)
        btn_layout.addWidget(self.btn_cut)
        btn_layout.addWidget(self.btn_cancel)
        layout.addLayout(btn_layout)

    def init_player(self):
        self._preview_initialized = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self.media_player = QMediaPlayer()
        self.audio_output = QAudioOutput()

        self.audio_output.setVolume(0.5)

        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)

        self.media_player.positionChanged.connect(self.position_changed)
        self.media_player.durationChanged.connect(self.duration_changed)
        self.media_player.playbackStateChanged.connect(self._on_playback_state_changed)

        self.media_player.setSource(QUrl.fromLocalFile(self.filepath))

        self.is_muted = False
        self.last_volume = 50

    def rewind_to_start(self):
        self.media_player.setPosition(0)

    def _on_playback_state_changed(self, state):
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.btn_play.setIcon(FluentIcon.PAUSE)
            self.btn_play.setText(self.translator.translate('file_pause'))
        else:
            self.btn_play.setIcon(FluentIcon.PLAY)
            self.btn_play.setText(self.translator.translate('file_play'))

    def set_volume(self, value):
        volume = value / 100.0
        self.audio_output.setVolume(volume)
        if value > 0:
            self.is_muted = False
            self.btn_mute.setIcon(FluentIcon.VOLUME)
        else:
            self.is_muted = True
            self.btn_mute.setIcon(FluentIcon.MUTE)

    def toggle_mute(self):
        if self.is_muted:
            self.volume_slider.setValue(self.last_volume if self.last_volume > 0 else 50)
        else:
            self.last_volume = self.volume_slider.value()
            self.volume_slider.setValue(0)

    def toggle_play(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            if self.media_player.duration() > 0 and self.media_player.position() >= self.media_player.duration():
                self.media_player.setPosition(0)
            self.media_player.play()

    def position_changed(self, position):
        self.slider.setValue(position)
        self.update_time_label()

    def duration_changed(self, duration):
        self.slider.setRange(0, duration)
        self.update_time_label()
        if self.end_input.text() in ("00:00:00", "") and duration > 0:
            self.end_input.setText(self.format_time(duration))

        # Автоматическое смещение на 1-ю секунду для отображения содержательного кадра
        if not self.audio_only and not self._preview_initialized and duration > 0:
            self._preview_initialized = True
            preview_target = min(1000, duration // 3) if duration >= 1500 else min(300, max(0, duration // 2))
            if preview_target > 0:
                self._preview_timer.timeout.connect(lambda: self._apply_initial_preview(preview_target))
                self._preview_timer.start(150)

    def _apply_initial_preview(self, target_ms):
        if (not self.isVisible() or self.media_player.position()
                or self.media_player.playbackState() != QMediaPlayer.PlaybackState.StoppedState):
            return
        self.media_player.pause()
        self.media_player.setPosition(target_ms)
        # Оставляем поле старта обрезки строго на 00:00:00
        if not self.start_input.text() or self.start_input.text() == "00:00:00":
            self.start_input.setText("00:00:00")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self.toggle_play()
            event.accept()
        elif event.key() == Qt.Key.Key_Left:
            self.media_player.setPosition(max(0, self.media_player.position() - 1000))
            event.accept()
        elif event.key() == Qt.Key.Key_Right:
            self.media_player.setPosition(min(self.media_player.duration(), self.media_player.position() + 1000))
            event.accept()
        else:
            super().keyPressEvent(event)

    def set_position(self, position):
        self.media_player.setPosition(position)

    def update_time_label(self):
        pos = self.format_time(self.media_player.position())
        dur = self.format_time(self.media_player.duration())
        self.lbl_time.setText(f"{pos} / {dur}")

    def format_time(self, ms):
        s = ms // 1000
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        stamp = f"{h:02d}:{m:02d}:{s:02d}"
        return stamp + (f".{ms % 1000:03d}" if ms % 1000 else "")

    def _valid_range(self, start, end):
        def millis(value):
            parts = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)(?:[.,](\d{1,3}))?", value)
            if not parts:
                return None
            h, m, sec, fraction = parts.groups()
            return ((int(h)*60 + int(m))*60 + int(sec))*1000 + int((fraction or "").ljust(3, "0"))

        first, last = millis(start), millis(end)
        duration = self.media_player.duration()
        return first is not None and last is not None and first < last and (not duration or last <= duration)

    def set_start_time(self):
        self.start_input.setText(self.format_time(self.media_player.position()))

    def set_end_time(self):
        self.end_input.setText(self.format_time(self.media_player.position()))

    def process_cut(self):
        self.media_player.pause()
        start_time = self.start_input.text().strip().replace(",", ".")
        end_time = self.end_input.text().strip().replace(",", ".")

        if not self._valid_range(start_time, end_time):
            QMessageBox.warning(self, self.translator.translate('warning'), self.translator.translate('file_trim_range'))
            return

        base, ext = os.path.splitext(self.filepath)
        out_path = f"{base}_cut{ext.lower() if self.audio_only else '.mp4'}"

        cmd = [
            self.ffmpeg_path, '-y',
            '-fflags', '+genpts+discardcorrupt',
            '-xerror',
            '-ss', start_time,
            '-to', end_time,
            '-i', self.filepath,
        ]
        if self.audio_only:
            codec = {".mp3": "libmp3lame", ".m4a": "aac", ".aac": "aac", ".wav": "pcm_s16le",
                     ".flac": "flac", ".ogg": "libvorbis", ".opus": "libopus"}[ext.lower()]
            cmd.extend(["-map", "0:a:0", "-vn", "-c:a", codec])
        else:
            cmd.extend(["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264",
                        "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"])
        cmd.append(out_path)

        self.btn_cut.setText(self.translator.translate('file_trimming'))
        self.btn_cut.setEnabled(False)
        self.btn_gif.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.start_input.setEnabled(False)
        self.end_input.setEnabled(False)

        worker = CutWorker(cmd, out_path, keep_existing=True)
        worker.signals.finished.connect(self._on_cut_finished)
        worker.signals.error.connect(self._on_cut_error)
        QThreadPool.globalInstance().start(worker)

    def _on_cut_finished(self, out_path):
        QMessageBox.information(self, self.translator.translate('success'), self.translator.translate('file_trimmed').format(filename=os.path.basename(out_path)))
        self.media_player.setSource(QUrl())
        self.accept()

    def process_gif(self):
        if self.audio_only:
            return
        self.media_player.pause()
        start_time = self.start_input.text().strip().replace(",", ".")
        end_time = self.end_input.text().strip().replace(",", ".")

        if not self._valid_range(start_time, end_time):
            QMessageBox.warning(self, self.translator.translate('warning'), self.translator.translate('file_gif_range'))
            return

        base, _ = os.path.splitext(self.filepath)
        out_path = f"{base}_clip.gif"

        cmd = [
            self.ffmpeg_path, '-y',
            '-ss', start_time,
            '-to', end_time,
            '-i', self.filepath,
            '-vf', 'fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse',
            out_path
        ]

        self.btn_gif.setText(self.translator.translate('file_creating_gif'))
        self.btn_gif.setEnabled(False)
        self.btn_cut.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.start_input.setEnabled(False)
        self.end_input.setEnabled(False)

        worker = CutWorker(cmd, out_path, keep_existing=True)
        worker.signals.finished.connect(self._on_gif_finished)
        worker.signals.error.connect(self._on_cut_error)
        QThreadPool.globalInstance().start(worker)

    def _on_gif_finished(self, out_path):
        QMessageBox.information(self, self.translator.translate('success'), self.translator.translate('file_gif_saved').format(filename=os.path.basename(out_path)))
        self.media_player.setSource(QUrl())
        self.accept()

    def _on_cut_error(self, err_msg):
        self.btn_cut.setText(self.translator.translate('file_trim_save'))
        self.btn_cut.setEnabled(True)
        self.btn_gif.setText(self.translator.translate('file_gif'))
        self.btn_gif.setEnabled(not self.audio_only)
        self.btn_cancel.setEnabled(True)
        self.start_input.setEnabled(True)
        self.end_input.setEnabled(True)
        QMessageBox.critical(self, self.translator.translate('file_processing_error'), self.translator.translate('file_cut_error').format(err_msg=err_msg))

    def closeEvent(self, event):
        self._preview_timer.stop()
        self.media_player.setSource(QUrl())
        super().closeEvent(event)


class FileScanSignals(QObject):
    scanned = pyqtSignal(int, list, dict)
    finished = pyqtSignal(int, list)


class FileScanWorker(QRunnable):
    """Асинхронное сканирование папки загрузок без блокировки GUI потока."""
    def __init__(self, folder: str, valid_extensions: tuple, generation: int):
        super().__init__()
        self.folder = folder
        self.valid_extensions = valid_extensions
        self.generation = generation
        self.signals = FileScanSignals()

    def run(self):
        files = []
        versions = {}
        if not os.path.isdir(self.folder):
            self.folder = get_downloads_dir()
        if os.path.isdir(self.folder):
            stack = [self.folder]
            while stack:
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            name = entry.name
                            if name.startswith('.'):
                                continue
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(entry.path)
                                elif entry.is_file(follow_symlinks=False) and name.lower().endswith(self.valid_extensions):
                                    st = entry.stat()
                                    versions[entry.path] = st.st_mtime_ns
                                    created = getattr(st, "st_birthtime", 0) or st.st_ctime or st.st_mtime
                                    files.append((entry.path, created, st.st_size))
                            except OSError:
                                pass
                except OSError:
                    pass
            files.sort(key=lambda x: x[1], reverse=True)
        try:
            self.signals.scanned.emit(self.generation, files, versions)
            self.signals.finished.emit(self.generation, files)
        except RuntimeError:
            pass


class FilesTab(QWidget):
    go_downloads_requested = pyqtSignal()

    def __init__(self, translator, parent=None):
        super().__init__(parent)
        self.translator = translator
        self.parent_window = parent
        self.settings = getattr(parent, 'settings', None) or QSettings()
        self._thumb_pool = QThreadPool(self)
        self._thumb_pool.setMaxThreadCount(2)
        self._scan_generation = 0
        self._last_scan_time = 0.0
        self._all_files = []
        self._filtered_entries = []
        self._meta_cache = {}
        self._thumb_cache = {}
        self._versions = {}
        self._requested = set()
        self._inflight = set()
        self._cards = {}
        self._grid_size = QSize(236, 198)
        self._follow_resize = False
        self._rows = {}
        self._active_filepath = None
        self.batch = BatchSelectionState()
        self.media_type = "all"
        self.view_mode = "grid" if self.settings.value("files_tab/view_mode") == "grid" else "list"
        self.icons = _get_files_icons(isDarkTheme())
        self._batch_timer = QTimer(self)
        self._batch_timer.setSingleShot(True)
        self._batch_timer.timeout.connect(self._render_visible)
        self.initUI()

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 10)
        layout.setSpacing(9)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.header_label = SubtitleLabel()
        self.header_label.setObjectName("PageTitle")
        self.stats = _label("StatsPill")
        header.addWidget(self.header_label)
        header.addWidget(self.stats)
        header.addStretch()
        self.btn_select = PushButton()
        self.btn_select.setCheckable(True)
        self.btn_select.toggled.connect(self.set_selection_mode)
        self.btn_refresh = PushButton()
        self.btn_refresh.clicked.connect(lambda: self.load_files(force=True))
        self.btn_open_folder = PushButton()
        self.btn_open_folder.clicked.connect(self.open_folder)
        for btn in (self.btn_select, self.btn_refresh, self.btn_open_folder):
            header.addWidget(btn)

        bar = QFrame()
        bar.setObjectName("FilterBarCard")
        layout.addWidget(bar)
        filters = QHBoxLayout(bar)
        filters.setContentsMargins(9, 6, 9, 6)
        filters.setSpacing(5)
        self.filters = {}
        for kind in ("all", "video", "audio"):
            btn = _button("FileSegment", partial(self._filter_type, kind))
            btn.setCheckable(True)
            self.filters[kind] = btn
            filters.addWidget(btn)
        filters.addStretch()
        self.sort_combo = ComboBox()
        self.sort_combo.setFixedWidth(153)
        self.sort_combo.currentIndexChanged.connect(self._sort_changed)
        filters.addWidget(self.sort_combo)
        self.search_input = SearchLineEdit()
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMaximumWidth(235)
        self.search_input.setMinimumWidth(110)
        self.search_input.textChanged.connect(self._apply_filters)
        filters.addWidget(self.search_input, 1)
        self.views = {}
        for mode in ("list", "grid"):
            btn = _button("FileSegment", partial(self.set_view_mode, mode))
            btn.setFixedWidth(32)
            btn.setCheckable(True)
            self.views[mode] = btn
            filters.addWidget(btn)
        self.batch_bar = FilesBatchBar(self)
        layout.addWidget(self.batch_bar)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.stack, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("FileSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.stack.addWidget(self.splitter)
        self.files_list = QListWidget()
        self.files_list.setObjectName("DownloadsList")
        self.files_list.setProperty("library", True)
        self.files_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files_list.currentRowChanged.connect(self._on_row_changed)
        self.files_list.itemDoubleClicked.connect(lambda item: self.perform("play", item.data(Qt.ItemDataRole.UserRole)))
        self.files_list.verticalScrollBar().valueChanged.connect(self._schedule_render)
        self.files_list.installEventFilter(self)
        self.splitter.addWidget(self.files_list)
        self.inspector = FileInspectorPanel(self)
        scroll = QScrollArea()
        scroll.setObjectName("FileScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_scroll = scroll
        scroll.installEventFilter(self)
        scroll.setWidget(self.inspector)
        scroll.setMinimumWidth(290)
        scroll.setMaximumWidth(360)
        self.splitter.addWidget(scroll)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([620, 316])
        self.empty_page = QWidget()
        empty_layout = QVBoxLayout(self.empty_page)
        self.empty = EmptyStateCard()
        self.empty.layout().setContentsMargins(18, 14, 18, 14)
        self.empty.layout().setSpacing(6)
        self.empty.setMaximumWidth(470)
        empty_layout.addWidget(self.empty, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.empty_page)
        self.files_list.viewport().installEventFilter(self)
        self.escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.escape.activated.connect(lambda: self.btn_select.setChecked(False))
        self.update_translations()
        self.update_theme_icons(isDarkTheme())
        self._apply_filters()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt_header()

    def _adapt_header(self):
        compact = self.width() < 810
        tr = self.translator.translate
        self.btn_refresh.setText(tr("refresh"))
        self.btn_open_folder.setText(tr("files_inspector_folder") if compact else tr("files_folder"))
        self.batch_bar.folder.setText(tr("files_inspector_folder") if compact else tr("show_in_folder"))
        self.batch_bar.folder.setToolTip(tr("show_in_folder"))
        self.batch_bar.delete.setText(tr("files_inspector_delete") if compact else tr("files_batch_delete"))
        self.batch_bar.delete.setToolTip(tr("files_batch_delete"))
        if compact != getattr(self, "_compact", False):
            self._compact = compact
            width = 290 if compact else 316
            self.splitter.setSizes([max(1, self.width() - 40 - width), width])

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            # Use the outer width. A scrollbar changing viewport width must not
            # change the height again and trigger recursive layout.
            if obj is getattr(self, "inspector_scroll", None):
                self.inspector.preview.setFixedHeight(round((event.size().width() - 24) * 9 / 16))
            else:
                if self._active_filepath in self._cards:
                    self._follow_resize = True
                self._schedule_render()
        if event.type() == QEvent.Type.KeyPress and obj is self.files_list:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.btn_select.setChecked(False)
                return True
            if key == Qt.Key.Key_Delete and self.batch.enabled:
                self.delete_selected()
                return True
            action = {Qt.Key.Key_Return: "play", Qt.Key.Key_Enter: "play",
                      Qt.Key.Key_F2: "rename", Qt.Key.Key_Delete: "delete"}.get(key)
            if action:
                self.perform(action)
                return True
        return super().eventFilter(obj, event)

    def invalidate_cache(self):
        self._last_scan_time = 0.0

    def load_files(self, force=False):
        if not force and self._all_files and time.monotonic() - self._last_scan_time < 10:
            return
        self._scan_generation += 1
        folder = self.settings.value('save_path', '') or get_downloads_dir()
        worker = FileScanWorker(folder, VIDEO_EXTENSIONS + AUDIO_EXTENSIONS, self._scan_generation)
        worker.signals.scanned.connect(self._on_scan_finished)
        QThreadPool.globalInstance().start(worker)

    def _on_scan_finished(self, generation, filepaths, versions=None):
        if generation != self._scan_generation:
            return
        self._last_scan_time = time.monotonic()
        versions = versions or {}
        active = self._active_filepath
        self._all_files = []
        for item in filepaths:
            if isinstance(item, str):
                self._all_files.append((item, 0, 0))
            elif len(item) == 2:
                self._all_files.append((item[0], 0, item[1]))
            else:
                self._all_files.append(tuple(item[:3]))
        entries = {}
        tasks = getattr(getattr(self.parent_window, "download_manager", None), "tasks", ())
        hints = {getattr(t, "final_filepath", None): getattr(t, "quality_badge", "") for t in tasks}
        for path, date, size in self._all_files:
            entry = self._meta_cache.get(path)
            if (entry and (entry.ctime, entry.size_bytes) == (date, size)
                    and versions.get(path) == self._versions.get(path)):
                entries[path] = entry
            else:
                entries[path] = FileEntry(path, date, size, hints.get(path) or "")
                self._thumb_cache.pop(path, None)
                self._requested.discard(path)
        self._meta_cache = entries
        self._versions = versions
        self._requested.intersection_update(entries)
        self._inflight.intersection_update(self._requested)
        self._thumb_cache = {p: img for p, img in self._thumb_cache.items() if p in entries}
        self._apply_filters()
        if active and active not in entries and self.isVisible():
            notice = QMessageBox(QMessageBox.Icon.Warning, self.translator.translate("error"),
                                 self.translator.translate("file_not_exists"), parent=self)
            notice.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            notice.open()

    def _request_media(self, entry):
        path = entry.filepath
        if path in self._requested:
            return
        ffmpeg = getattr(self.parent_window, "ffmpeg_path", None)
        probe = self._probe_path()
        if not (probe or ffmpeg):
            return
        self._requested.add(path)
        self._inflight.add(path)
        worker = (LocalThumbWorker(entry, probe, ffmpeg) if is_video_file(path)
                  else MediaProbeWorker(entry, probe))
        worker.signals.finished.connect(self._media_ready)
        self._thumb_pool.start(worker, int(path == self._active_filepath))

    def _probe_path(self):
        probe = getattr(self.parent_window, "ffprobe_path", None)
        ffmpeg = getattr(self.parent_window, "ffmpeg_path", None)
        if not probe and ffmpeg:
            probe = os.path.join(os.path.dirname(ffmpeg), "ffprobe" + os.path.splitext(ffmpeg)[1])
        return probe

    def _media_ready(self, entry, meta, image):
        path = entry.filepath
        if self._meta_cache.get(path) is not entry:
            return
        self._inflight.discard(path)
        for key, value in meta.items():
            setattr(entry, key, value)
        if not image.isNull():
            self._thumb_cache[path] = QPixmap.fromImage(image)
        if path in self._cards:
            self._cards[path].refresh()
        if path == self._active_filepath:
            self.inspector.display(path)

    def _sort_changed(self):
        self.settings.setValue("files_tab/sort_mode", self.sort_combo.currentData())
        self._apply_filters()

    def _filter_type(self, kind):
        self.media_type = kind
        self._apply_filters()

    def reset_filters(self):
        with QSignalBlocker(self.search_input):
            self.search_input.clear()
        self._filter_type("all")

    def set_view_mode(self, mode):
        self.view_mode = mode
        self.settings.setValue("files_tab/view_mode", mode)
        self._apply_filters()

    def _apply_filters(self):
        self._batch_timer.stop()
        self._filtered_entries = filter_and_sort_file_entries(
            self._all_files, self.search_input.text(), self.media_type, self.sort_combo.currentData())
        self._rows = {e[0]: i for i, e in enumerate(self._filtered_entries)}
        self.batch.selected_paths.intersection_update(self._rows)
        if not self._all_files:
            self.btn_select.setChecked(False)
        self.btn_select.setEnabled(bool(self._all_files))
        self._update_summary()
        view = self.files_list
        grid = self.view_mode == "grid"
        self._cards.clear()
        with QSignalBlocker(view):
            view.clear()
            view.setViewMode(QListWidget.ViewMode.IconMode if grid else QListWidget.ViewMode.ListMode)
            view.setMovement(QListWidget.Movement.Static)
            view.setResizeMode(QListWidget.ResizeMode.Adjust)
            view.setWrapping(grid)
            view.setUniformItemSizes(True)
            view.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
            view.setSpacing(3)
            self._grid_size = self._tile_size()
            size = self._grid_size if grid else QSize(1, 68)
            for path in self._rows:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, os.path.basename(path))
                item.setSizeHint(size)
                view.addItem(item)
            row = self._rows.get(self._active_filepath, 0) if self._rows else -1
            view.setCurrentRow(row)
        self.stack.setCurrentWidget(self.splitter if self._rows else self.empty_page)
        if row >= 0:
            view.doItemsLayout()
            view.scrollToItem(view.currentItem())
        self._on_row_changed(row)
        self._render_visible()
        self._update_batch()

    def _on_row_changed(self, row):
        old = self._active_filepath
        path = self._filtered_entries[row][0] if 0 <= row < len(self._filtered_entries) else None
        self._active_filepath = path
        if path != old:
            self.inspector_scroll.verticalScrollBar().setValue(0)
        for p in (old, path):
            if p in self._cards:
                self._cards[p].sync_state()
        self.inspector.display(path)
        if path and path not in self._cards:
            self._schedule_render()
        if path:
            self._request_media(self._meta_cache[path])

    def _schedule_render(self):
        self._batch_timer.start(0)

    def _tile_size(self):
        # Reserve scrollbar space even before Qt has laid out the first row.
        width = max(210, self.files_list.width() - 16)
        columns = max(1, width // 215)
        tile = min(278, width // columns - 5)
        return QSize(tile, 76 + round((tile - 20) * 9 / 16))

    def _render_visible(self):
        # Keep only the viewport plus one row on each side alive.
        if not self._rows:
            return
        view = self.files_list
        if self.view_mode == "grid" and self._tile_size() != self._grid_size:
            self._grid_size = self._tile_size()
            with QSignalBlocker(view.model()):
                for i in range(view.count()):
                    view.item(i).setSizeHint(self._grid_size)
            for card in self._cards.values():
                card.fit_grid(self._grid_size)
            view.doItemsLayout()
        if self._follow_resize:
            self._follow_resize = False
            if view.currentItem():
                view.scrollToItem(view.currentItem())
        viewport = view.viewport().rect()
        margin = self._grid_size.height() if self.view_mode == "grid" else 68
        area = viewport.adjusted(0, -margin, 0, margin)
        visible = {p for p, i in self._rows.items() if view.visualItemRect(view.item(i)).intersects(area)}
        if self._active_filepath and not visible:
            visible.add(self._active_filepath)
        for path in self._cards.keys() - visible:
            view.removeItemWidget(view.item(self._rows[path]))
            del self._cards[path]
        cls = FileGridCardWidget if self.view_mode == "grid" else FileMasterRowWidget
        pending = sorted(visible - self._cards.keys(), key=self._rows.get)
        for path in pending[:40]:
            card = cls(path, self)
            self._cards[path] = card
            view.setItemWidget(view.item(self._rows[path]), card)
            self._request_media(self._meta_cache[path])
        if len(pending) > 40:
            self._schedule_render()

    def _update_summary(self):
        tr = self.translator.translate
        stats = compute_files_summary(self._all_files, self._filtered_entries)
        n = stats.total_count
        key = "files_stats_summary"
        if getattr(self.translator, 'current_language', 'ru') == 'en':
            if n == 1:
                key = "files_stats_one"
        elif not 11 <= n % 100 <= 14:
            if n % 10 == 1:
                key = "files_stats_one"
            elif 2 <= n % 10 <= 4:
                key = "files_stats_few"
        self.stats.setText(tr(key).format(count=n, size=format_file_size(stats.total_size_bytes, self.translator)))
        for kind, count in (("all", n), ("video", stats.video_count), ("audio", stats.audio_count)):
            title = tr("files_all" if kind == "all" else "files_filter_" + kind)
            self.filters[kind].setText(f"  {title}   {count}  ")
            self.filters[kind].setChecked(kind == self.media_type)
        for mode, button in self.views.items():
            checked = self.view_mode == mode
            button.setChecked(checked)
            button.setIcon((_get_files_icons(True) if checked else self.icons)[mode])
        if not self._filtered_entries:
            empty = not self._all_files
            prefix = "files_empty_" if empty else "files_no_results_"
            self.empty.set_state(tr(prefix+"title"), tr(prefix+"subtitle"),
                                 FluentIcon.FOLDER if empty else FluentIcon.SEARCH,
                                 tr("history_go_downloads" if empty else "files_reset_filters"),
                                 self.go_downloads_requested.emit if empty else self.reset_filters)

    def set_selection_mode(self, enabled):
        self.batch.enabled = enabled
        self.batch_bar.setVisible(enabled)
        if not enabled:
            self.batch.selected_paths.clear()
        self._update_batch()

    def mark(self, path, checked):
        if self.batch.enabled and path in self._rows:
            if checked:
                self.batch.selected_paths.add(path)
            else:
                self.batch.selected_paths.discard(path)
            self._update_batch()

    def select_all(self):
        self.batch.selected_paths.update(self._rows)
        self._update_batch()

    def clear_selection(self):
        self.batch.selected_paths.clear()
        self._update_batch()

    def _update_batch(self):
        state = self.batch
        tr = self.translator.translate
        _, state.selected_size_bytes = compute_selection_size(self._filtered_entries, state.selected_paths)
        size = format_file_size(state.selected_size_bytes, self.translator)
        self.batch_bar.summary.setText(tr("files_batch_summary").format(count=state.selected_count, size=size))
        self.btn_select.setText(tr("files_select_active").format(count=state.selected_count)
                                if state.enabled else tr("files_select_mode"))
        for button in (self.batch_bar.folder, self.batch_bar.delete, self.batch_bar.clear):
            button.setEnabled(bool(state.selected_paths))
        self.batch_bar.select_all.setEnabled(len(self._rows) > state.selected_count)
        for card in self._cards.values():
            card.sync_state()

    def show_selected(self):
        folders = {os.path.dirname(path) for path in self.batch.selected_paths}
        if folders:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.commonpath(sorted(folders))))

    def _warn(self, key, **kwargs):
        tr = self.translator.translate
        QMessageBox.warning(self, tr("error"), tr(key).format(**kwargs))

    def _forget(self, paths):
        self._scan_generation += 1
        self._all_files = [item for item in self._all_files if item[0] not in paths]
        for path in paths:
            self._meta_cache.pop(path, None)
            self._thumb_cache.pop(path, None)
            self._versions.pop(path, None)
            self._requested.discard(path)
            self._inflight.discard(path)
        if self._active_filepath in paths:
            self._active_filepath = next((p for p in self._rows if p not in paths and
                                          self._rows[p] > self._rows[self._active_filepath]), None)
        self._apply_filters()

    def delete_selected(self):
        paths = self.batch.selected_paths.intersection(self._rows)
        if paths:
            self._delete(paths, batch=True)

    def _delete(self, paths, batch=False):
        tr = self.translator.translate
        if batch:
            _, size = compute_selection_size(self._all_files, paths)
            message = tr("files_batch_delete_confirm").format(
                count=len(paths), size=format_file_size(size, self.translator))
        else:
            message = tr("file_delete_question").format(filename=os.path.basename(next(iter(paths))))
        answer = QMessageBox.question(self, tr("file_delete_title"), message,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = set()
        errors = []
        for path in paths:
            try:
                os.remove(path)
                removed.add(path)
            except FileNotFoundError:
                removed.add(path)
                errors.append(os.path.basename(path) + ": " + tr("file_not_exists"))
            except OSError as exc:
                errors.append(str(exc))
        self._forget(removed)
        if errors:
            self._warn("file_delete_error", error="\n".join(errors))

    def _rename(self, path):
        tr = self.translator.translate
        stem, ext = os.path.splitext(os.path.basename(path))
        name, ok = QInputDialog.getText(self, tr("rename_file_title"), tr("rename_file_prompt"), text=stem)
        clean = re.sub(r'[\\/*?:"<>|]', '', name).strip('. ')
        if not ok or not clean:
            return
        if not clean.lower().endswith(ext.lower()):
            clean += ext
        dest = os.path.join(os.path.dirname(path), clean)
        if os.path.normcase(dest) == os.path.normcase(path):
            return
        if os.path.lexists(dest):
            self._warn("rename_file_exists")
            return
        try:
            os.rename(path, dest)
        except OSError as exc:
            QMessageBox.warning(self, tr("error"), str(exc))
            return
        self._scan_generation += 1
        self._all_files = [(dest if p == path else p, ts, size) for p, ts, size in self._all_files]
        for cache in (self._meta_cache, self._thumb_cache, self._versions):
            if path in cache:
                cache[dest] = cache.pop(path)
        if path in self._inflight:
            # The worker was started with the old name. Do not accept its late result.
            self._inflight.discard(path)
            self._requested.discard(path)
            self._meta_cache[dest] = replace(self._meta_cache[dest], filepath=dest)
        else:
            self._meta_cache[dest].filepath = dest
        for paths in (self._requested, self.batch.selected_paths):
            if path in paths:
                paths.remove(path)
                paths.add(dest)
        self._active_filepath = dest
        self._apply_filters()

    def context_menu(self, path, pos):
        self.files_list.setCurrentRow(self._rows[path])
        menu = QMenu(self)
        for key, label in (("play", "quick_preview"), ("external", "open_in_external_player"),
                           ("ffprobe", "mediainfo_menu"), ("cut", "file_trim_menu"),
                           ("compress", "file_compress_menu"), ("audio", "extract_audio_menu"),
                           ("rename", "rename_file_menu"), ("folder", "show_in_folder"),
                           ("delete", "file_delete")):
            if key in ("cut", "rename"):
                menu.addSeparator()
            action = menu.addAction(self.translator.translate(label))
            action.setData(key)
            if is_audio_file(path) and key in ("compress", "audio"):
                action.setEnabled(False)
        chosen = menu.exec(pos)
        if chosen:
            self.perform(chosen.data(), path)
        menu.deleteLater()

    def perform(self, action, path=None):
        # QPushButton.clicked may pass its checked flag as the second argument.
        if not isinstance(path, str):
            path = self._active_filepath
        if path not in self._rows:
            return
        self.files_list.setCurrentRow(self._rows[path])
        if not os.path.isfile(path):
            self._forget({path})
            self._warn("file_not_exists")
            return
        if action in ("compress", "audio") and is_audio_file(path):
            return
        ffmpeg = getattr(self.parent_window, "ffmpeg_path", None)
        if action == "delete":
            self._delete({path})
        elif action == "rename":
            self._rename(path)
        elif action in ("external", "folder"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path if action == "external" else os.path.dirname(path)))
        elif action == "play":
            preview = VideoPreviewDialog(path, ffmpeg, self.translator, self.parent_window)
            preview.exec()
            if getattr(preview, "exported", False) is True:
                self.load_files(force=True)
        elif action == "ffprobe":
            from .media_info_dialog import MediaInfoDialog
            probe = self._probe_path()
            if not probe or not os.path.isfile(probe):
                self._warn("file_probe_missing")
                return
            MediaInfoDialog(path, probe, self.translator, self).exec()
        elif not ffmpeg:
            self._warn("ffmpeg_not_found")
        else:
            if action == "cut":
                dialog = VideoCutterDialog(path, ffmpeg, self)
            elif action == "compress":
                dialog = VideoCompressDialog(path, ffmpeg, self.translator, self)
            else:
                from .audio_convert_dialog import AudioConvertDialog
                dialog = AudioConvertDialog(path, ffmpeg, self.translator, self)
            if dialog.exec():
                self.load_files(force=True)

    def open_folder(self):
        self.parent_window.open_save_folder()

    def update_theme_icons(self, is_dark):
        self.icons = _get_files_icons(is_dark)
        self.btn_select.setIcon(self.icons["checkbox"])
        self.btn_refresh.setIcon(self.icons["sync"])
        self.btn_open_folder.setIcon(self.icons["folder"])
        for key, icon in self.inspector.actions.items():
            btn = getattr(self.inspector, "btn_" + key)
            btn.setIcon((_get_files_icons(True) if key == "play" else self.icons)[icon])
        for card in self._cards.values():
            card.btn_open.setIcon((_get_files_icons(True) if card.grid else self.icons)["play"])
        self._update_summary()

    def update_translations(self):
        tr = self.translator.translate
        self.header_label.setText(tr("downloaded_files"))
        self.btn_refresh.setToolTip(tr("refresh"))
        self.btn_open_folder.setToolTip(tr("files_folder"))
        self._adapt_header()
        self.search_input.setPlaceholderText(tr("files_search"))
        for mode, button in self.views.items():
            button.setToolTip(tr("files_view_" + mode + "_tooltip"))
            button.setAccessibleName(button.toolTip())
        sort = self.sort_combo.currentData() or self.settings.value("files_tab/sort_mode", "date_desc")
        with QSignalBlocker(self.sort_combo):
            self.sort_combo.clear()
            for label, value in (("newest", "date_desc"), ("largest", "size_desc"), ("name", "name_asc")):
                self.sort_combo.addItem(tr("files_sort_" + label), userData=value)
            self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(sort)))
        self.batch_bar.select_all.setText(tr("files_select_all"))
        self.batch_bar.clear.setText(tr("files_clear_selection"))
        self.inspector.translate()
        for card in self._cards.values():
            card.refresh()
        self._update_summary()
        self._update_batch()
