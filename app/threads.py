import os
import shutil
import tempfile
import logging
import subprocess
import time
import hashlib
from .media_output import run_ffmpeg, url_height, video_height


class _LazyYtDlp:
    _module = None

    def __getattr__(self, name):
        if _LazyYtDlp._module is None:
            import yt_dlp as _real
            _LazyYtDlp._module = _real
        try:
            return getattr(_LazyYtDlp._module, name)
        except AttributeError:
            import importlib
            try:
                submodule = importlib.import_module(f"yt_dlp.{name}")
                setattr(_LazyYtDlp._module, name, submodule)
                return submodule
            except ImportError as err:
                raise AttributeError(f"module 'yt_dlp' has no attribute '{name}'") from err

yt_dlp = _LazyYtDlp()
import threading
import re
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from .stream_helper import StreamResolverHelper
from .path_manager import get_aria2c_path, get_downloads_dir, get_data_dir


class _LazyModule:
    def __init__(self, module_name: str):
        self._module_name = module_name
        self._module = None

    def _load(self):
        if self._module is None:
            import importlib
            self._module = importlib.import_module(self._module_name)
        return self._module

    def __getattr__(self, name):
        return getattr(self._load(), name)


concurrent_futures = _LazyModule('concurrent.futures')


def is_youtube_mix_url(url: str) -> bool:
    """Определяет автогенерируемые YouTube Mix / Radio плейлисты (list=RD..., start_radio=1)."""
    if not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not any(d in host for d in ("youtube.com", "youtu.be")):
        return False
    qs = parse_qs(parsed.query)
    list_vals = qs.get("list", [])
    if any(v.upper().startswith("RD") for v in list_vals):
        return True
    if qs.get("start_radio", [""])[0] == "1":
        return True
    return False


def strip_youtube_playlist_params(url: str) -> str:
    """Удаляет параметры плейлиста/микса (list, start_radio, index) из ссылки YouTube, оставляя само видео."""
    if not url:
        return url
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    if not any(k in qs for k in ("list", "start_radio", "index")):
        return url
    # Если это чистый /playlist?list=..., видео в ссылке нет
    if not qs.get("v") and "youtu.be" not in (parsed.hostname or "").lower():
        return url
    for k in ("list", "start_radio", "index"):
        qs.pop(k, None)
    new_query = urlencode(qs, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def clean_ansi(text: str) -> str:
    """Полное удаление ANSI escape-кодов, терминальных последовательностей и мусорных глифов."""
    if not text:
        return ""
    # Удаление управляющих кодов ESC [...m, ESC ]...BEL, а также непечатаемых символов
    s = re.sub(r'\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~])', '', str(text))
    s = re.sub(r'[\x00-\x1f\x7f\ufffd]', ' ', s)
    # Удаление артефактов шрифта при выводе ESC кодов: '[]', '[0;32m', '[[0m'
    s = re.sub(r'\[\]\[[0-9;]*m|\[\]|\[+[\d;]+m', '', s)
    return re.sub(r'\s+', ' ', s).strip()
from PyQt6.QtCore import QRunnable, pyqtSignal, QObject
from PyQt6.QtGui import QImage

requests = _LazyModule('requests')

logger = logging.getLogger(__name__)

class SettingsSnapshot:
    """Потокобезопасный снимок QSettings для фоновых потоков QRunnable."""

    def __init__(self, settings):
        self._data: dict = {}
        if isinstance(settings, SettingsSnapshot):
            self._data = dict(settings._data)
        elif isinstance(settings, dict):
            self._data = dict(settings)
        elif settings is not None and hasattr(settings, 'allKeys'):
            try:
                for key in settings.allKeys():
                    self._data[key] = settings.value(key)
            except Exception:
                pass

    def value(self, key: str, default=None, type=None):
        val = self._data.get(key, default)
        if val is None:
            return default
        if type is bool:
            if isinstance(val, bool):
                return val
            if isinstance(val, str):
                return val.strip().lower() in ('1', 'true', 'yes', 'on')
            return bool(val)
        if type is int:
            try:
                return int(val)
            except (TypeError, ValueError):
                return default if isinstance(default, int) else 0
        if type is float:
            try:
                return float(val)
            except (TypeError, ValueError):
                return default if isinstance(default, float) else 0.0
        if type is str:
            return str(val)
        return val


def _request_with_tls_fallback(session, method: str, url: str, **kwargs):
    """Выполняет HTTP-запрос с verify=True и безопасным fallback только при SSLError CDN."""
    import requests as _real_requests
    try:
        return session.request(method, url, verify=True, **kwargs)
    except _real_requests.exceptions.SSLError as ssl_err:
        logger.warning(f"[TLS] Ошибка проверки сертификата для {url} ({ssl_err}), повтор с verify=False")
        return session.request(method, url, verify=False, **kwargs)


_http_session = None


def get_http_session():
    global _http_session
    if _http_session is None:
        import requests as _real_requests
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        _http_session = _real_requests.Session()
        retry_strategy = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
        )
        adapter = HTTPAdapter(
            pool_connections=10,
            pool_maxsize=20,
            max_retries=retry_strategy
        )
        _http_session.mount("http://", adapter)
        _http_session.mount("https://", adapter)
        _http_session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
    return _http_session


class ThumbnailCache:
    def __init__(self, max_size=100):
        self._cache = {}
        self._order = []
        self._max_size = max_size
        self._lock = threading.Lock()

    def _get_key(self, url):
        return hashlib.md5(url.encode()).hexdigest()

    def get(self, url):
        with self._lock:
            key = self._get_key(url)
            if key in self._cache:
                if key in self._order:
                    self._order.remove(key)
                self._order.append(key)
                return self._cache[key]
            return None

    def set(self, url, image):
        with self._lock:
            key = self._get_key(url)
            if key in self._cache:
                if key in self._order:
                    self._order.remove(key)
            elif len(self._cache) >= self._max_size and self._order:
                oldest = self._order.pop(0)
                self._cache.pop(oldest, None)
            self._cache[key] = image
            self._order.append(key)

    def clear(self):
        with self._lock:
            self._cache.clear()
            self._order.clear()


thumbnail_cache = ThumbnailCache(max_size=100)


class WorkerSignals(QObject):
    info_fetched = pyqtSignal(dict)
    finished = pyqtSignal()
    error = pyqtSignal(str)
    progress = pyqtSignal(int, str)
    thumbnail_loaded = pyqtSignal(QImage)


class UniversalSnifferSignals(QObject):
    stream_found = pyqtSignal(dict)
    error = pyqtSignal(str)
    status_updated = pyqtSignal(str)


class UniversalSnifferWorker(QRunnable):
    """
    Фоновый рабочий поток универсального перехватчика (Level 3).
    Выполняет двухэтапный поиск потока (curl_cffi -> Playwright Headless Edge)
    и передает захваченный поток с заголовками и куками в основной поток.
    Поддерживает мгновенную отмену по сигналу пользователя или остановке задачи.
    """
    def __init__(self, url: str, timeout: int = 18, task=None, interactive: bool = False):
        super().__init__()
        self.url = url
        self.timeout = timeout
        self.task = task
        self.interactive = interactive
        self._is_cancelled = False
        self.signals = UniversalSnifferSignals()

    def cancel(self):
        self._is_cancelled = True
        if self.task:
            self.task.request_stop()

    def is_cancelled_check(self) -> bool:
        if self._is_cancelled:
            return True
        if self.task and self.task.is_stop_requested():
            return True
        return False

    def run(self):
        try:
            if self.is_cancelled_check():
                return

            from .universal_sniffer import sniff_media_stream, InteractiveBrowserSniffer, classify_sniffer_failure

            def on_status(msg):
                if not self.is_cancelled_check():
                    self.signals.status_updated.emit(msg)

            diag = {}
            if self.interactive:
                res = InteractiveBrowserSniffer.sniff(
                    self.url,
                    timeout=self.timeout,
                    status_callback=on_status,
                    is_cancelled=self.is_cancelled_check,
                    diagnostics=diag,
                )
            else:
                res = sniff_media_stream(
                    self.url,
                    timeout=self.timeout,
                    status_callback=on_status,
                    is_cancelled=self.is_cancelled_check,
                    diagnostics=diag,
                )

            if self.is_cancelled_check():
                logger.info(f"[UniversalSnifferWorker] Задача {self.url} остановлена, результат отменен.")
                return

            if res:
                self.signals.stream_found.emit(res)
            else:
                _, friendly_reason = classify_sniffer_failure(diag)
                self.signals.error.emit(friendly_reason)
        except Exception as e:
            if not self.is_cancelled_check():
                self.signals.error.emit(str(e))


class InfoWorker(QRunnable):
    def __init__(self, url, settings, headers=None, referer=None, cookies=None):
        super().__init__()
        self.url = url
        self.settings = SettingsSnapshot(settings)
        self.headers = headers or {}
        self.referer = referer
        self.cookies = cookies or {}
        self.signals = WorkerSignals()

    def run(self):
        try:
            info_referer = self.referer or StreamResolverHelper.get_stream_referer(self.url, default_referer='https://vi3000.top/')

            u_clean = self.url.lower().split('?')[0]
            is_direct_stream = any(d in u_clean for d in ('solodcdn', 'rooster.cloud2')) or u_clean.endswith(('.mp4', '.mkv', '.webm', '.ts', '.mov', '.avi'))
            if is_direct_stream:
                try:
                    s_head = requests.Session()
                    s_head.trust_env = False
                    h_resp = _request_with_tls_fallback(
                        s_head,
                        'HEAD',
                        self.url,
                        headers={
                            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                            'Referer': info_referer,
                            'Origin': info_referer.rstrip('/')
                        },
                        timeout=4,
                        allow_redirects=True
                    )
                    cl = h_resp.headers.get('Content-Length')
                    filesize = int(cl) if cl and cl.isdigit() else 0
                    if h_resp.status_code in (200, 206) and filesize > 1024:
                        target_h = url_height(self.url)
                        title = os.path.splitext(os.path.basename(u_clean))[0]
                        if any(d in self.url for d in ('solodcdn', 'kodik')):
                            match = re.search(r'/(\d{3,4})\.mp4$', u_clean)
                            if match:
                                target_h = int(match[1])
                                title = f"Kodik Video ({target_h}p)"
                        formats = [{
                            'format_id': f"{target_h}p" if target_h else "direct",
                            'url': self.url,
                            'ext': 'mp4',
                            'height': target_h,
                            'filesize': filesize,
                            'filesize_approx': filesize,
                            'vcodec': 'h264',
                            'acodec': 'aac',
                        }]
                        if any(d in self.url for d in ('solodcdn', 'kodik')):
                            m_kodik = re.search(r'/(\d{3,4})\.mp4', self.url)
                            if m_kodik:
                                curr_h = int(m_kodik.group(1))
                                for alt_h in (360, 480, 720, 1080):
                                    if alt_h == curr_h:
                                        continue
                                    formats.append({
                                        'format_id': f"{alt_h}p",
                                        'url': re.sub(r'/\d{3,4}\.mp4', f'/{alt_h}.mp4', self.url),
                                        'ext': 'mp4',
                                        'height': alt_h,
                                        'width': int(alt_h * 16 / 9),
                                        'filesize': int(filesize * (alt_h / curr_h) ** 1.3) if filesize else 0,
                                        'filesize_approx': int(filesize * (alt_h / curr_h) ** 1.3) if filesize else 0,
                                        'vcodec': 'h264',
                                        'acodec': 'aac',
                                    })
                        direct_info = {
                            'id': hashlib.md5(self.url.encode()).hexdigest()[:10],
                            'title': title,
                            'ext': 'mp4',
                            'height': target_h,
                            'formats': formats,
                            'filesize': filesize,
                            'filesize_approx': filesize,
                            'extractor': 'generic',
                            'extractor_key': 'DirectStream',
                            'webpage_url': self.url,
                        }
                        try:
                            self.signals.info_fetched.emit(direct_info)
                        except RuntimeError:
                            pass
                        return
                except Exception as e_head:
                    logger.debug(f"Direct stream fast HEAD probe failed ({e_head}), falling back to yt-dlp")

            info_logger = _YtdlLogger(logger)
            ydl_opts = {
                'quiet': True,
                'skip_download': True,
                'nocheckcertificate': True,
                'ignoreerrors': True,
                'enable_js': True,
                'logger': info_logger,
                'remote_components': {'ejs:github': True},
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                    'Referer': info_referer,
                    'Origin': info_referer.rstrip('/')
                }
            }
            if self.headers:
                ydl_opts['http_headers'].update(self.headers)
            if self.cookies and isinstance(self.cookies, dict):
                ydl_opts['http_headers']['Cookie'] = '; '.join(f"{k}={v}" for k, v in self.cookies.items())

            # High-speed analysis optimizations across all platforms
            ydl_opts.update({
                'noplaylist': True,
                'writesubtitles': False,
                'allsubtitles': False,
                'writeautomaticsub': False,
                'getcomments': False,
                'no_color': True,
            })

            u_lower = self.url.lower()
            is_youtube = any(d in u_lower for d in ('youtube.com', 'youtu.be'))
            is_tiktok = any(d in u_lower for d in ('tiktok.com',))

            if is_youtube:
                ydl_opts.update({
                    'socket_timeout': 10,
                })
            elif is_tiktok:
                ydl_opts.update({
                    'socket_timeout': 8,
                    'extractor_args': {
                        'tiktok': {
                            'api_hostname': 'api16-normal-c-useast1a.tiktokv.com'
                        }
                    }
                })
            else:
                ydl_opts.update({
                    'socket_timeout': 8,
                    'extract_flat': 'discard_in_playlist',
                    'check_formats': False,
                    'lazy_playlist': True,
                })
            use_cookies = self.settings.value('use_cookies', False, type=bool)
            if use_cookies:
                source_type = self.settings.value('cookie_source_type', 'file')
                if source_type == 'file':
                    cookie_file = self.settings.value('cookies_path', '')
                    if cookie_file and os.path.exists(cookie_file):
                        ydl_opts['cookiefile'] = cookie_file
                else:
                    # ИЗОЛЯЦИЯ: Живые куки браузера запрашиваются только для YouTube
                    if is_youtube:
                        browser = self.settings.value('cookie_browser', self.settings.value('cookie_source', 'none'))
                        if browser and browser != 'none':
                            try:
                                from .browser_cookies import get_best_browser_cookiefile
                                live_file, count, b_name = get_best_browser_cookiefile(browser)
                                if live_file and count > 0:
                                    ydl_opts['cookiefile'] = live_file
                            except Exception as e:
                                logger.warning(f"Browser {browser} not available for cookies: {e}")

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(self.url, download=False)
                    if not info:
                        real_err = info_logger.last_error or "yt-dlp не смог извлечь информацию о видео (контент недоступен или неподдерживаемый URL)"
                        raise Exception(real_err)
                    try:
                        self.signals.info_fetched.emit(info)
                    except RuntimeError:
                        pass
            except Exception as e:
                err_str = str(e).lower()
                if ('cookie' in err_str or 'dpapi' in err_str) and ('cookiesfrombrowser' in ydl_opts or 'cookiefile' in ydl_opts):
                    logger.warning(f"Cookie extraction failed ({e}), retrying without cookies...")
                    ydl_opts.pop('cookiesfrombrowser', None)
                    ydl_opts.pop('cookiefile', None)
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(self.url, download=False)
                        if not info:
                            real_err = info_logger.last_error or "yt-dlp не смог извлечь информацию о видео (контент недоступен или неподдерживаемый URL)"
                            raise Exception(real_err) from None
                        try:
                            self.signals.info_fetched.emit(info)
                        except RuntimeError:
                            pass
                else:
                    raise
        except Exception as e:
            logger.error(f"InfoWorker error for {self.url}: {e}")
            try:
                self.signals.error.emit(str(e))
            except RuntimeError:
                pass


class ThumbnailWorker(QRunnable):
    def __init__(self, url, task):
        super().__init__()
        self.url = url
        self.task = task
        self.signals = WorkerSignals()

    def run(self):
        try:
            cached = thumbnail_cache.get(self.url)
            if cached is not None:
                self.signals.thumbnail_loaded.emit(cached)
                return

            session = get_http_session()
            response = session.get(self.url, timeout=10)
            response.raise_for_status()
            image = QImage()
            image.loadFromData(response.content)
            if not image.isNull():
                thumbnail_cache.set(self.url, image)
                self.signals.thumbnail_loaded.emit(image)
        except Exception as e:
            logger.debug(f"Failed to load thumbnail from {self.url}: {e}")


class PlaylistCheckWorker(QRunnable):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.signals = WorkerSignals()

    def run(self):
        try:
            ydl_opts = {
                'quiet': True,
                'extract_flat': 'in_playlist',
                'skip_download': True,
                'nocheckcertificate': True,
                'ignoreerrors': True,
                'noplaylist': False,
            }
            if is_youtube_mix_url(self.url):
                ydl_opts['playlistend'] = 50
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(self.url, download=False)
                if info:
                    self.signals.info_fetched.emit(info)
                else:
                    self.signals.error.emit("Нет данных")
        except Exception as e:
            self.signals.error.emit(str(e))


class _YtdlLogger:
    def __init__(self, parent_logger):
        self.parent = parent_logger
        self.last_error = ""
        self.skipped_archive = False

    def debug(self, msg):
        if msg and "already been recorded in the archive" in str(msg):
            self.skipped_archive = True

    def info(self, msg):
        if msg and "already been recorded in the archive" in str(msg):
            self.skipped_archive = True

    def warning(self, msg):
        self.parent.warning(f"[yt-dlp] {msg}")

    def error(self, msg):
        self.last_error = str(msg)
        self.parent.error(f"[yt-dlp] {msg}")


class DownloadWorker(QRunnable):
    def __init__(self, task, settings, ffmpeg_path, translator):
        super().__init__()
        self.task = task
        self.settings = SettingsSnapshot(settings)
        self.ffmpeg_path = ffmpeg_path
        self.translator = translator
        self.signals = WorkerSignals()
        self._cancel_requested = False

        self._start_time = None
        self._monitor_running = False
        self._last_downloaded_filename = None

    def cancel(self):
        logger.info(f"Пользователь нажал ОТМЕНУ для {self.task.url}")
        self._cancel_requested = True
        self._monitor_running = False
        self.task.request_stop()

    def simple_progress_hook(self, d):
        if self._cancel_requested or self.task.is_stop_requested():
            raise yt_dlp.utils.DownloadCancelled("Остановлено юзером")

        fn = d.get('filename') or ''
        info_dict = d.get('info_dict') or {}
        fn_lower = fn.lower()
        sub_exts = ('.vtt', '.srt', '.ass', '.lrc', '.sub', '.sbv')
        is_subtitle = (
            any(fn_lower.endswith(ext) or f'{ext}.part' in fn_lower or f'{ext}.ytdl' in fn_lower for ext in sub_exts)
            or info_dict.get('ext') in ('vtt', 'srt', 'ass', 'lrc', 'sub', 'sbv')
            or info_dict.get('extractor_key') == 'Subtitles'
            or d.get('postprocessor') in ('FFmpegSubtitlesConvertor', 'FFmpegEmbedSubtitle')
        )

        if d.get('status') == 'downloading':
            if is_subtitle:
                return

            total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
            downloaded = d.get('downloaded_bytes', 0)

            speed_val = d.get('speed')
            if speed_val is not None and speed_val > 0:
                if speed_val >= 1024 * 1024:
                    speed = f"{speed_val / (1024 * 1024):.2f} MiB/s"
                else:
                    speed = f"{speed_val / 1024:.1f} KiB/s"
            else:
                speed_raw = d.get('_speed_str', '')
                speed = clean_ansi(speed_raw) or 'N/A'

            eta_val = d.get('eta')
            if eta_val is not None and eta_val >= 0:
                eta_val = int(eta_val)
                if eta_val >= 3600:
                    eta = f"{eta_val // 3600:02d}:{int((eta_val % 3600) // 60):02d}:{int(eta_val % 60):02d}"
                else:
                    eta = f"{int(eta_val // 60):02d}:{int(eta_val % 60):02d}"
            else:
                eta_raw = d.get('_eta_str', '')
                eta = clean_ansi(eta_raw)

            eta_part = f" • ост. {eta}" if eta else ""

            frag_index = d.get('fragment_index')
            frag_count = d.get('fragment_count')
            frag_info = f" [{frag_index}/{frag_count}]" if frag_index and frag_count else ""

            if total > 0:
                # Стабилизация размера: если размер уже определен, не перезаписываем его плавающими оценками каждого фрагмента
                curr_size = getattr(self.task, 'file_size_str', '')
                if not curr_size or curr_size in ('...', ''):
                    if total > 100 * 1024 or getattr(self.task, 'audio_only', False):
                        self.task.set_file_size(total)
                percent = int((downloaded / total) * 90)
                self.task.update_progress(percent, f"Скачивание: {percent}%{frag_info}, {speed}{eta_part}")
            elif frag_index and frag_count:
                percent = int((frag_index / frag_count) * 90)
                self.task.update_progress(percent, f"Скачивание: {percent}% (фрагмент {frag_index}/{frag_count}), {speed}{eta_part}")
            else:
                mb = downloaded / (1024 * 1024)
                self.task.update_progress(0, f"Скачивание: {mb:.1f} MB, {speed}{eta_part}")

        elif d.get('status') == 'finished':
            if is_subtitle:
                return
            fn = d.get('filename')
            if fn:
                self._last_downloaded_filename = fn
            info_dict = d.get('info_dict', {})
            real_t = info_dict.get('title')
            custom_t = getattr(self.task, 'custom_title', None)
            if not custom_t and real_t and (not getattr(self.task, 'title', None) or self.task.title in ("...", "")):
                if real_t in ('720', '1080', '480', '360', 'master', 'manifest', 'index') or (isinstance(real_t, str) and real_t.isdigit()):
                    if any(d_url in self.task.url for d_url in ('solodcdn', 'kodik')):
                        real_t = f"Kodik Video ({real_t}p)" if real_t.isdigit() else "Kodik Video"
                    elif any(d_url in self.task.url for d_url in ('ya-ligh', 'aniboom')):
                        real_t = "AniBoom Video"
                self.task.title = real_t
                self.task.info_updated.emit()

            real_h = info_dict.get('height')
            if getattr(self.task, 'audio_only', False) or info_dict.get('vcodec') == 'none':
                audio_fmt = str(self.settings.value('audio_format', 'mp3')).upper()
                self.task.quality_badge = "MP3" if getattr(self.task, 'quality_override', '') == 'audio_mp3' or audio_fmt == 'MP3' else "AUDIO"
                self.task.info_updated.emit()
            elif real_h:
                self.task.quality_badge = f"{real_h}p"
                self.task.info_updated.emit()

            logger.debug(f"[VOD] Поток скачан: {fn}. Ждем склейку...")

    def _remember_output(self, filename):
        self._last_downloaded_filename = filename

    def simple_pp_hook(self, d):
        status = d.get('status')
        pp = d.get('postprocessor')
        logger.debug(f"[VOD POSTPROCESSOR] {pp} -> {status}")

        if status == 'started':
            self.task.update_progress(95, "Склейка видео и звука...")
        elif status == 'finished':
            info_dict = d.get('info_dict', {})
            pp_file = info_dict.get('filepath') or info_dict.get('_filename')
            if pp_file:
                self._last_downloaded_filename = pp_file
            if pp == 'FFmpegExtractAudio' or getattr(self.task, 'audio_only', False):
                audio_fmt = str(self.settings.value('audio_format', 'mp3')).upper()
                self.task.quality_badge = "MP3" if audio_fmt == 'MP3' else "AUDIO"
            elif info_dict.get('height'):
                self.task.quality_badge = f"{info_dict.get('height')}p"
            real_t = info_dict.get('title')
            custom_t = getattr(self.task, 'custom_title', None)
            if not custom_t and real_t and (not getattr(self.task, 'title', None) or self.task.title in ("...", "")):
                if real_t in ('720', '1080', '480', '360', 'master', 'manifest', 'index') or (isinstance(real_t, str) and real_t.isdigit()):
                    if any(d_url in self.task.url for d_url in ('solodcdn', 'kodik')):
                        real_t = f"Kodik Video ({real_t}p)" if real_t.isdigit() else "Kodik Video"
                    elif any(d_url in self.task.url for d_url in ('ya-ligh', 'aniboom')):
                        real_t = "AniBoom Video"
                self.task.title = real_t
                self.task.info_updated.emit()
            self.task.update_progress(99, "Сохранение...")

    def _monitor_progress_twitch(self, target_file):
        last_size = 0
        last_time = time.time()

        while self._monitor_running and not self._cancel_requested and not self.task.is_stop_requested():
            try:
                if target_file and os.path.exists(target_file):
                    size = os.path.getsize(target_file)
                    now = time.time()
                    diff = now - last_time
                    speed_bps = (size - last_size) / diff if diff > 0 else 0
                    last_size, last_time = size, now

                    speed_str = f"{speed_bps / 1024:.1f} KB/s" if speed_bps < 1024 * 1024 else f"{speed_bps / (1024 * 1024):.2f} MB/s"
                    mb = size / (1024 * 1024)
                    size_str = f"{mb:.1f} MB" if mb < 1024 else f"{mb / 1024:.2f} GB"

                    self.task.update_progress(0, f"{self.translator.translate('status_recording')} {size_str} | {speed_str}")
                else:
                    self.task.update_progress(0, self.translator.translate("live_connecting"))
            except Exception:
                pass
            time.sleep(1)

    def _default_save_path(self):
        return get_downloads_dir()

    def run(self):
        logger.info(f"--- СТАРТ ЗАДАЧИ: {self.task.url} ---")
        try:
            self.task.recording_failed = False
            save_path = self.settings.value('save_path', '')
            if not save_path or not os.path.isdir(save_path):
                save_path = self._default_save_path()
            self.task.save_path = save_path

            # Автовосстановление оригинального веб-адреса, если в url попал временный CDN плейлист
            orig_url = getattr(self.task, 'original_url', None) or (
                getattr(self.task, 'info', {}).get('webpage_url') if isinstance(getattr(self.task, 'info', None), dict) else None
            )
            if orig_url and any(cdn in self.task.url.lower() for cdn in ('ttvnw.net', 'googlevideo.com', 'fbcdn.net')):
                logger.info(f"Восстановление оригинального URL: {self.task.url} -> {orig_url}")
                self.task.url = orig_url

            u_lower = self.task.url.lower()
            host = urlparse(u_lower).hostname or ''
            is_twitch = host == 'twitch.tv' or host.endswith('.twitch.tv')
            is_twitch_vod_or_clip = (
                '/videos/' in u_lower or
                '/clip/' in u_lower or
                'clips.twitch.tv' in u_lower
            )

            # Прямая трансляция канала Twitch (НЕ архивные записи /videos/ и НЕ клипы)
            info = getattr(self.task, 'info', None) or {}
            live = info.get('is_live') is True or info.get('live_status') == 'is_live'
            stream_url = info.get('url') or self.task.url
            is_hls = urlparse(stream_url).path.lower().endswith('.m3u8') or str(info.get('protocol', '')).startswith('m3u8')
            if is_twitch and not is_twitch_vod_or_clip:
                logger.info("[TWITCH] Режим: ЗАПИСЬ ПРЯМОГО СТРИМА TWITCH")
                self._run_twitch_stream(save_path)
            elif live and is_hls and urlparse(stream_url).scheme in ('http', 'https') and not self.task.audio_only:
                self._record_live(save_path, stream_url, self.task.title)
            else:
                logger.info("[VOD] Режим: ОБЫЧНОЕ ВИДЕО (VOD / ЗАПИСЬ / КЛИП)")
                self._run_standard_vod(save_path)

        except yt_dlp.utils.DownloadCancelled:
            logger.info("Загрузка отменена юзером/скриптом.")
            self.task.set_status(self.task.Status.STOPPED)
        except Exception as e:
            logger.exception(f"Критическая ошибка в потоке загрузки: {e}")
            clean_err_msg = clean_ansi(str(e))
            clean_err_msg = re.sub(r'^(?:ERROR:\s*)+', '', clean_err_msg, flags=re.IGNORECASE).strip()
            try:
                self.signals.error.emit(self.translator.translate("download_failed_detail").format(detail=clean_err_msg))
            except RuntimeError:
                pass
        finally:
            logger.info(f"--- ПОТОК ЗАВЕРШЕН: {self.task.url} ---")
            self._monitor_running = False
            try:
                self.signals.finished.emit()
            except RuntimeError:
                pass

    def _resolve_format_and_pps(self):
        u = self.task.url.lower()
        platform_key = None
        if 'youtube.com' in u or 'youtu.be' in u:
            platform_key = 'quality_youtube'
        elif 'rutube.ru' in u:
            platform_key = 'quality_rutube'
        elif 'tiktok.com' in u:
            platform_key = 'quality_tiktok'
        elif 'instagram.com' in u:
            platform_key = 'quality_instagram'
        elif 'vk.com' in u or 'vkvideo.ru' in u:
            platform_key = 'quality_vk'
        elif 'pornhub.com' in u:
            platform_key = 'quality_pornhub'
        elif 'facebook.com' in u or 'fb.watch' in u:
            platform_key = 'quality_facebook'
        elif 'twitter.com' in u or 'x.com' in u:
            platform_key = 'quality_x_twitter'
        elif 'kinopoisk.ru' in u:
            platform_key = 'quality_kinopoisk'
        elif 'twitch.tv' in u:
            platform_key = 'quality_twitch'
        elif 'kick.com' in u:
            platform_key = 'quality_kick'
        elif 'kinopub' in u or 'kino.pub' in u or 'rezka' in u or 'voidboost' in u:
            platform_key = 'quality_kinopub'
        elif 'animego' in u or 'aniboom' in u or 'kodik' in u:
            platform_key = 'quality_animego'
        elif 'vi3000' in u or 'lampa' in u or 'cub' in u:
            platform_key = 'quality_lampa'
        elif 'pinterest.com' in u or 'pin.it' in u:
            platform_key = 'quality_pinterest'

        task_override = getattr(self.task, 'quality_override', None)
        task_audio_only = getattr(self.task, 'audio_only', False)

        if task_audio_only or task_override in ('audio_only', 'audio_mp3'):
            fmt = 'bestaudio/best'
            merge_fmt = None
            audio_codec = 'mp3' if task_override == 'audio_mp3' else str(self.settings.value('audio_format', 'mp3')).lower()
            audio_quality = '320' if task_override == 'audio_mp3' else str(self.settings.value('audio_bitrate', '192'))
            if audio_quality == 'VBR/Best':
                audio_quality = '0'
            pps = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': audio_codec,
                'preferredquality': audio_quality,
            }]
            if self.settings.value('embed_metadata', True, type=bool):
                pps.append({'key': 'FFmpegMetadata', 'add_metadata': True})
            if self.settings.value('embed_thumbnail', True, type=bool):
                pps.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
            return fmt, merge_fmt, pps
        elif task_override and (task_override.endswith('p') or task_override.isdigit()):
            h = task_override.rstrip('p')
            is_yt = ('youtube.com' in u or 'youtu.be' in u)
            if is_yt:
                fmt = (
                    f'bestvideo[format_note!*=Premium][height<={h}][ext=mp4]+bestaudio[ext=m4a]/'
                    f'bestvideo[format_note!*=Premium][height<={h}]+bestaudio/'
                    f'bestvideo[format_note!*=Premium][width<={h}]+bestaudio/'
                    f'bestvideo[format_note!*=Premium]+bestaudio/'
                    f'best[height<={h}]/best'
                )
            else:
                fmt = (
                    f'bestvideo[height<={h}]+bestaudio/'
                    f'bestvideo[width<={h}]+bestaudio/'
                    f'bestvideo[height<={h}]/'
                    f'best[height<={h}]/'
                    f'bestvideo+bestaudio/'
                    f'best/b/all'
                )
            return fmt, 'mp4', []
        elif task_override == 'best':
            is_yt = ('youtube.com' in u or 'youtu.be' in u)
            if is_yt:
                fmt = 'bestvideo[format_note!*=Premium][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium]+bestaudio/best'
            else:
                fmt = 'bestvideo+bestaudio/best'
            return fmt, 'mp4', []

        fmt = self.settings.value(platform_key, '') if platform_key else ''
        pps = []
        merge_fmt = 'mp4'

        codec_pref = self.settings.value('video_codec_preference', 'auto')
        is_yt = ('youtube.com' in u or 'youtu.be' in u)

        if not fmt or fmt == 'best':
            if is_yt:
                if codec_pref == 'h264':
                    fmt = 'bestvideo[format_note!*=Premium][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium][vcodec^=avc1]+bestaudio/bestvideo[format_note!*=Premium][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium]+bestaudio/best'
                elif codec_pref == 'av1_vp9':
                    fmt = 'bestvideo[format_note!*=Premium][vcodec^=av01|vcodec^=vp9]+bestaudio/bestvideo[format_note!*=Premium]+bestaudio/best'
                else:
                    fmt = 'bestvideo[format_note!*=Premium][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium]+bestaudio/best'
            else:
                fmt = 'bestvideo+bestaudio/best'
        elif fmt == 'bestaudio/best':
            merge_fmt = None
            audio_codec = str(self.settings.value('audio_format', 'mp3')).lower()
            audio_quality = str(self.settings.value('audio_bitrate', '192'))
            if audio_quality == 'VBR/Best':
                audio_quality = '0'
            pps.append({
                'key': 'FFmpegExtractAudio',
                'preferredcodec': audio_codec,
                'preferredquality': audio_quality,
            })
            if self.settings.value('embed_metadata', True, type=bool):
                pps.append({'key': 'FFmpegMetadata', 'add_metadata': True})
            if self.settings.value('embed_thumbnail', True, type=bool):
                pps.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
        elif fmt == 'video_only_stripped':
            fmt = 'bestvideo[format_note!*=Premium]/bestvideo/best' if is_yt else 'bestvideo/best'
        elif fmt == 'worst':
            fmt = 'worstvideo+worstaudio/worst'
        elif '[height<=' in fmt:
            h_match = re.search(r'height<=(\d+)', fmt)
            if h_match:
                h = h_match.group(1)
                if is_yt:
                    if codec_pref == 'h264' and '[vcodec' not in fmt:
                        fmt = f'bestvideo[format_note!*=Premium][height<={h}][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium][width<={h}][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/bestvideo[format_note!*=Premium][height<={h}]+bestaudio/best[height<={h}]/best'
                    elif codec_pref == 'av1_vp9' and '[vcodec' not in fmt:
                        fmt = f'bestvideo[format_note!*=Premium][height<={h}][vcodec^=av01|vcodec^=vp9]+bestaudio/bestvideo[format_note!*=Premium][width<={h}][vcodec^=av01|vcodec^=vp9]+bestaudio/bestvideo[format_note!*=Premium][height<={h}]+bestaudio/best[height<={h}]/best'
                    else:
                        fmt = f'bestvideo[format_note!*=Premium][height<={h}]+bestaudio/bestvideo[format_note!*=Premium][width<={h}]+bestaudio/bestvideo[format_note!*=Premium]+bestaudio/best[height<={h}]/best'
                else:
                    fmt = f'bestvideo[height<={h}]+bestaudio/bestvideo[width<={h}]+bestaudio/bestvideo[height<={h}]/best[height<={h}]/bestvideo+bestaudio/best/b/all'

        if ('youtube.com' in u or 'youtu.be' in u) and fmt and fmt != 'bestaudio/best':
            parts = fmt.split('/')
            clean_parts = []
            for part in parts:
                if 'bestvideo' in part and '[format_note!*=Premium]' not in part:
                    part = part.replace('bestvideo', 'bestvideo[format_note!*=Premium]')
                if (part == 'best' or part.startswith('best[')) and '[format_note!*=Premium]' not in part:
                    part = part.replace('best', 'best[format_note!*=Premium]', 1)
                clean_parts.append(part)
            fmt = '/'.join(clean_parts)

        return fmt, merge_fmt, pps

    def _apply_video_height(self, path):
        height = video_height(path, self.ffmpeg_path)
        if not height:
            return path
        badge = f"{height}p"
        self.task.measured_height = height
        self.task.quality_badge = badge
        template = self.settings.value('filename_template', '') or '{title} [{quality}]'
        stem, ext = os.path.splitext(path)
        expected = getattr(self, '_output_template', '').removesuffix('.%(ext)s')
        # Only rename the exact output owned by this task, never a guessed match.
        if stem != expected or '{quality}' not in os.path.basename(template):
            return path
        corrected = StreamResolverHelper.resolve_output_template(
            save_path=os.path.dirname(path), template=os.path.basename(template),
            task=self.task, quality_tag=badge, range_suffix=self._range_suffix,
            is_ytdlp=False, create_dirs=False,
        ) + ext
        if corrected != path and not os.path.exists(corrected):
            try:
                os.rename(path, corrected)
                return corrected
            except OSError as exc:
                logger.warning("Cannot update quality in filename: %s", exc)
        return path

    def _extract_mp3(self, path):
        self.task.update_progress(96, self.translator.translate('converting_progress'))
        output = os.path.splitext(path)[0] + '.mp3'
        run_ffmpeg([self.ffmpeg_path, '-y', '-i', path, '-vn', '-acodec',
                    'libmp3lame', '-b:a', '320k', output], output)
        try:
            os.remove(path)
        except OSError as exc:
            logger.warning("Cannot remove source after conversion: %s", exc)
        return output

    def _run_standard_vod(self, save_path):
        self.task.is_stream_mode = False
        logger.debug(f"[VOD] Папка сохранения: {save_path}")
        self._start_time = time.time()

        try:
            free_space = shutil.disk_usage(save_path).free
            if free_space < 100 * 1024 * 1024:
                raise OSError(f"Недостаточно свободного места на диске ({free_space // (1024*1024)} МБ доступно)")
        except OSError as e:
            if "Недостаточно свободного места" in str(e):
                raise
            logger.warning(f"Не удалось проверить свободное место на диске: {e}")

        fmt, merge_fmt, extra_pps = self._resolve_format_and_pps()

        # Определение тега качества для уникальности имени файла
        raw_badge = (getattr(self.task, 'quality_badge', '') or getattr(self.task, 'custom_quality', '') or "").replace(' ▾', '').strip()
        is_audio = getattr(self.task, 'audio_only', False) or getattr(self.task, 'quality_override', '') in ('audio_only', 'audio_mp3') or fmt == 'bestaudio/best'

        q_tag = ""
        if is_audio:
            q_tag = "MP3"
        elif raw_badge:
            m_b = re.search(r'(\d{3,4}p|4K|2K|AUDIO|MP3)', raw_badge, re.IGNORECASE)
            q_tag = m_b.group(1) if m_b else raw_badge
        elif getattr(self.task, 'quality_override', None):
            qo = str(self.task.quality_override).strip()
            if qo.isdigit():
                q_tag = f"{qo}p"
            elif qo.endswith('p'):
                q_tag = qo
        elif '[height<=' in fmt:
            h_m = re.search(r'height<=(\d+)', fmt)
            if h_m:
                q_tag = f"{h_m.group(1)}p"

        if not q_tag:
            height = url_height(self.task.url)
            if height:
                q_tag = f"{height}p"

        time_range = getattr(self.task, 'time_range', None)
        range_suffix = ""
        if time_range:
            s_sec, e_sec = time_range
            s_str = f"{int(s_sec//3600):02d}-{int((s_sec%3600)//60):02d}-{int(s_sec%60):02d}" if s_sec >= 3600 else f"{int(s_sec//60):02d}-{int(s_sec%60):02d}"
            e_str = f"{int(e_sec//3600):02d}-{int((e_sec%3600)//60):02d}-{int(e_sec%60):02d}" if e_sec >= 3600 else f"{int(e_sec//60):02d}-{int(e_sec%60):02d}"
            range_suffix = f"_[{s_str}_{e_str}]"

        filename_tpl = str(self.settings.value('filename_template', '{title} [{quality}]') or '{title} [{quality}]')
        out_template = StreamResolverHelper.resolve_output_template(
            save_path=save_path,
            template=filename_tpl,
            task=self.task,
            quality_tag=q_tag,
            range_suffix=range_suffix,
            is_ytdlp=True,
            create_dirs=True,
        )
        self._output_template = out_template
        self._range_suffix = range_suffix
        out_dir = os.path.dirname(out_template) or save_path

        referer_url = getattr(self.task, 'referer', None)
        if not referer_url:
            if 'nip.io' in self.task.url or 'alloha' in self.task.url:
                referer_url = 'https://vi3000.top/'
            else:
                referer_url = StreamResolverHelper.get_stream_referer(self.task.url, default_referer='https://kinopub.me/')

        ydl_opts = {
            'outtmpl': out_template,
            'post_hooks': [self._remember_output],
            'format': fmt,
            'overwrites': True,
            'ffmpeg_location': self.ffmpeg_path,
            'progress_hooks': [self.simple_progress_hook],
            'postprocessor_hooks': [self.simple_pp_hook],
            'quiet': True,
            'noprogress': True,
            'noplaylist': True,
            'ignoreerrors': False,
            'nocheckcertificate': True,
            'color': 'never',
            'enable_js': True,
            'remote_components': {'ejs:github': True},

            # --- ЗАЩИТА ОТ РАЗРЫВА СОЕДИНЕНИЯ С СЕРВЕРОМ ---
            'retries': 0,  # DownloadManager owns restarts and delays.
            'fragment_retries': min(2, max(0, self.settings.value('auto_retry_count', 2, type=int))),
            'skip_unavailable_fragments': False,
            'file_access_retries': 10,  # Попытки доступа к файлу
            'continuedl': True,  # Обязательно докачивать файл при обрыве
            # -----------------------------------------------
            'postprocessors': list(extra_pps)
        }

        if not ('youtube.com' in self.task.url or 'youtu.be' in self.task.url):
            ydl_opts['http_headers'] = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Accept': '*/*',
                'Referer': referer_url,
                'Origin': referer_url.strip('/')
            }
            task_headers = getattr(self.task, 'http_headers', None)
            if task_headers and isinstance(task_headers, dict):
                ydl_opts['http_headers'].update(task_headers)
            task_cookies = getattr(self.task, 'cookies', None)
            if task_cookies and isinstance(task_cookies, dict):
                ydl_opts['http_headers']['Cookie'] = '; '.join(f"{k}={v}" for k, v in task_cookies.items())
        if merge_fmt:
            ydl_opts['merge_output_format'] = merge_fmt

        try:
            speed_limit = int(self.settings.value('speed_limit', 0, type=int) or 0)
        except (ValueError, TypeError):
            speed_limit = 0
        if speed_limit > 0:
            ydl_opts['ratelimit'] = speed_limit

        # Ускорение скачивания: многопоточная загрузка фрагментов HLS/DASH потоков (Rezka, Lampa, Rutube, YouTube)
        concurrent_frags = self.settings.value('concurrent_fragments', 8, type=int)
        if concurrent_frags > 1:
            ydl_opts['concurrent_fragment_downloads'] = concurrent_frags

        # Оптимизация сети, сетевых буферов и устойчивость к обрывам
        ydl_opts['buffersize'] = 1024 * 1024  # 1 MB сетевой буфер
        ydl_opts['http_chunk_size'] = 10 * 1024 * 1024  # 10 MB чанки для потоков
        ydl_opts['socket_timeout'] = 30
        ydl_opts['extractor_retries'] = 1

        # Многопоточный FFmpeg для быстрой склейки
        ydl_opts['postprocessor_args'] = {
            'ffmpeg': ['-threads', '0']
        }

        use_cookies = self.settings.value('use_cookies', False, type=bool)
        if use_cookies:
            source_type = self.settings.value('cookie_source_type', 'file')
            if source_type == 'file':
                cookie_file = self.settings.value('cookies_path', '')
                if cookie_file and os.path.exists(cookie_file):
                    ydl_opts['cookiefile'] = cookie_file
            else:
                # ИЗОЛЯЦИЯ: Живые куки браузера запрашиваются строго для YouTube.
                # Для AnimeGO, Kodik, Rutube, TikTok, Lampa и прямых m3u8/mp4 потоков куки браузера не трогаются.
                is_yt = ('youtube.com' in self.task.url.lower() or 'youtu.be' in self.task.url.lower())
                if is_yt:
                    browser = self.settings.value('cookie_browser', self.settings.value('cookie_source', 'none'))
                    if browser and browser != 'none':
                        try:
                            from .browser_cookies import get_best_browser_cookiefile
                            live_file, count, b_name = get_best_browser_cookiefile(browser)
                            if live_file and count > 0:
                                ydl_opts['cookiefile'] = live_file
                        except Exception as e:
                            logger.warning(f"Ошибка загрузки куки: {e}")

        split_chapters = self.settings.value('split_chapters', False, type=bool) and not time_range
        embed_chapters = self.settings.value('embed_chapters', True, type=bool)

        if split_chapters:
            chapter_tpl = os.path.join(out_dir, '%(title).120B', '%(section_number)02d - %(section_title).120B.%(ext)s')
            ydl_opts['outtmpl'] = {
                'default': out_template,
                'chapter': chapter_tpl,
            }

        if self.settings.value('download_archive_enabled', False, type=bool) and not time_range:
            data_dir = get_data_dir()
            os.makedirs(data_dir, exist_ok=True)
            ydl_opts['download_archive'] = os.path.join(data_dir, 'archive.txt')

        # Metadata markers and extra chapter files are independent options.
        # yt-dlp enables chapter markers by default when adding metadata.
        metadata = next((pp for pp in ydl_opts['postprocessors'] if pp['key'] == 'FFmpegMetadata'), None)
        if metadata is not None:
            metadata['add_chapters'] = embed_chapters
        elif embed_chapters:
            ydl_opts['postprocessors'].append({
                'key': 'FFmpegMetadata',
                'add_chapters': True,
                'add_metadata': self.settings.value('embed_metadata', True, type=bool),
            })

        if split_chapters:
            ydl_opts['postprocessors'].append({
                'key': 'FFmpegSplitChapters',
                'force_keyframes': False,
            })

        if self.settings.value('sponsorblock_enabled', False, type=bool):
            sb_categories = ['sponsor', 'intro', 'outro', 'selfpromo', 'interaction']
            ydl_opts['postprocessors'].append({
                'key': 'SponsorBlock',
                'categories': sb_categories,
            })
            ydl_opts['postprocessors'].append({
                'key': 'ModifyChapters',
                'remove_sponsor_segments': sb_categories,
            })

        if self.settings.value('subtitles_enabled', False, type=bool):
            raw_langs = str(self.settings.value('subtitles_langs', 'ru, en') or 'ru, en')
            sub_langs = StreamResolverHelper.parse_subtitle_langs(raw_langs)
            sub_mode = str(self.settings.value('subtitles_mode', 'embed') or 'embed')
            sub_fmt = str(self.settings.value('subtitles_format', 'srt') or 'srt').lower()
            if sub_fmt not in ('srt', 'vtt', 'ass'):
                sub_fmt = 'srt'

            ydl_opts['writesubtitles'] = True
            ydl_opts['writeautomaticsub'] = False
            ydl_opts['subtitleslangs'] = sub_langs
            ydl_opts['subtitlesformat'] = f"{sub_fmt}/best"
            ydl_opts['ignoreerrors'] = 'only_download'  # Не обрывать загрузку видео при сбое дорожки субтитров

            if sub_mode in ('separate', 'both'):
                ydl_opts['postprocessors'].append({
                    'key': 'FFmpegSubtitlesConvertor',
                    'format': sub_fmt,
                })
            if sub_mode in ('embed', 'both'):
                ydl_opts['postprocessors'].append({
                    'key': 'FFmpegEmbedSubtitle',
                    'when': 'post_process',
                    'already_have_subtitle': (sub_mode == 'both'),
                })

        if not ydl_opts['postprocessors']:
            del ydl_opts['postprocessors']

        is_yt = ('youtube.com' in self.task.url or 'youtu.be' in self.task.url)
        needs_post_trim = False
        if time_range:
            start_s, end_s = time_range
            if is_yt:
                # YouTube CDN блокирует прямые сегментные запросы через внешний FFmpeg (HTTP 403 Forbidden).
                # Скачиваем видео штатным загрузчиком yt-dlp и мгновенно обрезаем локальным FFmpeg.
                needs_post_trim = True
            else:
                ydl_opts['download_ranges'] = yt_dlp.utils.download_range_func([], [(float(start_s), float(end_s))])
                ydl_opts['force_keyframes_at_cuts'] = True

        if fmt == 'bestaudio/best' and self.settings.value('embed_thumbnail', True, type=bool):
            ydl_opts['writethumbnail'] = True

        # === ЗАПУСК СКАЧИВАНИЯ ===
        if StreamResolverHelper.is_kodik_stream(self.task.url):
            self.task.url = StreamResolverHelper.clean_stream_url(self.task.url)

        u_clean = self.task.url.lower().split('?')[0]
        is_direct_stream = (StreamResolverHelper.is_kodik_stream(u_clean) or
                            u_clean.endswith(('.mp4', '.mkv', '.webm'))) and not time_range
        if is_direct_stream:
            if StreamResolverHelper.is_kodik_stream(self.task.url) and q_tag:
                self.task.url = StreamResolverHelper.replace_quality(self.task.url, q_tag)
            referer_url = StreamResolverHelper.get_stream_referer(self.task.url, default_referer=referer_url)
            logger.info(f"[VOD] Обнаружен прямой видеопоток: {self.task.url}. Запуск прямого быстрого скачивания...")
            try:
                self._download_direct_stream(save_path, out_template, referer_url)
                return
            except Exception as direct_err:
                logger.warning(f"[VOD] Прямое скачивание потока вызвало ошибку ({direct_err}), пробуем через yt-dlp...")

        # Подключение внешнего мультисегментного ускорителя aria2c (при наличии)
        aria2c_exe = get_aria2c_path()
        if aria2c_exe and self.settings.value('enable_aria2c', True, type=bool) and not time_range:
            logger.info(f"[VOD] Обнаружен ускоритель aria2c: {aria2c_exe}. Подключение мультисегментного загрузчика...")
            ydl_opts['external_downloader'] = aria2c_exe
            ydl_opts['external_downloader_args'] = {
                'aria2c': ['-x', '8', '-s', '8', '-k', '1M', '-j', '4']
            }

        ytdl_logger = _YtdlLogger(logger)
        ydl_opts['logger'] = ytdl_logger

        def _execute_download(opts):
            with yt_dlp.YoutubeDL(opts) as ydl:
                logger.info("[VOD] yt-dlp: Начинаем скачивание...")
                if self.task.is_stop_requested() or self._cancel_requested:
                    raise yt_dlp.utils.DownloadCancelled("Stopped")
                ret_code = ydl.download([self.task.url])
                logger.info(f"[VOD] yt-dlp: Завершено с кодом {ret_code}.")
                if ret_code != 0:
                    err_msg = ytdl_logger.last_error or f"yt-dlp завершился с кодом ошибки {ret_code}"
                    raise yt_dlp.utils.DownloadError(err_msg)

        try:
            try:
                _execute_download(ydl_opts)
            except yt_dlp.utils.DownloadError as exc:
                if 'requested format is not available' not in str(exc).lower():
                    raise
                ydl_opts['format'] = 'bestvideo+bestaudio/best'
                _execute_download(ydl_opts)
        except yt_dlp.utils.DownloadCancelled:
            raise
        except Exception as e:
            err_str = str(e).lower()
            if any(d in err_str for d in ('unable to download webpage', '10054', 'connectionreset', 'connection aborted')):
                if any(d in self.task.url.lower() for d in ('solodcdn', 'rooster.cloud2')) or self.task.url.lower().split('?')[0].endswith(('.mp4', '.mkv', '.webm', '.ts', '.mov', '.avi')):
                    if any(d in self.task.url for d in ('solodcdn', 'kodik')) and q_tag and q_tag.endswith('p'):
                        h_digits = q_tag[:-1]
                        if re.search(r'/\d{3,4}\.mp4', self.task.url):
                            self.task.url = re.sub(r'/\d{3,4}\.mp4', f'/{h_digits}.mp4', self.task.url)
                    logger.warning(f"Прямой поток Kodik/MP4 вызвал сброс соединения ({e}). Запуск прямого HTTP потока...")
                    self._download_direct_stream(save_path, out_template, referer_url)
                    return
            if 'download_ranges' in ydl_opts:
                logger.warning(f"Прямое скачивание отрезка не удалось ({e}). Скачиваем видео целиком и обрежем локально...")
                ydl_opts.pop('download_ranges', None)
                ydl_opts.pop('force_keyframes_at_cuts', None)
                needs_post_trim = True
                try:
                    _execute_download(ydl_opts)
                except Exception as range_retry_err:
                    e = range_retry_err
                    err_str = str(e).lower()
            if ('cookie' in err_str or 'dpapi' in err_str) and ('cookiesfrombrowser' in ydl_opts or 'cookiefile' in ydl_opts):
                logger.warning(f"Сбой из-за куки ({e}), повторяем скачивание без куки...")
                ydl_opts.pop('cookiesfrombrowser', None)
                ydl_opts.pop('cookiefile', None)
                try:
                    _execute_download(ydl_opts)
                except Exception as retry_err:
                    retry_err_str = str(retry_err).lower()
                    if ('subtitle' in retry_err_str or '429' in retry_err_str) and ('writesubtitles' in ydl_opts or 'writeautomaticsub' in ydl_opts):
                        logger.warning(f"Сбой субтитров в повторе ({retry_err}), завершаем скачивание видео без субтитров...")
                        ydl_opts.pop('writesubtitles', None)
                        ydl_opts.pop('writeautomaticsub', None)
                        ydl_opts.pop('subtitleslangs', None)
                        if 'postprocessors' in ydl_opts:
                            ydl_opts['postprocessors'] = [p for p in ydl_opts['postprocessors'] if p.get('key') != 'FFmpegEmbedSubtitle']
                            if not ydl_opts['postprocessors']:
                                del ydl_opts['postprocessors']
                        _execute_download(ydl_opts)
                    elif 'empty' in retry_err_str or 'fragment' in retry_err_str or '403' in retry_err_str:
                        logger.warning(f"Сбой фрагментов в повторе ({retry_err}), переключаемся на совместимый поток...")
                        ydl_opts['format'] = 'bestvideo[format_note!*=Premium][protocol^=http]+bestaudio[protocol^=http]/bestvideo[format_note!*=Premium]+bestaudio/best[format_note!*=Premium]/best/worst'
                        _execute_download(ydl_opts)
                    else:
                        raise retry_err
            elif ('subtitle' in err_str or '429' in err_str) and ('writesubtitles' in ydl_opts or 'writeautomaticsub' in ydl_opts):
                logger.warning(f"Сбой скачивания субтитров ({e}), повторяем скачивание видео без субтитров...")
                ydl_opts.pop('writesubtitles', None)
                ydl_opts.pop('writeautomaticsub', None)
                ydl_opts.pop('subtitleslangs', None)
                if 'postprocessors' in ydl_opts:
                    ydl_opts['postprocessors'] = [p for p in ydl_opts['postprocessors'] if p.get('key') != 'FFmpegEmbedSubtitle']
                    if not ydl_opts['postprocessors']:
                        del ydl_opts['postprocessors']
                try:
                    _execute_download(ydl_opts)
                except Exception as sub_retry_err:
                    sub_retry_str = str(sub_retry_err).lower()
                    if 'empty' in sub_retry_str or 'fragment' in sub_retry_str or '403' in sub_retry_str:
                        logger.warning(f"Сбой фрагментов ({sub_retry_err}), переключаемся на совместимый поток...")
                        ydl_opts['format'] = 'bestvideo[format_note!*=Premium][protocol^=http]+bestaudio[protocol^=http]/bestvideo[format_note!*=Premium]+bestaudio/best[format_note!*=Premium]/best/worst'
                        _execute_download(ydl_opts)
                    else:
                        raise
            elif 'empty' in err_str or 'fragment' in err_str or '403' in err_str:
                logger.warning(f"Сбой фрагментов/потока ({e}). Пробуем скачать совместимый формат без m3u8/premium...")
                ydl_opts['format'] = 'bestvideo[format_note!*=Premium][protocol^=http]+bestaudio[protocol^=http]/bestvideo[format_note!*=Premium]+bestaudio/best[format_note!*=Premium]/best/worst'
                try:
                    _execute_download(ydl_opts)
                except Exception as stream_err:
                    stream_err_str = str(stream_err).lower()
                    # Если прямой DASH поток заблокирован, пробуем прогрессивный поток (например, format 18/22)
                    if '403' in stream_err_str or 'empty' in stream_err_str:
                        logger.info("Попытка загрузки через прогрессивный поток best/worst...")
                        ydl_opts['format'] = 'best/worst'
                        try:
                            _execute_download(ydl_opts)
                        except Exception as prog_err:
                            prog_err_str = str(prog_err).lower()
                            # Если YouTube блокирует 403 даже прогрессивный поток без куки, пробуем резервные куки браузера
                            if is_yt and ('403' in prog_err_str or 'sign in' in prog_err_str or 'empty' in prog_err_str) and not ydl_opts.get('cookiefile'):
                                rescued = False
                                try:
                                    from .browser_cookies import get_best_browser_cookiefile
                                    for b in ('edge', 'chrome', 'yandex', 'firefox', 'brave', 'opera'):
                                        live_file, count, b_name = get_best_browser_cookiefile(b)
                                        if live_file and count > 0:
                                            logger.info(f"YouTube заблокировал анонимный доступ (403). Автоматически подключаем cookies из {b_name}...")
                                            ydl_opts['cookiefile'] = live_file
                                            ydl_opts['format'] = fmt
                                            _execute_download(ydl_opts)
                                            rescued = True
                                            break
                                except Exception as rescue_err:
                                    logger.warning(f"Авто-восстановление через cookies не удалось: {rescue_err}")
                                if not rescued:
                                    raise yt_dlp.utils.DownloadError(
                                        "YouTube заблокировал анонимное скачивание (HTTP 403). Для этого видео требуются cookies (включите в Настройках)."
                                    ) from prog_err
                            else:
                                raise prog_err
                    else:
                        raise
            else:
                raise

        # Only accept the path reported by this worker. A neighbouring file may
        # belong to another download even if its name and timestamp match.
        final_file = None if ytdl_logger.skipped_archive else self._last_downloaded_filename

        if needs_post_trim and time_range and final_file and os.path.exists(final_file):
            final_file = self._trim_media_file(final_file, time_range[0], time_range[1])
            self._last_downloaded_filename = final_file

        if is_audio and final_file and os.path.exists(final_file) and not final_file.lower().endswith(('.mp3', '.m4a', '.aac', '.flac', '.wav', '.ogg')):
            logger.info(f"[VOD] Пост-извлечение MP3 звука из видео: {final_file}")
            final_file = self._extract_mp3(final_file)

        if final_file and os.path.exists(final_file) and os.path.getsize(final_file) > 1024:
            if not is_audio:
                final_file = self._apply_video_height(final_file)
                self._last_downloaded_filename = final_file
            base_fname = os.path.splitext(os.path.basename(final_file))[0]
            if getattr(self.task, 'custom_title', None):
                self.task.title = self.task.custom_title
            elif not getattr(self.task, 'title', None) or self.task.title in ("...", ""):
                self.task.title = base_fname
            actual_size = os.path.getsize(final_file)
            self.task.set_file_size(actual_size, force=True)
            self.task.info_updated.emit()
            logger.info(f"[VOD] Найден финальный файл: {final_file} ({actual_size} байт)")
            self.task.update_progress(100, "Скачано")
            self.task.set_completed(final_file)
        elif ytdl_logger.skipped_archive:
            logger.info(f"[VOD] Пропущено по download_archive (уже скачано ранее): {self.task.url}")
            self.task.set_completed(None)
            self.task.update_progress(100, "Пропущено (уже в архиве)")
        else:
            raise Exception("Сбой скачивания: Файл пуст или yt-dlp не смог обработать поток.")

    @staticmethod
    def _direct_output_path(template, url, content_type):
        containers = {
            "video/mp4": ".mp4", "video/webm": ".webm", "video/x-matroska": ".mkv",
            "video/quicktime": ".mov", "video/x-msvideo": ".avi", "video/mp2t": ".ts",
        }
        mime = (content_type or "").partition(";")[0].strip().lower()
        suffix = os.path.splitext(urlparse(url).path)[1].lower()
        stem = template.removesuffix(".%(ext)s")
        base, existing = os.path.splitext(stem)
        if existing.lower() in containers.values():
            stem = base
        else:
            existing = ""
        fallback = suffix if suffix in containers.values() else existing or ".mp4"
        return stem + containers.get(mime, fallback)

    def _download_direct_stream(self, _save_path, out_template, referer_url):
        self.task.is_stream_mode = False
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': '*/*',
            'Referer': referer_url,
            'Origin': referer_url.rstrip('/')
        }
        from requests.adapters import HTTPAdapter
        session = requests.Session()
        session.trust_env = False
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        task_cookies = getattr(self.task, 'cookies', None)
        if task_cookies and isinstance(task_cookies, dict):
            session.cookies.update(task_cookies)
        task_headers = getattr(self.task, 'http_headers', None)
        if task_headers and isinstance(task_headers, dict):
            headers.update(task_headers)

        # 1. Проверяем URL и при необходимости выполняем каскадный fallback при 404
        r = _request_with_tls_fallback(session, 'GET', self.task.url, headers=headers, stream=True, timeout=15)
        if r.status_code == 404 and any(d in self.task.url for d in ('solodcdn', 'kodik')):
            for fallback_h in ['720', '480', '360']:
                if f'/{fallback_h}.mp4' not in self.task.url:
                    fb_url = re.sub(r'/\d{1,4}\.mp4', f'/{fallback_h}.mp4', self.task.url)
                    logger.info(f"[Kodik] Пробуем доступное качество {fallback_h}p вместо 404: {fb_url}")
                    r_fb = _request_with_tls_fallback(session, 'GET', fb_url, headers=headers, stream=True, timeout=15)
                    if r_fb.status_code in (200, 206):
                        self.task.url = fb_url
                        if not getattr(self.task, 'audio_only', False):
                            self.task.quality_badge = f"{fallback_h}p"
                        r = r_fb
                        break

        r.raise_for_status()

        # These downloads copy bytes directly, without remuxing.
        target_path = self._direct_output_path(out_template, self.task.url, r.headers.get("Content-Type"))
        part_path = target_path + ".part"

        cl = r.headers.get('Content-Length')
        total_bytes = int(cl) if cl and cl.isdigit() else 0
        accepts_range = r.headers.get('Accept-Ranges', '').lower() == 'bytes' or r.status_code == 206
        r.close()

        if total_bytes > 0:
            self.task.set_file_size(total_bytes)

        try:
            speed_limit = int(self.settings.value('speed_limit', 0, type=int) or 0)
        except (ValueError, TypeError):
            speed_limit = 0
        multipart_success = False
        try:
            max_cfg_threads = int(self.settings.value('max_chunk_threads', 4, type=int) or 4)
        except (ValueError, TypeError):
            max_cfg_threads = 4
        num_chunks = StreamResolverHelper.calculate_chunk_count(total_bytes, max_configured_threads=max_cfg_threads)

        # 2. Многопоточная параллельная загрузка при поддержке Range и размере > 3 МБ
        if total_bytes >= 3 * 1024 * 1024 and num_chunks > 1 and (accepts_range or any(d in self.task.url for d in ('solodcdn', 'kodik', 'orion'))):
            logger.info(f"[DirectStream] Запуск многопоточного скачивания ({num_chunks} потоков) для {total_bytes} байт...")
            thread_speed_limit = (speed_limit // num_chunks) if speed_limit > 0 else 0
            chunk_size = total_bytes // num_chunks
            chunk_ranges = []
            for i in range(num_chunks):
                start = i * chunk_size
                end = (i + 1) * chunk_size - 1 if i < num_chunks - 1 else total_bytes - 1
                chunk_ranges.append((start, end))

            chunk_downloaded = [0] * num_chunks
            for i, (s, e) in enumerate(chunk_ranges):
                c_path = f"{part_path}.part{i}"
                if os.path.exists(c_path):
                    chunk_downloaded[i] = min(os.path.getsize(c_path), e - s + 1)

            cookie_header = "; ".join(f"{k}={v}" for k, v in session.cookies.get_dict().items())

            def _download_single_chunk(idx, start_byte, end_byte):
                chunk_file = f"{part_path}.part{idx}"
                existing_len = os.path.getsize(chunk_file) if os.path.exists(chunk_file) else 0
                target_len = end_byte - start_byte + 1
                if existing_len >= target_len:
                    chunk_downloaded[idx] = target_len
                    return True

                for attempt in range(1, 4):
                    if self._cancel_requested or self.task.is_stop_requested():
                        return False
                    try:
                        req_start = start_byte + existing_len
                        req_end = end_byte
                        c_headers = dict(headers)
                        c_headers['Range'] = f'bytes={req_start}-{req_end}'
                        if cookie_header and 'Cookie' not in c_headers:
                            c_headers['Cookie'] = cookie_header
                        with _request_with_tls_fallback(session, 'GET', self.task.url, headers=c_headers, stream=True, timeout=15) as resp:
                            if resp.status_code not in (200, 206):
                                raise Exception(f"HTTP {resp.status_code}")
                            mode = 'ab' if existing_len > 0 else 'wb'
                            with open(chunk_file, mode) as cf:
                                for chunk in resp.iter_content(chunk_size=128 * 1024):
                                    if self._cancel_requested or self.task.is_stop_requested():
                                        return False
                                    if not chunk:
                                        continue
                                    chunk_t0 = time.time()
                                    cf.write(chunk)
                                    chunk_downloaded[idx] += len(chunk)
                                    existing_len += len(chunk)

                                    if thread_speed_limit > 0:
                                        min_sec = len(chunk) / thread_speed_limit
                                        el = time.time() - chunk_t0
                                        if el < min_sec:
                                            time.sleep(min_sec - el)

                            if os.path.getsize(chunk_file) >= target_len:
                                return True
                    except Exception as c_err:
                        logger.warning(f"[DirectStream] Поток {idx+1}/{num_chunks}: ошибка попытки {attempt}/3 ({c_err})")
                        time.sleep(1.0)
                        existing_len = os.path.getsize(chunk_file) if os.path.exists(chunk_file) else 0

                return False

            try:
                with concurrent_futures.ThreadPoolExecutor(max_workers=num_chunks) as executor:
                    futures = [
                        executor.submit(_download_single_chunk, i, s, e)
                        for i, (s, e) in enumerate(chunk_ranges)
                    ]

                    start_t = time.time()
                    last_update_t = start_t
                    last_downloaded = sum(chunk_downloaded)
                    speed_smooth = 0.0

                    while not all(f.done() for f in futures):
                        if self._cancel_requested or self.task.is_stop_requested():
                            self.task.set_status(self.task.Status.STOPPED)
                            return

                        time.sleep(0.3)
                        now = time.time()
                        cur_downloaded = sum(chunk_downloaded)

                        if now - last_update_t >= 0.5:
                            elapsed = now - last_update_t
                            bytes_diff = cur_downloaded - last_downloaded
                            inst_speed = bytes_diff / elapsed if elapsed > 0 else 0
                            speed_smooth = 0.8 * speed_smooth + 0.2 * inst_speed if speed_smooth > 0 else inst_speed
                            last_update_t = now
                            last_downloaded = cur_downloaded

                            pct = int((cur_downloaded / total_bytes) * 100) if total_bytes > 0 else 50
                            speed_str = ""
                            if speed_smooth > 0:
                                b = float(speed_smooth)
                                for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
                                    if b < 1024.0:
                                        speed_str = f"{b:.1f} {unit}"
                                        break
                                    b /= 1024.0
                            self.task.update_progress(pct, f"Скачивание ({num_chunks} потоков)... {speed_str}".strip())

                    results = [f.result() for f in futures]
                    if all(results):
                        with open(part_path, 'wb') as fout:
                            for i in range(num_chunks):
                                c_p = f"{part_path}.part{i}"
                                with open(c_p, 'rb') as fin:
                                    shutil.copyfileobj(fin, fout, length=1024 * 1024)
                                try:
                                    os.remove(c_p)
                                except OSError:
                                    pass
                        multipart_success = True
            except Exception as mp_err:
                logger.warning(f"[DirectStream] Ошибка многопоточной загрузки: {mp_err}")

        # 3. Безопасный Fallback на однопоточный режим при сбое или отсутствии Range
        if not multipart_success:
            if self._cancel_requested or self.task.is_stop_requested():
                self.task.set_status(self.task.Status.STOPPED)
                return

            logger.info("[DirectStream] Переключение на стандартный однопоточный режим загрузки...")
            for i in range(num_chunks):
                c_p = f"{part_path}.part{i}"
                if os.path.exists(c_p):
                    try:
                        os.remove(c_p)
                    except OSError:
                        pass

            existing_bytes = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            headers_single = dict(headers)
            if existing_bytes > 0:
                headers_single['Range'] = f'bytes={existing_bytes}-'

            r = _request_with_tls_fallback(session, 'GET', self.task.url, headers=headers_single, stream=True, timeout=15)
            if r.status_code not in (200, 206):
                headers_single.pop('Range', None)
                existing_bytes = 0
                r = _request_with_tls_fallback(session, 'GET', self.task.url, headers=headers_single, stream=True, timeout=15)
            r.raise_for_status()

            mode = 'ab' if existing_bytes > 0 else 'wb'
            downloaded = existing_bytes
            start_t = time.time()
            last_update_t = start_t
            last_downloaded = downloaded
            speed_smooth = 0.0

            with open(part_path, mode) as f:
                for chunk in r.iter_content(chunk_size=512 * 1024):
                    if self._cancel_requested or self.task.is_stop_requested():
                        r.close()
                        self.task.set_status(self.task.Status.STOPPED)
                        return
                    if not chunk:
                        continue
                    chunk_t0 = time.time()
                    f.write(chunk)
                    downloaded += len(chunk)

                    if speed_limit > 0:
                        min_sec = len(chunk) / speed_limit
                        el = time.time() - chunk_t0
                        if el < min_sec:
                            time.sleep(min_sec - el)

                    now = time.time()
                    if now - last_update_t >= 0.5:
                        elapsed = now - last_update_t
                        bytes_diff = downloaded - last_downloaded
                        inst_speed = bytes_diff / elapsed if elapsed > 0 else 0
                        speed_smooth = 0.8 * speed_smooth + 0.2 * inst_speed if speed_smooth > 0 else inst_speed
                        last_update_t = now
                        last_downloaded = downloaded

                        pct = int((downloaded / total_bytes) * 100) if total_bytes > 0 else 50
                        speed_str = ""
                        if speed_smooth > 0:
                            b = float(speed_smooth)
                            for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
                                if b < 1024.0:
                                    speed_str = f"{b:.1f} {unit}"
                                    break
                                b /= 1024.0
                        self.task.update_progress(pct, f"Скачивание... {speed_str}".strip())
            r.close()

        os.replace(part_path, target_path)

        is_audio_mode = getattr(self.task, 'audio_only', False) or getattr(self.task, 'quality_override', '') in ('audio_only', 'audio_mp3') or getattr(self.task, 'quality_badge', '') in ('MP3', 'AUDIO')
        if is_audio_mode and os.path.exists(target_path) and not target_path.lower().endswith(('.mp3', '.m4a', '.aac', '.flac', '.wav', '.ogg')):
            target_path = self._extract_mp3(target_path)

        if os.path.exists(target_path) and os.path.getsize(target_path) > 1024:
            if not is_audio_mode:
                target_path = self._apply_video_height(target_path)
            base_fname = os.path.splitext(os.path.basename(target_path))[0]
            if getattr(self.task, 'custom_title', None):
                self.task.title = self.task.custom_title
            elif not getattr(self.task, 'title', None) or self.task.title in ("...", ""):
                self.task.title = base_fname
            actual_size = os.path.getsize(target_path)
            self.task.set_file_size(actual_size, force=True)
            self.task.info_updated.emit()
            logger.info(f"[VOD] Прямой поток успешно сохранен: {target_path} ({actual_size} байт)")
            self.task.update_progress(100, "Скачано")
            self.task.set_completed(target_path)
        else:
            raise Exception("Сбой прямого скачивания: Файл пуст или не был сохранен.")

    def _trim_media_file(self, file_path, start_s, end_s):
        logger.info(f"[VOD] Локальная обрезка отрезка {start_s}s - {end_s}s для файла: {file_path}")
        self.task.update_progress(99, "Обрезка отрезка...")
        try:
            self.signals.progress.emit(99, "Обрезка отрезка...")
        except Exception:
            pass
        args = [self.ffmpeg_path, '-y', '-ss', str(float(start_s)),
                '-to', str(float(end_s)), '-i', file_path]
        try:
            run_ffmpeg([*args, '-c', 'copy', '-avoid_negative_ts', 'make_zero', file_path],
                       file_path, timeout=60)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            logger.warning("Stream copy failed, retrying with encoding: %s", exc)
            run_ffmpeg([*args, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22',
                        '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', file_path],
                       file_path, timeout=180)
        return file_path

    def _run_twitch_stream(self, save_path):
        self.task.is_stream_mode = True
        self._start_time = time.time()

        try:
            free_space = shutil.disk_usage(save_path).free
            if free_space < 100 * 1024 * 1024:
                raise OSError(f"Недостаточно свободного места на диске ({free_space // (1024*1024)} МБ доступно)")
        except OSError as e:
            if "Недостаточно свободного места" in str(e):
                raise
            logger.warning(f"Не удалось проверить свободное место на диске: {e}")

        fmt, merge_fmt, extra_pps = self._resolve_format_and_pps()
        ydl_opts = {
            'quiet': True,
            'noprogress': True,
            'format': fmt or 'best',
            'color': 'never',
        }
        use_cookies = self.settings.value('use_cookies', False, type=bool)
        if use_cookies:
            source_type = self.settings.value('cookie_source_type', 'file')
            if source_type == 'file':
                cookie_file = self.settings.value('cookies_path', '')
                if cookie_file and os.path.exists(cookie_file):
                    ydl_opts['cookiefile'] = cookie_file
            else:
                # ИЗОЛЯЦИЯ: Живые куки браузера запрашиваются строго для YouTube.
                # Для AnimeGO, Kodik, Rutube, TikTok, Lampa и прямых m3u8/mp4 потоков куки браузера не трогаются.
                is_yt = ('youtube.com' in self.task.url.lower() or 'youtu.be' in self.task.url.lower())
                if is_yt:
                    browser = self.settings.value('cookie_browser', self.settings.value('cookie_source', 'none'))
                    if browser and browser != 'none':
                        try:
                            from .browser_cookies import get_best_browser_cookiefile
                            live_file, count, b_name = get_best_browser_cookiefile(browser)
                            if live_file and count > 0:
                                ydl_opts['cookiefile'] = live_file
                        except Exception as e:
                            logger.warning(f"Ошибка загрузки куки: {e}")

        logger.info("[TWITCH] Получаем прямую ссылку на поток (БЕЗ скачивания)...")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(self.task.url, download=False)
        except Exception as e:
            err_str = str(e).lower()
            if ('cookie' in err_str or 'dpapi' in err_str) and ('cookiesfrombrowser' in ydl_opts or 'cookiefile' in ydl_opts):
                logger.warning(f"[TWITCH] Сбой из-за куки ({e}), повторяем без куки...")
                ydl_opts.pop('cookiesfrombrowser', None)
                ydl_opts.pop('cookiefile', None)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(self.task.url, download=False)
            else:
                raise
        if not info or not info.get('url'):
            raise RuntimeError(self.translator.translate('live_unavailable'))
        self._record_live(save_path, info['url'], info.get('title') or 'twitch_stream')

    def _record_live(self, save_path, stream_url, title):
        """Record HLS until EOF or user stop. Only publish a finalized MP4."""
        self.task.is_stream_mode = True
        self.task.recording_failed = False
        if self.task.is_stop_requested():
            self.task.set_status(self.task.Status.STOPPED)
            return
        self.task.title = self.task.custom_title or title or 'live'
        template = self.settings.value('filename_template', '') or '{title} [{quality}]'
        quality = (self.task.quality_badge or self.task.custom_quality or '').replace(' ▾', '').strip()
        base = StreamResolverHelper.resolve_output_template(
            save_path=save_path, template=template, task=self.task, quality_tag=quality,
            is_ytdlp=False, create_dirs=True,
        )
        final = base + '.mp4'
        self._output_template = base + '.%(ext)s'
        self._range_suffix = ''
        fd, capture = tempfile.mkstemp(dir=os.path.dirname(base), prefix='umd-live-', suffix='.ts')
        os.close(fd)
        process = None
        stopped = False
        try:
            process = subprocess.Popen(
                [self.ffmpeg_path, '-y', '-rw_timeout', '15000000', '-i', stream_url,
                 '-map', '0:v:0?', '-map', '0:a:0?', '-c', 'copy', '-flush_packets', '1', capture],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self._monitor_running = True
            threading.Thread(target=self._monitor_progress_twitch, args=(capture,), daemon=True).start()
            while process.poll() is None:
                if self._cancel_requested or self.task.is_stop_requested():
                    stopped = True
                    try:
                        process.communicate(input=b'q\n', timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                    break
                time.sleep(0.15)
            self._monitor_running = False
            if self.task.is_removed or (stopped and not os.path.getsize(capture)):
                self.task.set_status(self.task.Status.STOPPED)
                return
            if (process.returncode and not stopped) or not os.path.getsize(capture):
                raise RuntimeError(self.translator.translate('live_capture_failed'))
            self.task.set_status(self.task.Status.PROCESSING)
            self.task.update_progress(98, self.translator.translate('live_finalizing'))
            run_ffmpeg([self.ffmpeg_path, '-y', '-i', capture, '-c', 'copy', final], final,
                       should_publish=lambda: not self.task.is_removed)
            if self.task.is_removed:
                self.task.set_status(self.task.Status.STOPPED)
                return
            final = self._apply_video_height(final)
            self.task.info_updated.emit()
            self.task.set_completed(final)
        except Exception:
            self.task.recording_failed = True
            if os.path.isfile(capture) and os.path.getsize(capture):
                logger.warning("Live capture preserved at %s", capture)
            raise
        finally:
            self._monitor_running = False
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                if process.stdin is not None:
                    process.stdin.close()
            # Keep nonempty captures for recovery when remuxing failed.
            if self.task.is_removed or not self.task.recording_failed or not os.path.getsize(capture):
                try:
                    os.remove(capture)
                except OSError as exc:
                    logger.warning("Cannot remove temporary recording: %s", exc)
