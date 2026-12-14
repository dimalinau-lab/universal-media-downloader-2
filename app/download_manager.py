import os
import json
import base64
import logging
import re
import time
import subprocess
from urllib.parse import urlparse

from PyQt6.QtCore import QObject, pyqtSignal, QRunnable, QTimer
from PyQt6.QtWidgets import QMessageBox

import threading
from .threads import (
    InfoWorker,
    DownloadWorker,
    ThumbnailWorker,
    UniversalSnifferWorker,
    SettingsSnapshot,
    _LazyModule,
    _request_with_tls_fallback,
)
from .path_manager import get_data_dir, get_downloads_dir
from .media_output import url_height
from .queue_store import (
    check_disk_space_for_task,
    is_retryable_download_error,
    load_queue_file,
    save_queue_file,
)

requests = _LazyModule('requests')
from .download_task import (
    DownloadTask,
    estimate_task_filesize,
    extract_task_heights,
    format_height_label,
    resolve_nearest_height,
)
from .extractors import find_extractor_for_url
from .stream_helper import StreamResolverHelper

logger = logging.getLogger(__name__)

BROWSER_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'


def purge_profile_proxies(profile_dir: str):
    """
    Проверяет и очищает конфигурацию профиля браузера от ранее сохраненных прокси-расширений
    и настроек прокси, чтобы предотвратить появление ERR_SOCKS_CONNECTION_FAILED.
    """
    if not profile_dir or not os.path.isdir(profile_dir):
        return
    import json
    for pref_filename in ['Secure Preferences', 'Preferences']:
        pref_path = os.path.join(profile_dir, 'Default', pref_filename)
        if not os.path.isfile(pref_path):
            continue
        try:
            with open(pref_path, 'r', encoding='utf-8', errors='ignore') as f:
                data = json.load(f)
            modified = False
            exts = data.get('extensions', {}).get('settings', {})
            if isinstance(exts, dict):
                to_delete = []
                for ext_id, ext_info in exts.items():
                    info_str = json.dumps(ext_info)
                    if 'socks' in info_str.lower() or 'proxy' in info_str.lower():
                        to_delete.append(ext_id)
                for ext_id in to_delete:
                    del exts[ext_id]
                    modified = True
                    logger.info(f"Удалено устаревшее прокси-расширение '{ext_id}' из {pref_filename}")
            if modified:
                with open(pref_path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2)
        except Exception as e:
            logger.debug(f"Не удалось проверить/очистить {pref_filename}: {e}")


def configure_selenium_direct(options):
    """
    Принудительно настраивает прямой режим соединения для Selenium Edge / Chrome без использования прокси.
    """
    options.add_argument('--disable-extensions')
    options.add_argument('--no-proxy-server')
    options.add_argument('--proxy-server=direct://')
    options.add_argument('--proxy-bypass-list=*')


def create_browser_driver(headless: bool = True, user_agent: str = BROWSER_USER_AGENT, use_profile: bool = True):
    """
    Создает экземпляр WebDriver с интеллектуальным fallback:
    1. Microsoft Edge (с профилем или без)
    2. Google Chrome (с профилем или без)
    """
    from .path_manager import get_browser_profile_dir
    profile_dir = get_browser_profile_dir()
    if use_profile:
        try:
            os.makedirs(profile_dir, exist_ok=True)
            purge_profile_proxies(profile_dir)
        except Exception as e:
            logger.warning(f"Не удалось подготовить папку browser_profile: {e}")

    from selenium import webdriver
    from selenium.webdriver.edge.service import Service as EdgeService
    from selenium.webdriver.edge.options import Options as EdgeOptions
    from selenium.webdriver.chrome.service import Service as ChromeService
    from selenium.webdriver.chrome.options import Options as ChromeOptions

    # 1. Попытка запустить Microsoft Edge
    try:
        edge_service = EdgeService()
        edge_service.creation_flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

        edge_options = EdgeOptions()
        if headless:
            edge_options.add_argument('--headless=new')
        edge_options.add_argument('--disable-gpu')
        edge_options.add_argument('--log-level=3')
        edge_options.add_argument(f'user-agent={user_agent}')
        configure_selenium_direct(edge_options)
        if use_profile:
            edge_options.add_argument(f"user-data-dir={profile_dir}")

        try:
            driver = webdriver.Edge(service=edge_service, options=edge_options)
            logger.info("[Browser] Успешно запущен Microsoft Edge WebDriver")
            return driver
        except Exception as edge_profile_err:
            if use_profile:
                logger.warning(f"[Browser] Сбой запуска Edge с профилем ({edge_profile_err}). Пробуем без профиля...")
                edge_options_np = EdgeOptions()
                if headless:
                    edge_options_np.add_argument('--headless=new')
                edge_options_np.add_argument('--disable-gpu')
                edge_options_np.add_argument('--log-level=3')
                edge_options_np.add_argument(f'user-agent={user_agent}')
                configure_selenium_direct(edge_options_np)
                driver = webdriver.Edge(service=edge_service, options=edge_options_np)
                logger.info("[Browser] Успешно запущен Microsoft Edge (без профиля)")
                return driver
            raise edge_profile_err
    except Exception as edge_err:
        logger.warning(f"[Browser] Microsoft Edge недоступен ({edge_err}). Пробуем Google Chrome...")

    # 2. Попытка запустить Google Chrome
    try:
        chrome_service = ChromeService()
        chrome_service.creation_flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

        chrome_options = ChromeOptions()
        if headless:
            chrome_options.add_argument('--headless=new')
        chrome_options.add_argument('--disable-gpu')
        chrome_options.add_argument('--log-level=3')
        chrome_options.add_argument(f'user-agent={user_agent}')
        configure_selenium_direct(chrome_options)
        if use_profile:
            chrome_options.add_argument(f"user-data-dir={profile_dir}")

        try:
            driver = webdriver.Chrome(service=chrome_service, options=chrome_options)
            logger.info("[Browser] Успешно запущен Google Chrome WebDriver")
            return driver
        except Exception as chrome_profile_err:
            if use_profile:
                logger.warning(f"[Browser] Сбой запуска Chrome с профилем ({chrome_profile_err}). Пробуем без профиля...")
                chrome_options_np = ChromeOptions()
                if headless:
                    chrome_options_np.add_argument('--headless=new')
                chrome_options_np.add_argument('--disable-gpu')
                chrome_options_np.add_argument('--log-level=3')
                chrome_options_np.add_argument(f'user-agent={user_agent}')
                configure_selenium_direct(chrome_options_np)
                driver = webdriver.Chrome(service=chrome_service, options=chrome_options_np)
                logger.info("[Browser] Успешно запущен Google Chrome (без профиля)")
                return driver
            raise chrome_profile_err
    except Exception as chrome_err:
        logger.error(f"[Browser] Google Chrome также недоступен: {chrome_err}")

    raise RuntimeError(
        "Не удалось инициализировать браузер для обхода защиты сайта.\n"
        "Убедитесь, что в системе установлен Microsoft Edge или Google Chrome."
    )


def try_direct_http_fetch(url: str, timeout: int = 8):
    """
    Быстрая попытка получить страницу кинотеатра напрямую через HTTP без запуска браузера.
    Если защита Cloudflare не блокирует прямой доступ, данные будут получены за 0.5-1 секунды.
    """
    try:
        session = requests.Session()
        session.trust_env = False
        headers = {
            'User-Agent': BROWSER_USER_AGENT,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
            'Accept-Language': 'ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7',
            'Sec-Ch-Ua': '"Chromium";v="130", "Not?A_Brand";v="99"',
            'Sec-Ch-Ua-Mobile': '?0',
            'Sec-Ch-Ua-Platform': '"Windows"',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-User': '?1',
            'Upgrade-Insecure-Requests': '1',
        }
        resp = session.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200:
            html = resp.text
            if ('translators-list' in html or 'ctrl_favs' in html or 'b-post__title' in html or 'post_id' in html) and len(html) > 1000:
                cookies = [{'name': c.name, 'value': c.value} for c in session.cookies]
                favs_m = re.search(r'id=["\']ctrl_favs["\'][^>]*value=["\']([^"\']+)["\']', html) or \
                         re.search(r'value=["\']([^"\']+)["\'][^>]*id=["\']ctrl_favs["\']', html)
                favs = favs_m.group(1) if favs_m else ""
                logger.info(f"[KinoPub] Успешный прямой HTTP запрос к {url} ({len(html)} байт, favs: {'есть' if favs else 'нет'})")
                return html, cookies, favs
    except Exception as e:
        logger.debug(f"[KinoPub] Прямой HTTP запрос не удался ({e}), переход к запуску браузера...")
    return None, None, None




AD_AND_SPAM_PATTERNS = [
    r'adfox\.',
    r'adriver\.',
    r'an\.yandex\.',
    r'mc\.yandex\.',
    r'doubleclick\.',
    r'googlesyndication\.',
    r'google-analytics\.',
    r'mail\.ru',
    r'top100\.',
    r'1xbet\.',
    r'melbet\.',
    r'fonbet\.',
    r'vavada\.',
    r'casino',
    r'pin-up\.',
    r'betwinner\.',
    r'mostbet\.',
    r'popunder',
    r'clickunder',
    r'teaser',
    r'banner',
    r'prem\.svg',
    r'pjs-prem',
    r'promo_30s',
    r'qr_promo',
    r'advert',
    r'tracker',
    r'pixel',
    r'counter',
    r'beacon',
]

NON_VIDEO_EXTENSIONS = (
    '.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico',
    '.css', '.js', '.json', '.html', '.php', '.txt', '.xml'
)

TRASH_TOKENS = [
    "//_//", "#@#", "@#@", "!#!", "$$$", "$$", "&&&", "|||",
    "^^", "%%", "@@", "##", "_//_", "--", "==", "__"
]


def extract_raw_stream_from_json(res_json) -> tuple[str, str]:
    """
    Безопасно извлекает строку со ссылками или ошибку из ответа сервера.
    Гарантирует отсутствие крашей на 'bool' object has no attribute 'replace' или None.
    """
    if not isinstance(res_json, dict):
        return "", f"Ответ сервера не является JSON-объектом ({type(res_json).__name__})"

    if res_json.get('success') is False or res_json.get('status') == 'error':
        msg = res_json.get('message') or res_json.get('error') or "Сервер сообщил: success=false"
        return "", str(msg)

    for key in ('url', 'stream', 'streams', 'link', 'links', 'file', 'video', 'playlist'):
        val = res_json.get(key)
        if isinstance(val, str) and val.strip():
            return val.replace(r'\/', '/').strip(), ""
        elif isinstance(val, (list, dict)):
            try:
                return json.dumps(val), ""
            except Exception:
                pass

    if res_json.get('url') is False:
        msg = res_json.get('message') or "Сервер не предоставил ссылку на видео (url: false, возможно видео изъято или заблокировано)."
        return "", str(msg)

    msg = res_json.get('message') or "В ответе сервера отсутствует ссылка на видеопоток."
    return "", str(msg)


def decode_obfuscated_stream(raw: str) -> str:
    """
    Расшифровывает мусорные токены и base64-обфускацию PlayerJS / HDRezka.
    """
    if not isinstance(raw, str) or not raw:
        return ""

    raw = raw.strip()
    if re.search(r'\[\d+p?[^\]]*\]https?://', raw):
        return raw

    cleaned = raw
    if cleaned.startswith(("#h", "#0", "#1", "#2", "#3", "#")):
        cleaned = re.sub(r'^#[a-zA-Z0-9]?', '', cleaned)

    for token in TRASH_TOKENS:
        cleaned = cleaned.replace(token, "")

    cleaned = cleaned.strip()
    try:
        rem = len(cleaned) % 4
        if rem:
            cleaned += '=' * (4 - rem)
        decoded = base64.b64decode(cleaned).decode('utf-8', errors='ignore')
        if "http" in decoded or "[" in decoded:
            logger.info("[StreamDecoder] Успешно расшифрован обфусцированный поток (base64/trash).")
            return decoded
    except Exception:
        pass

    return raw


def clean_stream_url(stream_url: str) -> str:
    """
    Очищает ссылку потока от HLS сегментов, параметров плеера PlayerJS и мусорных суффиксов.
    """
    return StreamResolverHelper.clean_stream_url(stream_url)


def score_stream_url(url: str, tag: str = "") -> tuple[float, str]:
    """
    Анализирует пригодность ссылки и фильтрует спам, рекламу и фейковые ссылки.
    Возвращает (score, reason). Если score <= 0, ссылка отбрасывается как спам.
    """
    if not url or not isinstance(url, str):
        return 0.0, "empty"

    u_lower = url.lower().strip()
    tag_lower = tag.lower().strip()

    if not u_lower.startswith(('http://', 'https://')):
        return 0.0, "invalid_scheme"

    for pattern in AD_AND_SPAM_PATTERNS:
        if re.search(pattern, u_lower) or re.search(pattern, tag_lower):
            return 0.0, f"ad_or_spam:{pattern}"

    clean_path = u_lower.split('?')[0].split('#')[0]
    for ext in NON_VIDEO_EXTENSIONS:
        if clean_path.endswith(ext):
            return 0.0, f"non_video_ext:{ext}"

    score = 10.0
    if '.m3u8' in u_lower or ':hls:' in u_lower:
        score += 60.0
        if 'manifest' in u_lower or 'master' in u_lower or 'index' in u_lower:
            score += 20.0
    elif any(clean_path.endswith(ve) for ve in ('.mp4', '.mkv', '.webm', '.m4v')):
        score += 40.0

    for kw in ('voidboost', 'stream', 'cdn', 'media', 'play', 'vod', 'video', 'hls'):
        if kw in u_lower:
            score += 15.0
            break

    if re.search(r'\d{3,4}p?', tag_lower):
        score += 10.0

    for susp in ('sample', 'test', 'fake', 'dummy'):
        if susp in u_lower:
            score -= 30.0

    return max(score, 0.0), "valid"


def parse_voidboost_streams(streams_raw):
    """
    Разбирает строку потоков Voidboost/HDRezka, расшифровывает обфускацию,
    отсеивает спам и рекламные вставки.
    """
    if not streams_raw:
        return []

    decoded_raw = decode_obfuscated_stream(streams_raw)
    pattern = r'\[([^\]]+)\](https?://[^\[\]]+)'
    matches = re.findall(pattern, decoded_raw)
    parsed = []

    for tag_raw, urls_part in matches:
        clean_tag = re.sub(r'<[^>]+>', '', tag_raw).strip()
        is_ultra = 'ultra' in clean_tag.lower()
        is_prem = (
            'prem' in tag_raw.lower() or
            'pjs-prem' in tag_raw.lower() or
            'prem.svg' in tag_raw.lower() or
            'prem.svg' in urls_part.lower() or
            is_ultra
        )

        res_m = re.search(r'(\d+)', clean_tag)
        res_num = int(res_m.group(1)) if res_m else 720

        raw_candidates = re.findall(r'https?://[^\s,;]+', urls_part)
        valid_candidates = []

        for candidate in raw_candidates:
            clean_c = clean_stream_url(candidate)
            score, reason = score_stream_url(clean_c, tag=clean_tag)
            if score > 0:
                valid_candidates.append({
                    'url': clean_c,
                    'score': score
                })

        if not valid_candidates:
            continue

        valid_candidates.sort(key=lambda x: x['score'], reverse=True)
        best_candidate = valid_candidates[0]

        key = f"{res_num}_ultra" if is_ultra else str(res_num)
        label = f"{res_num}p Ultra" if is_ultra else f"{res_num}p"
        sort_score = res_num * 10 + (5 if is_ultra else 0)

        parsed.append({
            'key': key,
            'res_num': res_num,
            'is_ultra': is_ultra,
            'is_prem': is_prem,
            'label': label,
            'sort_score': sort_score,
            'best_url': best_candidate['url']
        })

    free_streams = [s for s in parsed if not s['is_prem']]
    if free_streams:
        parsed = free_streams

    parsed.sort(key=lambda x: x['sort_score'], reverse=True)
    return parsed


def extract_best_link(streams_raw, target_res=1080):
    if not streams_raw:
        return None, None

    streams = parse_voidboost_streams(streams_raw)
    if not streams:
        decoded = decode_obfuscated_stream(streams_raw)
        urls = re.findall(r'(https?://[^\s,;\[\]"\'<>]+)', decoded)
        valid_fallback = []
        for u in urls:
            clean_u = clean_stream_url(u.split(' or ')[0].strip())
            score, _ = score_stream_url(clean_u)
            if score > 0:
                valid_fallback.append((score, clean_u))
        if valid_fallback:
            valid_fallback.sort(key=lambda x: x[0], reverse=True)
            chosen_url = valid_fallback[0][1]
            height = url_height(chosen_url)
            q_str = f"{height}p" if height else None
            return chosen_url, q_str
        return None, None

    target_str = str(target_res).lower().strip()
    target_num_match = re.search(r'(\d+)', target_str)
    target_num = int(target_num_match.group(1)) if target_num_match else 1080
    wants_ultra = 'ultra' in target_str

    # 1. Exact match if user specifically requested ultra
    if wants_ultra:
        for s in streams:
            if s['is_ultra']:
                return s['best_url'], s['label']

    # 2. Exact match by res_num (non-ultra preferred if not explicitly ultra)
    for s in streams:
        if s['res_num'] == target_num and not s['is_ultra']:
            return s['best_url'], s['label']

    # If 1080 was requested and ultra is the only 1080 available, take it
    if target_num >= 1080:
        for s in streams:
            if s['res_num'] == 1080 and s['is_ultra']:
                return s['best_url'], s['label']

    # 3. Closest quality <= target_num
    lower_or_equal = [s for s in streams if s['res_num'] <= target_num]
    if lower_or_equal:
        chosen = lower_or_equal[0]
        return chosen['best_url'], chosen['label']

    # 4. Otherwise closest overall (the lowest available stream)
    chosen = streams[-1]
    return chosen['best_url'], chosen['label']


class LampaWorkerSignals(QObject):
    finished = pyqtSignal(list)
    status = pyqtSignal(str)


class LampaScannerWorker(QRunnable):
    def __init__(self, url, settings=None):
        super().__init__()
        self.url = url
        self.settings = SettingsSnapshot(settings) if settings is not None else None
        self.signals = LampaWorkerSignals()

    def run(self):
        from selenium.webdriver.common.by import By
        driver = None
        try:
            driver = create_browser_driver(headless=False, user_agent=BROWSER_USER_AGENT, use_profile=True)
            driver.maximize_window()
            driver.get(self.url)

            stream_url = None
            custom_title = "Lampa Video"
            quality_str = ""
            poster_url = None

            for _ in range(300):
                try:
                    if not driver.window_handles:
                        break

                    video_tags = driver.find_elements(By.CSS_SELECTOR, "video.player-video__video, video")
                    for tag in video_tags:
                        src = tag.get_attribute("src")
                        if src and src.startswith("http"):
                            stream_url = src
                            try:
                                title_el = driver.find_element(By.CSS_SELECTOR, ".player-info__name, .full-start__title")
                                if title_el and title_el.text:
                                    custom_title = title_el.text
                            except Exception:
                                pass

                            try:
                                vh = driver.execute_script("return arguments[0].videoHeight;", tag)
                                if vh and int(vh) > 0:
                                    quality_str = f"{vh}p"
                            except Exception:
                                pass

                            try:
                                poster_el = driver.find_element(By.CSS_SELECTOR, ".player-info img, .full-start__poster img, img.card__img")
                                if poster_el:
                                    poster_url = poster_el.get_attribute("src")
                            except Exception:
                                pass
                            break

                    if stream_url:
                        break
                except Exception:
                    break

                time.sleep(0.4)

            try:
                driver.quit()
            except Exception:
                pass

            if stream_url:
                if not quality_str:
                    height = url_height(stream_url)
                    if height:
                        quality_str = f"{height}p"

                safe_title = re.sub(r'[\\/*?:"<>|]', "", custom_title).strip()
                self.signals.finished.emit([{
                    'url': stream_url,
                    'title': safe_title,
                    'quality': quality_str,
                    'poster_url': poster_url
                }])
                return

        except Exception as e:
            logger.error(f"Ошибка Lampa сканера: {e}")
            try:
                if driver: driver.quit()
            except Exception:
                pass

        self.signals.finished.emit([])


class KinoPubFetchSignals(QObject):
    progress = pyqtSignal(int, str, str)  # percent, step_key, message
    ready = pyqtSignal(dict)
    error = pyqtSignal(str)


class KinoPubFetchWorker(QRunnable):
    def __init__(self, url, settings=None):
        super().__init__()
        self.url = url
        self.settings = SettingsSnapshot(settings) if settings is not None else None
        self.signals = KinoPubFetchSignals()
        self._cancel_requested = threading.Event()
        self.driver = None

    def cancel(self):
        self._cancel_requested.set()
        try:
            if self.driver:
                self.driver.quit()
        except Exception:
            pass

    def run(self):
        driver = None
        try:
            if self._cancel_requested.is_set():
                return

            self.signals.progress.emit(10, 'browser', 'Быстрая проверка страницы...')
            page_source, cookies_list, favs = try_direct_http_fetch(self.url, timeout=6)

            if not page_source:
                self.signals.progress.emit(25, 'browser', 'Запуск браузера для обхода защиты...')
                try:
                    driver = create_browser_driver(headless=True, user_agent=BROWSER_USER_AGENT, use_profile=True)
                except Exception as browser_init_err:
                    logger.warning(f"[KinoPub] Сбой запуска браузера с профилем: {browser_init_err}. Пробуем без профиля...")
                    driver = create_browser_driver(headless=True, user_agent=BROWSER_USER_AGENT, use_profile=False)

                self.driver = driver

                if self._cancel_requested.is_set():
                    if driver: driver.quit()
                    return

                self.signals.progress.emit(40, 'connect', 'Подключение к сайту и обход защиты...')
                try:
                    driver.get(self.url)
                except Exception as get_err:
                    err_str = str(get_err)
                    if 'ERR_SOCKS' in err_str or 'ERR_PROXY' in err_str:
                        logger.warning(f"[KinoPub] Обнаружена ошибка прокси профиля ({get_err}). Перезапуск без профиля...")
                        try:
                            driver.quit()
                        except Exception:
                            pass
                        driver = create_browser_driver(headless=True, user_agent=BROWSER_USER_AGENT, use_profile=False)
                        self.driver = driver
                        driver.get(self.url)
                    else:
                        raise

                for _ in range(20):
                    if self._cancel_requested.is_set():
                        if driver: driver.quit()
                        return
                    time.sleep(0.5)
                    src = driver.page_source or ""
                    if 'translators-list' in src or 'ctrl_favs' in src or 'b-post__title' in src:
                        break

                favs = ""
                try:
                    favs = driver.execute_script(
                        "return (typeof $ !== 'undefined' && $('#ctrl_favs').length) ? $('#ctrl_favs').val() : (document.getElementById('ctrl_favs') ? document.getElementById('ctrl_favs').value : '');"
                    ) or ""
                except Exception as e:
                    logger.debug(f"Could not read favs from JS: {e}")

                page_source = driver.page_source
                cookies_list = driver.get_cookies()

                try:
                    driver.quit()
                    self.driver = None
                    driver = None
                except Exception:
                    pass

                if not favs and page_source:
                    favs_m = re.search(r'id=["\']ctrl_favs["\'][^>]*value=["\']([^"\']+)["\']', page_source) or \
                             re.search(r'value=["\']([^"\']+)["\'][^>]*id=["\']ctrl_favs["\']', page_source)
                    if favs_m:
                        favs = favs_m.group(1)

            if self._cancel_requested.is_set():
                return

            self.signals.progress.emit(65, 'parse', 'Парсинг озвучек, сезонов и серий...')
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(page_source, 'html.parser')
            title_el = soup.select_one('.b-post__title h1')
            anime_title = title_el.text.strip() if title_el else "Видео"
            safe_anime_title = re.sub(r'[\\/*?:"<>|]', "", anime_title)

            post_id_el = soup.select_one('#post_id')
            post_id = post_id_el.get('value') if post_id_el else None
            if not post_id:
                post_id_match = re.search(r'data-id="(\d+)"', page_source)
                post_id = post_id_match.group(1) if post_id_match else None

            if not post_id:
                if 'ERR_' in page_source or 'ERR_NO_SUPPORTED_PROXIES' in page_source:
                    raise RuntimeError("Ошибка подключения через прокси (ERR_PROXY). Проверьте адрес и логин/пароль прокси.")
                elif 'О, привет!' in page_source or 'within.website' in page_source or 'cf-browser-verification' in page_source:
                    raise RuntimeError("Сайт KinoPub заблокировал этот IP/прокси защитой Cloudflare. Отключите прокси или используйте VPN.")
                elif not page_source or len(page_source) < 1000:
                    raise RuntimeError("Не удалось загрузить страницу KinoPub (пустой ответ).")

            voiceovers = [{'name': el.text.strip(), 'id': el.get('data-translator_id')} for el in
                          soup.select('#translators-list li.b-translator__item')]
            seasons = [{'name': el.text.strip(), 'id': el.get('data-tab_id')} for el in
                       soup.select('#simple-seasons-tabs li.b-simple_season__item')]
            episodes = [
                {'name': el.text.strip(), 'id': el.get('data-episode_id'), 'season_id': el.get('data-season_id')} for el
                in soup.select('.b-simple_episodes__list li.b-simple_episode__item')]

            is_movie = len(episodes) == 0

            default_tr_id = ''
            tr_match = re.search(r'sof\.tv\.initCDN(?:Series|Movies)Events\s*\(\s*\d+\s*,\s*(\d+)', page_source)
            if tr_match:
                default_tr_id = tr_match.group(1)

            if not voiceovers:
                fallback_id = default_tr_id or '59'
                voiceovers = [{'name': 'Оригинал / По умолчанию', 'id': fallback_id}]
            if not seasons: seasons = [{'name': '1 Сезон', 'id': '1'}]
            if not episodes: episodes = [{'name': 'Полный фильм', 'id': '1', 'season_id': '1'}]

            logger.info(f"[KinoPub] Страница распарсена: '{safe_anime_title}' (post_id: {post_id}). Озвучек: {len(voiceovers)}, Сезонов: {len(seasons)}, Серий: {len(episodes)}")

            available_qualities = ["1080p", "720p", "480p", "360p"]
            sample_streams_raw = None
            voice_qualities = {}

            self.signals.progress.emit(85, 'streams', 'Проверка доступных качеств видео...')
            session = requests.Session()
            session.proxies = {}
            session.trust_env = False
            for cookie in cookies_list:
                session.cookies.set(cookie['name'], cookie['value'])

            if self.settings and self.settings.value('use_cookies', False, type=bool):
                source_type = self.settings.value('cookie_source_type', 'file')
                if source_type == 'file':
                    cookie_file = self.settings.value('cookies_path', '')
                    if cookie_file and os.path.exists(cookie_file):
                        try:
                            import http.cookiejar
                            cj = http.cookiejar.MozillaCookieJar(cookie_file)
                            cj.load(ignore_discard=True, ignore_expires=True)
                            session.cookies.update(cj)
                        except Exception as ce:
                            logger.debug(f"Could not load cookie file into session: {ce}")
                else:
                    browser = self.settings.value('cookie_browser', self.settings.value('cookie_source', 'none'))
                    if browser and browser != 'none':
                        try:
                            from .browser_cookies import extract_cookies_live
                            extracted = extract_cookies_live(browser)
                            if extracted:
                                for ck in extracted:
                                    session.cookies.set(ck['name'], ck['value'], domain=ck.get('domain', ''), path=ck.get('path', '/'))
                            else:
                                import yt_dlp.cookies
                                cj = yt_dlp.cookies.extract_cookies_from_browser(browser)
                                if cj:
                                    session.cookies.update(cj)
                        except Exception as ce:
                            logger.debug(f"Could not load browser cookies into session: {ce}")

            if post_id:
                sample_voice = voiceovers[0]['id'] if voiceovers else ''
                parsed = urlparse(self.url)
                headers = {
                    'User-Agent': BROWSER_USER_AGENT,
                    'X-Requested-With': 'XMLHttpRequest',
                    'Referer': self.url,
                    'Origin': f"{parsed.scheme}://{parsed.netloc}",
                    'Accept': 'application/json, text/javascript, */*; q=0.01'
                }

                def fetch_translator_stream(v_id):
                    t = int(time.time() * 1000)
                    ajax_url = f"{parsed.scheme}://{parsed.netloc}/ajax/get_cdn_series/?t={t}"
                    d = {'id': post_id, 'translator_id': v_id}
                    if favs:
                        d['favs'] = favs
                    if is_movie:
                        d['action'] = 'get_movie'
                    else:
                        d['action'] = 'get_stream'
                        d['season'] = seasons[0]['id'] if seasons else '1'
                        d['episode'] = episodes[0]['id'] if episodes else '1'
                    try:
                        r = session.post(ajax_url, headers=headers, data=d, timeout=8)
                        if r.status_code == 200:
                            raw_u, _ = extract_raw_stream_from_json(r.json())
                            if not raw_u:
                                # Fallback action
                                d['action'] = 'get_cdn_series' if not is_movie else 'get_stream'
                                r2 = session.post(ajax_url, headers=headers, data=d, timeout=8)
                                if r2.status_code == 200:
                                    raw_u, _ = extract_raw_stream_from_json(r2.json())
                            return raw_u
                    except Exception as e:
                        logger.debug(f"Failed to fetch sample stream for voice {v_id}: {e}")
                    return ''

                sample_streams_raw = fetch_translator_stream(sample_voice)
                if sample_streams_raw:
                    parsed_sample = parse_voidboost_streams(sample_streams_raw)
                    if parsed_sample:
                        v_key = str(sample_voice) if sample_voice else 'default'
                        voice_qualities[v_key] = [s['label'] for s in parsed_sample]
                        available_qualities = [s['label'] for s in parsed_sample]

                for v in voiceovers[1:5]:
                    if self._cancel_requested.is_set():
                        break
                    v_id = v.get('id', '')
                    v_streams = fetch_translator_stream(v_id)
                    if v_streams:
                        parsed_v = parse_voidboost_streams(v_streams)
                        if parsed_v:
                            voice_qualities[str(v_id)] = [s['label'] for s in parsed_v]

            if not sample_streams_raw:
                streams_match = re.search(r'"streams"\s*:\s*"([^"]+)"', page_source)
                if streams_match:
                    raw_s = streams_match.group(1).replace(r'\/', '/')
                    sample_streams_raw = decode_obfuscated_stream(raw_s)
                    parsed_st = parse_voidboost_streams(sample_streams_raw)
                    if parsed_st:
                        available_qualities = [s['label'] for s in parsed_st]

            poster_url = None
            poster_el = soup.select_one('.b-sidecover img, .b-post__infotable_left img, meta[property="og:image"]')
            if poster_el:
                if poster_el.name == 'meta':
                    poster_url = poster_el.get('content')
                else:
                    poster_url = poster_el.get('src')

            direct_url = None
            direct_quality = None
            if not post_id and sample_streams_raw:
                direct_url, direct_quality = extract_best_link(sample_streams_raw)

            if self._cancel_requested.is_set():
                return

            self.signals.progress.emit(100, 'streams', 'Данные успешно получены!')
            self.signals.ready.emit({
                'url': self.url,
                'post_id': post_id,
                'safe_anime_title': safe_anime_title,
                'voiceovers': voiceovers,
                'seasons': seasons,
                'episodes': episodes,
                'is_movie': is_movie,
                'available_qualities': available_qualities,
                'voice_qualities': voice_qualities,
                'favs': favs,
                'cookies': cookies_list,
                'direct_url': direct_url,
                'direct_quality': direct_quality,
                'poster_url': poster_url
            })
            return

        except Exception as e:
            if not self._cancel_requested.is_set():
                logger.error(f"Глобальная ошибка сканера KinoPub: {e}")
                self.signals.error.emit(str(e))
        finally:
            try:
                if driver: driver.quit()
            except Exception:
                pass


class KinoPubSeriesSignals(QObject):
    status = pyqtSignal(str)
    progress = pyqtSignal(int, str)  # current_index, episode_name
    finished = pyqtSignal(list)
    error = pyqtSignal(str)


class KinoPubSeriesWorker(QRunnable):
    def __init__(self, url, post_id, selected_voice, selected_season, selected_quality,
                 safe_anime_title, safe_v_name, safe_s_name, is_movie, targets, cookies, favs='', settings=None):
        super().__init__()
        self.url = url
        self.post_id = post_id
        self.selected_voice = selected_voice
        self.selected_season = selected_season
        self.selected_quality = selected_quality
        self.safe_anime_title = safe_anime_title
        self.safe_v_name = safe_v_name
        self.safe_s_name = safe_s_name
        self.is_movie = is_movie
        self.targets = targets
        self.cookies = cookies
        self.favs = favs
        self.settings = SettingsSnapshot(settings) if settings is not None else None
        self.signals = KinoPubSeriesSignals()
        self._cancel_requested = threading.Event()

    def cancel(self):
        self._cancel_requested.set()

    def run(self):
        results = []
        driver = None
        try:
            session = requests.Session()
            session.proxies = {}
            session.trust_env = False
            for cookie in self.cookies:
                session.cookies.set(cookie['name'], cookie['value'])

            parsed_uri = urlparse(self.url)
            base_origin = f"{parsed_uri.scheme}://{parsed_uri.netloc}"
            headers = {
                'User-Agent': BROWSER_USER_AGENT,
                'X-Requested-With': 'XMLHttpRequest',
                'Referer': self.url,
                'Origin': base_origin,
                'Accept': 'application/json, text/javascript, */*; q=0.01'
            }

            v_id = str(self.selected_voice).strip() if self.selected_voice else '59'
            logger.info(f"[KinoPubSeries] Старт сбора ссылок: серий={len(self.targets)}, голос='{v_id}', сезон='{self.selected_season}', качество='{self.selected_quality}'")

            last_error_detail = None
            use_browser_for_ajax = False

            def execute_ajax_post(post_data):
                nonlocal driver, use_browser_for_ajax
                t = int(time.time() * 1000)
                ajax_url = f"{base_origin}/ajax/get_cdn_series/?t={t}"

                # 1. Попытка через requests, если браузер еще не потребовался
                if not use_browser_for_ajax:
                    try:
                        req = session.post(ajax_url, headers=headers, data=post_data, timeout=12)
                        if req.status_code == 200:
                            txt = req.text
                            # Проверяем, не страница ли это проверки антибота
                            if 'within.website' not in txt and 'О, привет!' not in txt and 'cf-browser-verification' not in txt:
                                try:
                                    j = req.json()
                                    streams_s, err_s = extract_raw_stream_from_json(j)
                                    if streams_s:
                                        return streams_s, ""
                                    if err_s:
                                        return "", err_s
                                except Exception:
                                    pass
                    except Exception as req_err:
                        logger.debug(f"[KinoPubSeries] Прямой HTTP запрос не удался ({req_err}), пробуем браузер...")

                # 2. Fallback: Выполнение через браузер в контексте открытой страницы
                try:
                    if driver is None:
                        logger.info("[KinoPubSeries] Активация браузера для обхода защиты при получении серий...")
                        self.signals.status.emit("Подключение браузера для обхода защиты...")
                        driver = create_browser_driver(headless=True, user_agent=BROWSER_USER_AGENT, use_profile=True)
                        driver.set_script_timeout(15)
                        driver.get(self.url)
                        time.sleep(1.0)
                        use_browser_for_ajax = True

                    js_code = """
                    var callback = arguments[arguments.length - 1];
                    var data = arguments[0];
                    var ajaxUrl = arguments[1];

                    if (typeof $ !== 'undefined' && $.ajax) {
                        $.ajax({
                            url: ajaxUrl,
                            type: 'POST',
                            data: data,
                            dataType: 'json',
                            timeout: 12000,
                            success: function(res) { callback({status: 200, json: res}); },
                            error: function(xhr, status, err) { 
                                var parsed = null;
                                try { parsed = JSON.parse(xhr.responseText); } catch(e) {}
                                callback({status: xhr.status || 500, json: parsed, text: xhr.responseText || '', error: err || status}); 
                            }
                        });
                    } else {
                        var params = new URLSearchParams();
                        for (var k in data) {
                            params.append(k, data[k]);
                        }
                        fetch(ajaxUrl, {
                            method: 'POST',
                            headers: {
                                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                'X-Requested-With': 'XMLHttpRequest'
                            },
                            body: params.toString()
                        })
                        .then(function(r) { return r.json(); })
                        .then(function(j) { callback({status: 200, json: j}); })
                        .catch(function(e) { callback({status: 500, error: e.toString()}); });
                    }
                    """
                    b_res = driver.execute_async_script(js_code, post_data, ajax_url)
                    if isinstance(b_res, dict) and b_res.get('status') == 200:
                        j = b_res.get('json')
                        streams_s, err_s = extract_raw_stream_from_json(j)
                        return streams_s, err_s
                except Exception as b_err:
                    logger.debug(f"[KinoPubSeries] Ошибка запроса через браузер: {b_err}")

                return "", "Не удалось получить ответ сервера"

            for idx, ep in enumerate(self.targets):
                if self._cancel_requested.is_set():
                    logger.info("[KinoPubSeries] Получен сигнал отмены сбора серий.")
                    break

                ep_name = ep.get('name', f"Серия {idx + 1}")
                self.signals.progress.emit(idx + 1, ep_name)
                self.signals.status.emit(f"Получаю ссылки: {idx + 1} из {len(self.targets)}...")
                logger.info(f"[KinoPubSeries] [{idx + 1}/{len(self.targets)}] Запрос ссылки для '{ep_name}' (ID: {ep.get('id')})...")

                primary_action = 'get_movie' if self.is_movie else 'get_stream'
                actions_to_try = [primary_action]
                if self.is_movie:
                    actions_to_try.extend(['get_stream', 'get_cdn_series'])
                else:
                    actions_to_try.extend(['get_cdn_series', 'get_movie'])

                streams_raw = ""
                for act in actions_to_try:
                    data = {
                        'id': self.post_id,
                        'translator_id': v_id,
                        'action': act
                    }
                    if self.favs:
                        data['favs'] = self.favs
                    if act != 'get_movie':
                        data['season'] = self.selected_season
                        data['episode'] = ep['id']

                    raw_res, err_res = execute_ajax_post(data)
                    if raw_res:
                        streams_raw = raw_res
                        break
                    elif err_res and not last_error_detail:
                        last_error_detail = err_res

                # Если с translator_id не найдено, пробуем резервный запрос без translator_id
                if not streams_raw and v_id == '59':
                    for act in actions_to_try:
                        data = {
                            'id': self.post_id,
                            'action': act
                        }
                        if self.favs:
                            data['favs'] = self.favs
                        if act != 'get_movie':
                            data['season'] = self.selected_season
                            data['episode'] = ep['id']
                        raw_res, _ = execute_ajax_post(data)
                        if raw_res:
                            streams_raw = raw_res
                            break

                if streams_raw:
                    parsed_streams = parse_voidboost_streams(streams_raw)
                    best_link, actual_qual = extract_best_link(streams_raw, target_res=self.selected_quality)
                    if best_link:
                        safe_e_name = re.sub(r'[\\/*?:"<>|]', "", ep_name)
                        if self.is_movie:
                            custom_title = f"{self.safe_anime_title} ({self.safe_v_name})"
                        else:
                            custom_title = f"{self.safe_anime_title} - {self.safe_s_name} {safe_e_name} ({self.safe_v_name})"
                        q_badge = actual_qual or str(self.selected_quality)
                        if not q_badge.endswith('p') and 'ultra' not in q_badge.lower():
                            q_badge = f"{q_badge}p"

                        stream_dict = {}
                        if parsed_streams:
                            for s in parsed_streams:
                                stream_dict[s['label']] = s['best_url']

                        results.append({
                            'url': best_link,
                            'title': custom_title,
                            'quality': q_badge,
                            'referer': self.url,
                            'available_streams': stream_dict,
                            'series_name': self.safe_anime_title,
                            'season_name': self.safe_s_name,
                            'episode_name': safe_e_name,
                            'platform': 'KinoPub',
                        })
                        logger.info(f"[KinoPubSeries] [+] Ссылка получена: '{custom_title}' [{q_badge}] -> {best_link[:80]}...")
                    else:
                        last_error_detail = "Не удалось отфильтровать рабочий видеопоток из ответа"
                        logger.warning(f"[KinoPubSeries] [-] Не удалось отфильтровать видеопоток для '{ep_name}'")
                else:
                    if not last_error_detail:
                        last_error_detail = "Сервер не вернул ссылку на видеопоток"
                    logger.warning(f"[KinoPubSeries] Сервер не вернул поток для '{ep_name}': {last_error_detail}")

                time.sleep(0.2)

            logger.info(f"[KinoPubSeries] Завершен опрос серий. Успешно получено {len(results)} из {len(self.targets)}.")
            if not results and last_error_detail:
                logger.error(f"[KinoPubSeries] Ни одна ссылка не получена! Причина: {last_error_detail}")
                self.signals.error.emit(last_error_detail)
                return

        except Exception as e:
            logger.error(f"Ошибка получения серий KinoPub: {e}")
            self.signals.error.emit(str(e))
            return
        finally:
            try:
                if driver:
                    driver.quit()
            except Exception:
                pass

        self.signals.finished.emit(results)



class CustomExtractorSignals(QObject):
    ready = pyqtSignal(dict, object)
    error = pyqtSignal(str)
    progress = pyqtSignal(int, str)


class CustomExtractorFetchWorker(QRunnable):
    def __init__(self, url, extractor):
        super().__init__()
        self.url = url
        self.extractor = extractor
        self.signals = CustomExtractorSignals()
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            def on_progress(percent, msg):
                if not self._is_cancelled:
                    self.signals.progress.emit(percent, msg)

            import inspect
            sig = inspect.signature(self.extractor.fetch_metadata)
            if 'progress_callback' in sig.parameters:
                meta = self.extractor.fetch_metadata(self.url, progress_callback=on_progress)
            else:
                meta = self.extractor.fetch_metadata(self.url)

            if not self._is_cancelled:
                self.signals.ready.emit(meta, self.extractor)
        except Exception as e:
            if not self._is_cancelled:
                logger.exception(f"[CustomExtractor] Ошибка извлечения {self.url}: {e}")
                self.signals.error.emit(str(e))


# ==================================

class DownloadManager(QObject):
    task_added = pyqtSignal(DownloadTask)
    tasks_reordered = pyqtSignal()
    download_started = pyqtSignal()
    all_downloads_finished = pyqtSignal()
    queue_stopped = pyqtSignal()
    status_updated = pyqtSignal(str)
    summary_updated = pyqtSignal(str)
    active_threads_changed = pyqtSignal(int, int)
    dispatch_main = pyqtSignal(object, tuple)

    def __init__(self, settings, ffmpeg_path, thread_pool, translator, parent=None):
        super().__init__(parent)
        self.parent_window = parent
        self.settings = settings
        self.ffmpeg_path = ffmpeg_path
        self.thread_pool = thread_pool
        self.translator = translator
        self.dispatch_main.connect(self._run_on_main)
        self.tasks = []
        self.active_downloads = 0
        self.is_downloading_active = False
        self._workers = {}
        self._sniffer_workers = {}
        self._retry_timers = {}
        self._active_series_workers = []
        self.max_thumbnail_workers = 5
        self.active_thumbnail_workers = 0
        self.thumbnail_queue = []
        self._queue_save_timer = QTimer(self)
        self._queue_save_timer.setSingleShot(True)
        self._queue_save_timer.setInterval(600)
        self._queue_save_timer.timeout.connect(self.save_queue)

    def _run_on_main(self, fn, args):
        try:
            fn(*args)
        except Exception as e:
            logger.exception(f"[DownloadManager] Ошибка выполнения в GUI потоке: {e}")

    def run_on_main(self, fn, *args):
        self.dispatch_main.emit(fn, args)

    def _add_and_start_task(self, task):
        if self._has_active_url(task.url):
            return
        self.tasks.append(task)
        self.task_added.emit(task)
        if task.thumbnail_url:
            self.queue_thumbnail_load(task.thumbnail_url, task)
        self._schedule_queue_save()
        self.start_task(task)
        self._update_summary()

    def _get_queue_file_path(self) -> str:
        return os.path.join(get_data_dir(), 'queue.json')

    def _schedule_queue_save(self):
        if hasattr(self, '_queue_save_timer') and self._queue_save_timer is not None:
            self._queue_save_timer.start()

    def save_queue(self) -> bool:
        if hasattr(self, '_queue_save_timer') and self._queue_save_timer is not None and self._queue_save_timer.isActive():
            self._queue_save_timer.stop()
        return save_queue_file(self._get_queue_file_path(), self.tasks)

    def restore_queue(self, entries=None) -> int:
        if entries is None:
            entries = load_queue_file(self._get_queue_file_path())
        if not entries:
            return 0
        restored = 0
        existing_keys = {self._canonical_dedup_key(t.url) for t in self.tasks if getattr(t, 'url', None)}
        for item in entries:
            url = (item.get('url') or '').strip()
            if not url:
                continue
            dedup_key = self._canonical_dedup_key(url)
            if dedup_key and dedup_key in existing_keys:
                continue
            if dedup_key:
                existing_keys.add(dedup_key)

            task = DownloadTask(url)
            task.original_url = item.get('original_url') or url
            task.title = item.get('title') or '...'
            task.custom_title = item.get('custom_title')
            task.platform = item.get('platform') or 'Unknown'
            task.quality_badge = item.get('quality_badge') or ''
            task.custom_quality = item.get('custom_quality')
            task.quality_override = item.get('quality_override')
            task.audio_only = bool(item.get('audio_only', False))
            task.thumbnail_url = item.get('thumbnail_url')
            tr = item.get('time_range')
            if isinstance(tr, list) and len(tr) == 2:
                task.time_range = (tr[0], tr[1])
            task.time_range_str = item.get('time_range_str') or ''
            task.series_name = item.get('series_name') or ''
            task.season_name = item.get('season_name') or ''
            task.episode_name = item.get('episode_name') or ''
            task.file_size_str = item.get('file_size_str') or ''
            raw_sz = item.get('raw_file_size_bytes') or 0
            if raw_sz:
                task._raw_file_size_bytes = raw_sz
            task.is_direct_stream = bool(item.get('is_direct_stream', False))
            task.referer = item.get('referer')
            if isinstance(item.get('available_streams'), dict) and item['available_streams']:
                task.available_streams = dict(item['available_streams'])

            saved_status = (item.get('status') or 'pending').lower()
            if saved_status == 'stopped':
                task.set_status(DownloadTask.Status.STOPPED)
            elif saved_status == 'error':
                task.error_message = item.get('error_message') or ''
                task.set_status(DownloadTask.Status.ERROR)
            else:
                task.set_status(DownloadTask.Status.PENDING)

            task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
            task._skip_auto_start_once = True
            self.tasks.append(task)
            self.task_added.emit(task)
            if task.thumbnail_url:
                self.queue_thumbnail_load(task.thumbnail_url, task)
            if (task.title == '...' or item.get('refresh_live')) and task.status == DownloadTask.Status.PENDING:
                task.set_status(DownloadTask.Status.FETCHING_INFO)
                self.fetch_video_info(task)
            restored += 1

        if restored > 0:
            self._update_summary()
            logger.info(f"[DownloadManager] Восстановлено задач из queue.json: {restored}")
        return restored

    def _update_summary(self):
        total = len(self.tasks)
        done = len([t for t in self.tasks if t.status == DownloadTask.Status.COMPLETED])
        errs = len([t for t in self.tasks if t.status == DownloadTask.Status.ERROR])
        if total > 0:
            completed_str = self.translator.translate('summary_completed', 'завершено')
            if errs > 0:
                errors_str = self.translator.translate('summary_errors', 'с ошибкой')
                summary_text = f"{done}/{total} {completed_str} • {errs} {errors_str}"
            else:
                summary_text = f"{done}/{total} {completed_str}"
        else:
            summary_text = ""
        self.summary_updated.emit(summary_text)
        self.active_threads_changed.emit(self.active_downloads, int(self.settings.value('parallel_downloads', 2)))

    def _clean_stream_url(self, stream_url: str) -> str:
        return clean_stream_url(stream_url)

    def _normalize_url(self, url: str) -> str:
        u = url.strip()
        if ":hls:seg-" in u or (".ts" in u and "seg-" in u) or ".m4s" in u:
            return self._clean_stream_url(u)
        m = re.search(r"https?://(?:www\.)?kick\.com/[^/]+/videos/([0-9a-fA-F-]{6,})", u)
        if m: return f"https://kick.com/video/{m.group(1)}"
        return u

    _TRACKING_QUERY_PARAMS = frozenset({
        'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
        'fbclid', 'yclid', 'gclid', 'si', 'pp', 'feature',
    })

    @classmethod
    def _canonical_dedup_key(cls, url: str) -> str:
        from urllib.parse import parse_qsl, urlencode, urlunparse
        raw = (url or "").strip()
        if not raw:
            return ""
        try:
            parsed = urlparse(raw)
            if not parsed.scheme or not parsed.netloc:
                return raw
            filtered_qs = [
                (k, v)
                for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                if k.lower() not in cls._TRACKING_QUERY_PARAMS
            ]
            clean_path = parsed.path.rstrip('/') or '/'
            return urlunparse((
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                clean_path,
                parsed.params,
                urlencode(filtered_qs),
                '',
            ))
        except Exception:
            return raw

    def _has_active_url(self, url):
        key = self._canonical_dedup_key(url)
        return any(
            task.status in (DownloadTask.Status.FETCHING_INFO, DownloadTask.Status.PENDING,
                            DownloadTask.Status.DOWNLOADING, DownloadTask.Status.PROCESSING)
            and (self._canonical_dedup_key(task.url) == key
                 or self._canonical_dedup_key(task.original_url) == key)
            for task in self.tasks
        )

    def add_urls(self, urls, quality_override=None, is_from_bot=False, prompt_time_range=False):
        added = []
        for url in urls:
            if not isinstance(url, str) or not url.strip():
                continue
            url = self._normalize_url(url)

            if "vi3000" in url or "cub" in url or "lampa" in url:
                self._start_lampa_scan(url)
                continue

            elif "kinopub" in url or "kino.pub" in url or "rezka" in url:
                self._start_kinopub_scan(url, is_from_bot=is_from_bot)
                continue

            extractor = find_extractor_for_url(url)
            if extractor:
                self._start_custom_extractor_scan(url, extractor, is_from_bot=is_from_bot)
                continue

            # Предотвращаем дублирование активных или ожидающих задач (с учётом original_url и трекинг-параметров)
            if self._has_active_url(url):
                logger.info(f"[DownloadManager] Пропуск дубликата ссылки: {url}")
                continue

            task = DownloadTask(url)
            task.is_from_bot = is_from_bot
            task.prompt_time_range = prompt_time_range
            if quality_override:
                task.quality_override = quality_override
                if quality_override in ('audio_only', 'audio_mp3'):
                    task.audio_only = True
                    task.quality_badge = "MP3" if quality_override == 'audio_mp3' else "AUDIO"
                elif quality_override in ('1080p', '720p', '480p'):
                    task.quality_badge = quality_override

            task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
            self.tasks.append(task)
            self.task_added.emit(task)
            added.append(task)
            self.fetch_video_info(task)

        self._schedule_queue_save()
        self._update_summary()
        return added

    def queue_thumbnail_load(self, url, task):
        self.thumbnail_queue.append((url, task))
        self.process_thumbnail_queue()

    def process_thumbnail_queue(self):
        while self.thumbnail_queue and self.active_thumbnail_workers < self.max_thumbnail_workers:
            url, task = self.thumbnail_queue.pop(0)
            self.load_thumbnail(url, task)

    def load_thumbnail(self, url, task):
        self.active_thumbnail_workers += 1
        worker = ThumbnailWorker(url, task)
        worker.signals.thumbnail_loaded.connect(lambda pixmap: self.on_thumbnail_loaded(task, pixmap))
        self.thread_pool.start(worker)

    def on_thumbnail_loaded(self, task, pixmap):
        task.set_thumbnail(pixmap)
        self.active_thumbnail_workers -= 1
        self.process_thumbnail_queue()

    def fetch_video_info(self, task):
        worker = InfoWorker(task.url, self.settings)
        worker.signals.info_fetched.connect(lambda info, t=task: self.on_info_fetched(t, info))
        worker.signals.error.connect(lambda error, t=task: self.on_info_error(t, error))
        self.thread_pool.start(worker)

    def on_info_fetched(self, task, info):
        if task.is_stop_requested() or task not in self.tasks:
            return
        if hasattr(task, 'custom_title') and task.custom_title:
            info['title'] = task.custom_title
        if hasattr(task, 'custom_quality') and task.custom_quality:
            info['quality_badge'] = task.custom_quality
        task.update_info(info)
        self._apply_preferred_quality_badge(task, info)
        self._metadata_ready(task)

    def _metadata_ready(self, task):
        self._schedule_queue_save()
        if self.is_downloading_active and task.status in (DownloadTask.Status.PENDING, DownloadTask.Status.ERROR):
            self._advance_queue()
        else:
            self._update_summary()

    def _query_direct_stream_size(self, task):
        """Быстро запрашивает размер прямого видеопотока через HEAD/GET-запрос без тяжелого yt-dlp"""
        def _fetch():
            try:
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                }
                if getattr(task, 'referer', None):
                    headers['Referer'] = task.referer
                    headers['Origin'] = task.referer.rstrip('/')
                if getattr(task, 'http_headers', None) and isinstance(task.http_headers, dict):
                    headers.update(task.http_headers)
                session = requests.Session()
                session.trust_env = False

                if '.m3u8' in task.url.lower():
                    # Для HLS плейлиста HEAD вернет размер текстового файла (.m3u8 ~600 байт).
                    # Считываем манифест и рассчитываем реальный вес серии по BANDWIDTH и длительности!
                    r = _request_with_tls_fallback(session, 'GET', task.url, headers=headers, timeout=5)
                    if r.status_code == 200 and '#EXTM3U' in r.text:
                        stream_infs = re.findall(r'BANDWIDTH=(\d+)(?:.*?RESOLUTION=(\d+)x(\d+))?', r.text)
                        target_h = None
                        q_badge = getattr(task, 'quality_badge', '') or getattr(task, 'custom_quality', '')
                        m = re.search(r'(\d+)', q_badge)
                        if m:
                            target_h = int(m.group(1))

                        duration_s = getattr(task, 'duration', 0) or 1440  # ~24 мин стандартная серия аниме
                        dummy_formats = []
                        chosen_bw = None
                        if stream_infs:
                            parsed = []
                            for inf in stream_infs:
                                bw = int(inf[0])
                                w = int(inf[1]) if len(inf) > 1 and inf[1] else 0
                                h = int(inf[2]) if len(inf) > 2 and inf[2] else 0
                                parsed.append((bw, w, h))
                                approx_sz = int((bw * duration_s) / 8)
                                dummy_formats.append({
                                    'format_id': str(bw),
                                    'height': h,
                                    'width': w,
                                    'tbr': bw / 1000,
                                    'vcodec': 'h264',
                                    'acodec': 'none',
                                    'filesize_approx': approx_sz,
                                })
                            if target_h:
                                matches = [p for p in parsed if p[2] <= target_h and p[2] > 0]
                                if matches:
                                    chosen_bw = max(matches, key=lambda x: x[2])[0]
                            if not chosen_bw and parsed:
                                chosen_bw = parsed[0][0]

                        if dummy_formats:
                            info_dict = getattr(task, 'info', {}) or {}
                            info_dict['formats'] = dummy_formats
                            info_dict['duration'] = duration_s
                            task.info = info_dict

                        if chosen_bw:
                            est_size = int((chosen_bw * duration_s) / 8)
                            if est_size > 5 * 1024 * 1024:
                                self.run_on_main(task.set_file_size, est_size)
                                self.run_on_main(task.info_updated.emit)
                    return

                r = _request_with_tls_fallback(session, 'HEAD', task.url, headers=headers, timeout=5, allow_redirects=True)
                cl = r.headers.get('Content-Length')
                if cl and cl.isdigit():
                    sz = int(cl)
                    if sz > 100 * 1024:
                        self.run_on_main(task.set_file_size, sz)
                        # Создаем базовые форматы для прямого MP4 видео
                        target_h = url_height(task.url)
                        q_badge = getattr(task, 'quality_badge', '') or getattr(task, 'custom_quality', '')
                        match = re.search(r'(\d{3,4})p', q_badge, re.I)
                        if match:
                            target_h = int(match[1])

                        info_dict = getattr(task, 'info', {}) or {}
                        av_streams = getattr(task, 'available_streams', None) or info_dict.get('available_streams')
                        if av_streams:
                            dummy_formats = []
                            for label, s_url in av_streams.items():
                                m_l = re.search(r'(\d+)', label)
                                alt_h = int(m_l.group(1)) if m_l else target_h
                                dummy_formats.append({
                                    'format_id': label,
                                    'height': alt_h,
                                    'width': int(alt_h * 16 / 9) if alt_h else None,
                                    'filesize': int(sz * (alt_h / target_h) ** 1.3) if target_h and alt_h else sz,
                                    'filesize_approx': int(sz * (alt_h / target_h) ** 1.3) if target_h and alt_h else sz,
                                    'vcodec': 'h264',
                                    'acodec': 'aac',
                                    'direct_url': s_url
                                })
                            info_dict['formats'] = dummy_formats
                            info_dict['available_streams'] = av_streams
                            task.info = info_dict
                        elif not info_dict.get('formats'):
                            dummy_formats = [{
                                'format_id': f"{target_h}p" if target_h else "direct",
                                'height': target_h,
                                'width': int(target_h * 16 / 9) if target_h else None,
                                'filesize': sz,
                                'filesize_approx': sz,
                                'vcodec': 'h264',
                                'acodec': 'aac',
                            }]
                            if any(d in task.url for d in ('solodcdn', 'kodik')):
                                m_kodik = re.search(r'/(\d{3,4})\.mp4', task.url)
                                if m_kodik:
                                    curr_h = int(m_kodik.group(1))
                                    for alt_h in (360, 480, 720, 1080):
                                        if alt_h == curr_h:
                                            continue
                                        dummy_formats.append({
                                            'format_id': f"{alt_h}p",
                                            'height': alt_h,
                                            'width': int(alt_h * 16 / 9) if alt_h else None,
                                            'filesize': int(sz * (alt_h / curr_h) ** 1.3) if curr_h > 0 else 0,
                                            'filesize_approx': int(sz * (alt_h / curr_h) ** 1.3) if curr_h > 0 else 0,
                                            'vcodec': 'h264',
                                            'acodec': 'aac',
                                            'direct_url': re.sub(r'/\d{3,4}\.mp4', f'/{alt_h}.mp4', task.url)
                                        })
                            info_dict['formats'] = dummy_formats
                            task.info = info_dict
                        self.run_on_main(task.info_updated.emit)
            except Exception as e:
                logger.debug(f"Direct stream size check failed for {task.url}: {e}")

        threading.Thread(target=_fetch, daemon=True).start()

    def _apply_preferred_quality_badge(self, task, info):
        if getattr(task, 'quality_override', None) or getattr(task, 'custom_quality', None):
            return

        u = task.url.lower()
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

        pref_fmt = self.settings.value(platform_key, '') if platform_key else ''
        if not pref_fmt:
            return

        if pref_fmt == 'bestaudio/best':
            task.audio_only = True
            audio_fmt = str(self.settings.value('audio_format', 'mp3')).upper()
            task.quality_badge = audio_fmt if audio_fmt else "AUDIO"
            task.info_updated.emit()
        elif '[height<=' in pref_fmt:
            h_match = re.search(r'height<=(\d+)', pref_fmt)
            if h_match:
                pref_h = int(h_match.group(1))
                avail_h = info.get('height')
                target_h = min(avail_h, pref_h) if (avail_h and isinstance(avail_h, int)) else pref_h
                task.quality_badge = f"{target_h}p"
                task.info_updated.emit()

    def on_info_error(self, task, error):
        if task.is_stop_requested() or task not in self.tasks:
            return
        logger.warning(f"[DownloadManager] yt-dlp не смог разрешить ссылку {task.url}: {error}")

        # Уровень 3: Каскадный фоллбэк на Универсальный сетевой перехватчик (Sniffer)
        sniffer_enabled = self.settings.value('sniffer_enabled', True, type=bool)
        if sniffer_enabled and is_retryable_download_error(str(error)) and not getattr(task, '_sniffer_attempted', False):
            task._sniffer_attempted = True
            logger.info(f"[DownloadManager] Запуск каскадного Universal Sniffer для {task.url}...")
            self._start_universal_sniffer(task)
            return

        friendly_err = StreamResolverHelper.format_user_friendly_error(str(error), self.translator)
        task.set_error(friendly_err)
        self._metadata_ready(task)

    def start_interactive_sniffer(self, task):
        target_url = getattr(task, 'original_url', None) or task.url
        if hasattr(task, '_stop_event'):
            task._stop_event.clear()
        task.url = target_url
        task.error_message = ""
        task.set_status(DownloadTask.Status.FETCHING_INFO)
        msg = "Ожидание перехвата потока в окне браузера..."
        task.progress_text = msg
        task.progress_updated.emit(0, msg)
        self.status_updated.emit(f"Интерактивный перехват: {target_url[:45]}...")

        worker = UniversalSnifferWorker(target_url, timeout=90, task=task, interactive=True)
        self._sniffer_workers[task] = worker
        worker.signals.status_updated.connect(lambda m, t=task: self._on_sniffer_status(t, m))
        worker.signals.stream_found.connect(lambda info, t=task: self._on_sniffer_stream_found(t, info))
        worker.signals.error.connect(lambda err, t=task: self._on_sniffer_error(t, err))
        self.thread_pool.start(worker)

    def _start_universal_sniffer(self, task):
        task.set_status(DownloadTask.Status.FETCHING_INFO)
        msg = "Поиск медиапотока (универсальный анализатор)..."
        task.progress_text = msg
        task.progress_updated.emit(0, msg)
        self.status_updated.emit(f"Поиск скрытого видеопотока: {task.url[:45]}...")

        timeout = int(self.settings.value('sniffer_timeout', 18, type=int) or 18)
        worker = UniversalSnifferWorker(task.url, timeout=timeout, task=task)
        self._sniffer_workers[task] = worker
        worker.signals.status_updated.connect(lambda msg, t=task: self._on_sniffer_status(t, msg))
        worker.signals.stream_found.connect(lambda info, t=task: self._on_sniffer_stream_found(t, info))
        worker.signals.error.connect(lambda err, t=task: self._on_sniffer_error(t, err))
        self.thread_pool.start(worker)

    def _on_sniffer_status(self, task, msg):
        if task.is_stop_requested() or getattr(task, 'status', None) == DownloadTask.Status.STOPPED:
            return
        task.progress_text = msg
        task.progress_updated.emit(0, msg)
        self.status_updated.emit(msg)

    def _on_sniffer_stream_found(self, task, info):
        self._sniffer_workers.pop(task, None)
        if task.is_stop_requested() or getattr(task, 'status', None) in (DownloadTask.Status.STOPPED, DownloadTask.Status.COMPLETED):
            logger.info(f"[DownloadManager] Задача {task.url} отменена/удалена, игнорируем найденный поток.")
            return

        stream_url = info['url']
        logger.info(f"[DownloadManager] Universal Sniffer перехватил поток: {stream_url} (метод: {info.get('method')})")

        task.original_url = task.url
        task.url = stream_url
        if info.get('title'):
            task.custom_title = info['title']
            task.title = info['title']

        task.referer = info.get('headers', {}).get('Referer') or task.original_url
        task.http_headers = info.get('headers', {})
        task.cookies = info.get('cookies', {})
        task.is_direct_stream = True

        # Повторный анализ InfoWorker уже по прямому стриму (.m3u8 / .mpd / .mp4) с захваченными заголовками и куками
        worker = InfoWorker(task.url, self.settings, headers=task.http_headers, referer=task.referer, cookies=task.cookies)
        worker.signals.info_fetched.connect(lambda inf, t=task: self.on_info_fetched(t, inf))
        worker.signals.error.connect(lambda _err, t=task: self._on_direct_stream_fallback(t, info))
        self.thread_pool.start(worker)

    def _on_direct_stream_fallback(self, task, info):
        if task.is_stop_requested() or task not in self.tasks:
            return
        logger.info(f"[DownloadManager] Прямое оформление задачи из перехваченного потока {task.url}")
        is_hls = info.get('is_hls', False) or '.m3u8' in task.url.lower()
        variants = dict(info.get('variants') or {})
        if is_hls and not variants:
            def _fetch_variants():
                fetched = {}
                try:
                    from .universal_sniffer import parse_hls_master_qualities
                    session = requests.Session()
                    r = _request_with_tls_fallback(
                        session,
                        'GET',
                        task.url,
                        headers=getattr(task, 'http_headers', None) or {},
                        cookies=getattr(task, 'cookies', None) or {},
                        timeout=6,
                    )
                    if r.status_code == 200 and '#EXT-X-STREAM-INF' in r.text:
                        fetched = parse_hls_master_qualities(r.text, task.url)
                except Exception as var_err:
                    logger.debug(f"[DownloadManager] Не удалось разобрать варианты HLS: {var_err}")
                self.run_on_main(self._finalize_direct_stream_fallback, task, info, fetched)

            threading.Thread(target=_fetch_variants, daemon=True).start()
            return

        self._finalize_direct_stream_fallback(task, info, variants)

    def _finalize_direct_stream_fallback(self, task, info, variants):
        if task.is_stop_requested() or getattr(task, 'is_removed', False):
            return
        is_hls = info.get('is_hls', False) or '.m3u8' in task.url.lower()
        is_dash = info.get('is_dash', False) or '.mpd' in task.url.lower()
        badge = "HLS" if is_hls else ("DASH" if is_dash else "VOD")

        if variants:
            task.available_streams = variants
            best_q = next(iter(variants))
            badge = best_q
            task.custom_quality = best_q

        task.quality_badge = badge
        task.set_status(DownloadTask.Status.PENDING)
        task.progress_text = "Готов к загрузке"
        task.progress_updated.emit(0, "Готов к загрузке")
        task.info_updated.emit()
        self._metadata_ready(task)
        if not self.is_downloading_active and task.status == DownloadTask.Status.PENDING and (
            task.is_from_bot or self.settings.value('auto_start_downloads', False, type=bool)
        ):
            self.start_task(task)

    def _on_sniffer_error(self, task, err):
        self._sniffer_workers.pop(task, None)
        if task.is_stop_requested() or getattr(task, 'status', None) == DownloadTask.Status.STOPPED:
            logger.info(f"[DownloadManager] Задача {task.url} была остановлена пользователем, отменяем ошибку сниффера.")
            return

        logger.error(f"[DownloadManager] Universal Sniffer не смог найти поток: {err}")
        friendly_err = StreamResolverHelper.format_user_friendly_error(str(err), self.translator)
        task.set_error(friendly_err)
        self.status_updated.emit(self.translator.translate('waiting'))
        self._metadata_ready(task)

    def start_all(self):
        if self.is_downloading_active: return
        if not any(t.status in (DownloadTask.Status.PENDING, DownloadTask.Status.FETCHING_INFO)
                   for t in self.tasks):
            self.status_updated.emit(self.translator.translate('no_links_to_download'))
            return
        self.is_downloading_active = True
        self.download_started.emit()
        self.status_updated.emit(self.translator.translate('starting_download'))
        self._advance_queue()

    def _advance_queue(self, *, cancelled=False):
        """Fill available slots, skipping deferred retries and failed preflight checks."""
        limit = max(1, int(self.settings.value('parallel_downloads', 2)))
        for task in self.tasks:
            if self.active_downloads >= limit:
                break
            if task.status == DownloadTask.Status.PENDING and task not in self._retry_timers:
                self.start_task(task)
        preparing = any(t.status == DownloadTask.Status.FETCHING_INFO for t in self.tasks)
        if not self.active_downloads and not self._retry_timers and not preparing:
            self.is_downloading_active = False
            if cancelled or any(t.status == DownloadTask.Status.ERROR for t in self.tasks):
                self.queue_stopped.emit()
            else:
                self.all_downloads_finished.emit()
        self._update_summary()

    def _task_display_name(self, task):
        return getattr(task, 'custom_title', None) or (task.title if getattr(task, 'title', None) and task.title != "..." else None) or getattr(task, 'url', 'Task')

    def is_retry_pending(self, task):
        return task in self._retry_timers

    @property
    def queue_busy(self):
        return bool(self.active_downloads or self.is_downloading_active or self._retry_timers)

    def _cancel_retry_timer(self, task):
        timer = self._retry_timers.pop(task, None)
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass

    def _resolve_task_save_dir(self) -> str:
        saved = str(self.settings.value('save_path', '') or '').strip() if self.settings else ''
        return saved or get_downloads_dir()

    def _estimate_task_bytes(self, task) -> int:
        raw_sz = getattr(task, '_raw_file_size_bytes', 0) or 0
        if raw_sz > 0:
            return int(raw_sz)
        info = getattr(task, 'info', None)
        badge = getattr(task, 'quality_badge', '') or getattr(task, 'custom_quality', '') or ''
        is_audio = bool(getattr(task, 'audio_only', False)) or str(badge).upper() in ('MP3', 'AUDIO')
        est = estimate_task_filesize(info, badge, is_audio=is_audio)
        return int(est) if est else 0

    def start_task(self, task):
        if task in self._workers or task in self._retry_timers:
            return
        if hasattr(task, '_stop_event'):
            task._stop_event.clear()

        max_concurrent = max(1, int(self.settings.value('parallel_downloads', 2)))
        task_name = self._task_display_name(task)
        if self.active_downloads >= max_concurrent:
            logger.info(f"[DownloadManager] Задача '{task_name}' в очереди (активно: {self.active_downloads}/{max_concurrent})")
            return

        # Защита от параллельного скачивания одинакового URL в один и тот же файл (WinError 32)
        if any(t != task and t.url == task.url and t.status == DownloadTask.Status.DOWNLOADING for t in self.tasks):
            logger.warning(f"[DownloadManager] Задача с таким же URL уже скачивается, оставляем в очереди: '{task_name}'")
            return

        # Проверка свободного места на диске перед началом загрузки
        est_bytes = self._estimate_task_bytes(task)
        save_dir = self._resolve_task_save_dir()
        has_space, req_bytes, free_bytes = check_disk_space_for_task(save_dir, est_bytes)
        if not has_space:
            req_gb = req_bytes / (1024 ** 3)
            free_gb = free_bytes / (1024 ** 3)
            err_tpl = self.translator.translate(
                'insufficient_disk_space_error',
                'Недостаточно места на диске: требуется ~{required:.2f} ГБ, доступно {free:.2f} ГБ.'
            )
            err_text = err_tpl.format(required=req_gb, free=free_gb)
            logger.warning(f"[DownloadManager] {err_text} Задача: '{task_name}'")
            task.set_error(err_text)
            self._schedule_queue_save()
            self._update_summary()
            return

        self.active_downloads += 1
        logger.info(f"[DownloadManager] Старт загрузки: '{task_name}' (активно: {self.active_downloads}/{max_concurrent})")
        task.set_status(DownloadTask.Status.DOWNLOADING)
        worker = DownloadWorker(task, self.settings, self.ffmpeg_path, self.translator)
        self._workers[task] = worker
        # A failed worker also emits finished in its finally block.
        worker.signals.finished.connect(lambda: self.on_task_finished(task, worker))
        worker.signals.error.connect(lambda error: self.on_task_error(task, error, worker))
        self.thread_pool.start(worker)
        self._update_summary()

    def on_task_finished(self, task, worker=None):
        if task not in self._workers or (worker is not None and self._workers[task] is not worker):
            return
        self._workers.pop(task)
        self.active_downloads = len(self._workers)
        task._retry_attempt = 0
        self._schedule_queue_save()
        if task.is_stop_requested() and not self.is_downloading_active:
            self._update_summary()
            return
        self._advance_queue(cancelled=task.is_stop_requested())

    def _execute_scheduled_retry(self, task):
        if task not in self._retry_timers:
            return
        self._cancel_retry_timer(task)
        cancelled = task.is_stop_requested()
        if task in self.tasks and cancelled:
            task.set_status(DownloadTask.Status.STOPPED)
            self._schedule_queue_save()
        self._advance_queue(cancelled=cancelled)

    def on_task_error(self, task, error_msg, worker=None):
        if task not in self._workers or (worker is not None and self._workers[task] is not worker):
            return
        if task.is_stop_requested():
            if getattr(task, 'recording_failed', False) and not task.is_removed:
                task.set_error(StreamResolverHelper.format_user_friendly_error(str(error_msg), self.translator))
            else:
                task.set_status(DownloadTask.Status.STOPPED)
            self.on_task_finished(task, worker)
            return
        task_name = self._task_display_name(task)
        err_str = str(error_msg)
        max_retries = min(5, max(0, int(self.settings.value('auto_retry_count', 2, type=int) or 0)))
        attempt = int(getattr(task, '_retry_attempt', 0) or 0)

        if (
            not getattr(task, 'is_removed', False)
            and attempt < max_retries
            and is_retryable_download_error(err_str)
        ):
            next_attempt = attempt + 1
            delay_sec = min(5 * (3 ** attempt), 60)
            task._retry_attempt = next_attempt
            self._workers.pop(task)
            self.active_downloads = len(self._workers)

            status_tpl = self.translator.translate(
                'auto_retry_status',
                'Сбой сети. Авто-повтор {attempt}/{max_retries} через {delay} с...'
            )
            status_msg = status_tpl.format(attempt=next_attempt, max_retries=max_retries, delay=delay_sec)
            logger.warning(f"[DownloadManager] '{task_name}': {err_str}. {status_msg}")
            self._cancel_retry_timer(task)
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(delay_sec * 1000)
            timer.timeout.connect(lambda t=task: self._execute_scheduled_retry(t))
            self._retry_timers[task] = timer
            timer.start()
            task.set_status(DownloadTask.Status.PENDING)
            task.update_progress(0, status_msg)
            self._schedule_queue_save()
            self._advance_queue()
            return

        logger.error(f"[DownloadManager] Ошибка загрузки задачи '{task_name}': {err_str}")
        friendly_err = StreamResolverHelper.format_user_friendly_error(err_str, self.translator)
        task.set_error(friendly_err)
        self.on_task_finished(task)

    def stop_all(self):
        had_retries = bool(self._retry_timers)
        for t in list(self._retry_timers.keys()):
            self._cancel_retry_timer(t)
        if not self.is_downloading_active and self.active_downloads == 0 and not had_retries:
            self._schedule_queue_save()
            return
        for task in self.tasks:
            if task.status in (DownloadTask.Status.FETCHING_INFO, DownloadTask.Status.DOWNLOADING,
                               DownloadTask.Status.PENDING, DownloadTask.Status.PROCESSING):
                task.request_stop()
                if task.status in (DownloadTask.Status.PENDING, DownloadTask.Status.FETCHING_INFO):
                    task.set_status(DownloadTask.Status.STOPPED)
                sniffer = self._sniffer_workers.pop(task, None)
                if sniffer: sniffer.cancel()
                worker = self._workers.get(task)
                if worker: worker.cancel()
        self.status_updated.emit(self.translator.translate('stopping_downloads'))
        self.is_downloading_active = False
        self.queue_stopped.emit()
        self._schedule_queue_save()
        self._update_summary()

    def remove_task(self, task):
        was_waiting = task in self._retry_timers or task.status == DownloadTask.Status.FETCHING_INFO
        self._cancel_retry_timer(task)
        if task in self.tasks:
            task.request_stop(is_removed=True)
            sniffer = self._sniffer_workers.pop(task, None)
            if sniffer: sniffer.cancel()
            worker = self._workers.get(task)
            if worker: worker.cancel()
            try:
                self.tasks.remove(task)
            except ValueError:
                pass
            self._schedule_queue_save()
            self._update_summary()
            if was_waiting and self.is_downloading_active:
                self._advance_queue(cancelled=True)

    def reorder_task(self, from_idx: int, to_idx: int) -> bool:
        """Перемещает задачу внутри очереди (для приоритетов и Drag & Drop)."""
        n = len(self.tasks)
        if not (0 <= from_idx < n) or not (0 <= to_idx < n) or from_idx == to_idx:
            return False
        task = self.tasks.pop(from_idx)
        self.tasks.insert(to_idx, task)
        self.tasks_reordered.emit()
        self._schedule_queue_save()
        self._update_summary()
        return True

    def move_task_to_top(self, task) -> bool:
        if task not in self.tasks:
            return False
        return self.reorder_task(self.tasks.index(task), 0)

    def move_task_to_bottom(self, task) -> bool:
        if task not in self.tasks:
            return False
        return self.reorder_task(self.tasks.index(task), len(self.tasks) - 1)

    def move_task_up(self, task) -> bool:
        if task not in self.tasks:
            return False
        idx = self.tasks.index(task)
        return self.reorder_task(idx, idx - 1)

    def move_task_down(self, task) -> bool:
        if task not in self.tasks:
            return False
        idx = self.tasks.index(task)
        return self.reorder_task(idx, idx + 1)

    def start_or_retry_task(self, task):
        if task.status in (DownloadTask.Status.ERROR, DownloadTask.Status.STOPPED, DownloadTask.Status.PENDING, DownloadTask.Status.COMPLETED):
            self._cancel_retry_timer(task)
            task._retry_attempt = 0
            if hasattr(task, '_stop_event'):
                task._stop_event.clear()
            task.set_status(DownloadTask.Status.PENDING)
            task.progress = 0
            task.progress_text = ""
            task.error_message = ""
            self._schedule_queue_save()
            if not self.is_downloading_active:
                self.start_all()
            else:
                self._advance_queue()

    def get_completed_tasks(self):
        return [t for t in self.tasks if
                t.status in (DownloadTask.Status.COMPLETED, DownloadTask.Status.ERROR, DownloadTask.Status.STOPPED)]

    def clear_completed(self):
        tasks = self.get_completed_tasks()
        for t in tasks:
            self.remove_task(t)
        return len(tasks)

    BATCH_QUALITY_ELIGIBLE_STATUSES = (
        DownloadTask.Status.PENDING,
        DownloadTask.Status.FETCHING_INFO,
        DownloadTask.Status.STOPPED,
        DownloadTask.Status.ERROR,
    )

    _WEB_MEDIA_DOMAINS = (
        'twitch.tv', 'youtube.com', 'youtu.be', 'kick.com',
        'rutube.ru', 'vk.com', 'tiktok.com', 'instagram.com',
    )

    def get_eligible_quality_tasks(self) -> list:
        """Возвращает еще не скачанные задачи очереди (PENDING, FETCHING_INFO, STOPPED, ERROR)."""
        return [t for t in self.tasks if t.status in self.BATCH_QUALITY_ELIGIBLE_STATUSES]

    def collect_available_batch_qualities(self) -> list:
        """Собирает доступные варианты качества из метаданных текущих задач очереди + аудио-пресеты."""
        eligible = self.get_eligible_quality_tasks()
        if not eligible:
            return []

        discovered_heights: set[int] = set()
        task_heights_map: list[tuple] = []
        known_meta_count = 0

        for task in eligible:
            info = getattr(task, 'info', None) or {}
            av_streams = getattr(task, 'available_streams', None) or info.get('available_streams')
            heights = extract_task_heights(info, av_streams)
            if heights:
                known_meta_count += 1
                discovered_heights.update(heights)
            else:
                badge = str(getattr(task, 'quality_badge', '') or getattr(task, 'custom_quality', '') or '')
                m_b = re.match(r'^(\d{3,4})p?$', badge.replace(' ▾', '').strip(), re.IGNORECASE)
                if m_b:
                    discovered_heights.add(int(m_b.group(1)))
            task_heights_map.append((task, info, heights))

        if not discovered_heights:
            discovered_heights = {2160, 1440, 1080, 720, 480, 360}

        best_total_bytes = 0
        audio_total_bytes = 0
        for _task, info, heights in task_heights_map:
            best_badge = f"{max(heights)}p" if heights else ""
            sz_best = estimate_task_filesize(info, best_badge, is_audio=False)
            if sz_best:
                best_total_bytes += sz_best
            sz_audio = estimate_task_filesize(info, "MP3", is_audio=True)
            if sz_audio:
                audio_total_bytes += sz_audio

        items = [{
            'key': 'best',
            'badge': 'Best',
            'label': self.translator.translate('batch_quality_best', 'Лучшее доступное (Best)'),
            'height': None,
            'is_audio': False,
            'is_best': True,
            'size_bytes': best_total_bytes,
            'supported_count': len(eligible),
            'known_meta_count': known_meta_count,
        }]

        for h in sorted(discovered_heights, reverse=True):
            supported_count = 0
            total_sz = 0
            for _task, info, heights in task_heights_map:
                if heights and max(heights) >= h:
                    supported_count += 1
                actual_h = resolve_nearest_height(heights, h) if heights else h
                est = estimate_task_filesize(info, f"{actual_h}p", is_audio=False)
                if est:
                    total_sz += est

            items.append({
                'key': f"{h}p",
                'badge': f"{h}p",
                'label': format_height_label(h),
                'height': h,
                'is_audio': False,
                'is_best': False,
                'size_bytes': total_sz,
                'supported_count': supported_count,
                'known_meta_count': known_meta_count,
            })

        items.append({
            'key': 'audio_only',
            'badge': 'AUDIO',
            'label': self.translator.translate('profile_audio_only', 'Только аудио (M4A / OPUS)'),
            'height': None,
            'is_audio': True,
            'is_best': False,
            'size_bytes': audio_total_bytes,
            'supported_count': len(eligible),
            'known_meta_count': known_meta_count,
        })
        items.append({
            'key': 'audio_mp3',
            'badge': 'MP3',
            'label': self.translator.translate('profile_audio_mp3', 'Только аудио (MP3)'),
            'height': None,
            'is_audio': True,
            'is_best': False,
            'size_bytes': audio_total_bytes,
            'supported_count': len(eligible),
            'known_meta_count': known_meta_count,
        })
        return items

    @staticmethod
    def _pick_stream_for_height(av_streams: dict, target_height: int | None, pick_best: bool = False):
        parsed = []
        for label, s_url in av_streams.items():
            m = re.search(r'(\d{3,4})', str(label))
            h = int(m.group(1)) if m else 0
            score = h * 10 + (5 if 'ultra' in str(label).lower() else 0)
            parsed.append((h, score, label, s_url))
        if not parsed:
            return None, None
        if pick_best or target_height is None:
            best_item = max(parsed, key=lambda x: x[1])
            return best_item[2], best_item[3]
        le_items = [p for p in parsed if p[0] <= target_height]
        chosen = max(le_items, key=lambda x: x[1]) if le_items else min(parsed, key=lambda x: x[1])
        return chosen[2], chosen[3]

    def apply_batch_quality(self, option: dict) -> int:
        """Массово применяет выбранное качество ко всем еще не скачанным задачам с фоллбэком <= target."""
        eligible = self.get_eligible_quality_tasks()
        if not eligible:
            return 0

        is_audio = bool(option.get('is_audio'))
        is_best = bool(option.get('is_best'))
        target_h = option.get('height')
        opt_key = str(option.get('key', ''))
        updated = 0

        for task in eligible:
            info = getattr(task, 'info', None) or {}
            av_streams = getattr(task, 'available_streams', None) or info.get('available_streams')
            orig_u = (getattr(task, 'original_url', '') or task.url or '').lower()
            is_web_media = any(d in orig_u for d in self._WEB_MEDIA_DOMAINS)

            if is_audio:
                audio_fmt = str(self.settings.value('audio_format', 'mp3')).upper() or 'AUDIO'
                badge = 'MP3' if opt_key == 'audio_mp3' else audio_fmt
                task.audio_only = True
                task.quality_override = opt_key
                task.quality_badge = badge
                task.custom_quality = badge
                if StreamResolverHelper.is_kodik_stream(task.url):
                    task.url = StreamResolverHelper.replace_quality(task.url, badge, is_audio=True)
            elif is_best:
                task.audio_only = False
                task.quality_override = 'best'
                if isinstance(av_streams, dict) and av_streams:
                    chosen_label, chosen_url = self._pick_stream_for_height(av_streams, None, pick_best=True)
                    badge = chosen_label or 'Best'
                    if chosen_url and not is_web_media:
                        task.url = chosen_url
                else:
                    heights = extract_task_heights(info)
                    badge = f"{max(heights)}p" if heights else 'Best'
                    if StreamResolverHelper.is_kodik_stream(task.url) and heights:
                        task.url = StreamResolverHelper.replace_quality(task.url, badge, is_audio=False)
                task.quality_badge = badge
                task.custom_quality = badge
            else:
                task.audio_only = False
                if isinstance(av_streams, dict) and av_streams:
                    chosen_label, chosen_url = self._pick_stream_for_height(av_streams, target_h, pick_best=False)
                    badge = chosen_label or f"{target_h}p"
                    task.quality_override = badge
                    if chosen_url and not is_web_media:
                        task.url = chosen_url
                else:
                    heights = extract_task_heights(info)
                    actual_h = resolve_nearest_height(heights, target_h) if heights else target_h
                    badge = f"{actual_h}p"
                    task.quality_override = badge
                    if StreamResolverHelper.is_kodik_stream(task.url):
                        task.url = StreamResolverHelper.replace_quality(task.url, badge, is_audio=False)
                task.quality_badge = badge
                task.custom_quality = badge

            est_size = estimate_task_filesize(info, task.quality_badge, is_audio=task.audio_only)
            if est_size:
                task.set_file_size(est_size, force=True)

            task.info_updated.emit()
            updated += 1

        self._update_summary()
        return updated

    def _start_custom_extractor_scan(self, url, extractor, is_from_bot=False):
        self.status_updated.emit(f"Анализ {extractor.name}...")
        worker = CustomExtractorFetchWorker(url, extractor)

        scan_dialog = None
        if not is_from_bot and getattr(extractor, 'platform_id', '') == 'animego':
            try:
                from .animego_progress_dialog import AnimeGoScanDialog
                scan_dialog = AnimeGoScanDialog(url, parent=self.parent_window)
                worker.signals.progress.connect(scan_dialog.update_progress)
                scan_dialog.cancelled.connect(worker.cancel)
            except Exception as e:
                logger.warning(f"Failed to create AnimeGoScanDialog: {e}")
                scan_dialog = None

        def on_ready(meta, ext):
            if scan_dialog and scan_dialog.isVisible():
                scan_dialog.update_progress(100, "Готово!")
                scan_dialog.accept()
            self._on_custom_extractor_ready(meta, ext, is_from_bot=is_from_bot)

        def on_error(err, ext):
            if scan_dialog and scan_dialog.isVisible():
                scan_dialog.show_error(err)
            self._on_custom_extractor_error(err, ext, is_from_bot=is_from_bot)

        worker.signals.ready.connect(lambda meta, ext=extractor: self.run_on_main(on_ready, meta, ext))
        worker.signals.error.connect(lambda err, ext=extractor: self.run_on_main(on_error, err, ext))
        self.thread_pool.start(worker)

        if scan_dialog:
            scan_dialog.exec()

    def _on_custom_extractor_error(self, err, extractor, is_from_bot=False):
        logger.error(f"[{extractor.name}] Ошибка анализа: {err}")
        self.status_updated.emit(f"Ошибка {extractor.name}: {err}")
        if is_from_bot and hasattr(self, 'bot_manager') and self.bot_manager:
            self.bot_manager.send_message(f"Ошибка анализа {extractor.name}:\n{err}")

    def _on_custom_extractor_ready(self, meta, extractor, is_from_bot=False):
        episodes = meta.get('episodes', [])
        voiceovers = meta.get('voiceovers', [])
        if episodes or (voiceovers and len(voiceovers) > 1):
            if is_from_bot:
                if hasattr(self, 'bot_manager') and self.bot_manager:
                    self.bot_manager.start_interactive_selection(
                        meta=meta,
                        on_complete=lambda voice, quality, targets, m=meta, ext=extractor: self.run_on_main(self._start_custom_extractor_from_bot, m, ext, voice, quality, targets),
                        on_cancel=lambda: self.status_updated.emit(f"Выбор {extractor.name} отменен в Telegram.")
                    )
                return

            v_list = voiceovers or [{'name': 'Оригинал', 'id': '1'}]
            s_list = meta.get('seasons', [{'name': '1 Сезон', 'id': '1'}])
            ep_list = episodes or [{'name': 'Полный выпуск / Фильм', 'id': '1', 'season_id': '1', 'episode_number': 1}]
            qualities = meta.get('available_qualities', ['1080p', '720p', '480p'])
            is_movie = meta.get('is_movie', False) and len(ep_list) <= 1

            pref_q = self.settings.value('quality_animego', '1080p')
            from .episode_dialog import EpisodeSelectionDialog
            dialog = EpisodeSelectionDialog(
                v_list,
                s_list,
                ep_list,
                qualities,
                is_movie=is_movie,
                parent=self.parent_window,
                preferred_quality=pref_q
            )
            if dialog.exec():
                selected_targets = dialog.get_selected_targets()
                selected_v = dialog.get_selected_voiceover()
                selected_q = dialog.get_selected_quality()
                if not selected_targets and is_movie:
                    selected_targets = ep_list

                if not is_from_bot and getattr(extractor, 'platform_id', '') == 'animego' and len(selected_targets) > 0:
                    from .animego_progress_dialog import AnimeGoEpisodesResolveDialog, AnimeGoEpisodesResolveWorker
                    anime_name = meta.get('safe_anime_title') or meta.get('title', 'Anime')
                    voice_name = selected_v.get('name') if selected_v else ''

                    resolve_dlg = AnimeGoEpisodesResolveDialog(
                        anime_title=anime_name,
                        total_episodes=len(selected_targets),
                        voiceover=voice_name,
                        quality=selected_q,
                        parent=self.parent_window
                    )

                    resolve_worker = AnimeGoEpisodesResolveWorker(
                        selected_targets=selected_targets,
                        extractor=extractor,
                        meta=meta,
                        selected_v=selected_v,
                        selected_q=selected_q
                    )

                    resolve_worker.signals.progress.connect(resolve_dlg.update_progress)
                    resolve_worker.signals.episode_resolved.connect(
                        lambda item: self.run_on_main(self._add_single_resolved_episode, item, meta, selected_v, selected_q, is_from_bot)
                    )

                    def on_resolve_finished(total_added):
                        if resolve_dlg.isVisible():
                            resolve_dlg.accept()
                        self._update_summary()
                        if total_added == 0:
                            self.status_updated.emit(f"Не удалось получить видеопоток для выбранных серий {extractor.name}")

                    resolve_worker.signals.finished.connect(lambda total: self.run_on_main(on_resolve_finished, total))
                    resolve_dlg.cancelled.connect(resolve_worker.cancel)

                    self.thread_pool.start(resolve_worker)
                    resolve_dlg.exec()
                else:
                    added_count = 0
                    for ep in selected_targets:
                        ep_meta = dict(meta)
                        ep_meta.update(ep)
                        ep_meta['selected_voiceover'] = selected_v
                        try:
                            direct_url, q_badge = extractor.resolve_stream(ep_meta, quality=selected_q)
                        except Exception as e:
                            logger.error(f"[{extractor.name}] Ошибка получения потока: {e}")
                            direct_url = None

                        if not direct_url:
                            logger.warning(f"[{extractor.name}] Не удалось получить прямую ссылку для серии {ep.get('name')}")
                            continue

                        self._add_single_resolved_episode({'direct_url': direct_url, 'q_badge': q_badge, 'ep': ep}, meta, selected_v, selected_q, is_from_bot)
                        added_count += 1

                    if added_count == 0:
                        self.status_updated.emit(f"Не удалось получить видеопоток для выбранных серий {extractor.name}")
                    self._update_summary()
        else:
            direct_url = meta.get('direct_url')
            if not direct_url:
                try:
                    direct_url, _ = extractor.resolve_stream(meta, quality=meta.get('quality', '1080p'))
                except Exception:
                    direct_url = None
            if not direct_url:
                self.status_updated.emit(f"Не удалось получить видео с {extractor.name}")
                if is_from_bot and hasattr(self, 'bot_manager') and self.bot_manager:
                    self.bot_manager.send_message(f"Не удалось получить видео с {extractor.name}")
                return
            task = DownloadTask(direct_url)
            task.is_from_bot = is_from_bot
            task.custom_title = meta.get('safe_anime_title')
            task.custom_quality = meta.get('quality', '1080p')
            task.thumbnail_url = meta.get('poster_url')
            if meta.get('referer'):
                task.referer = meta.get('referer')
            task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
            task.set_status(DownloadTask.Status.PENDING)
            self.tasks.append(task)
            self.task_added.emit(task)
            if task.thumbnail_url:
                self.queue_thumbnail_load(task.thumbnail_url, task)
            self._query_direct_stream_size(task)
            if is_from_bot or self.settings.value('auto_start_downloads', False, type=bool):
                self.start_task(task)
            self._update_summary()

    def _add_single_resolved_episode(self, resolved_data: dict, meta: dict, selected_v, selected_q, is_from_bot: bool):
        direct_url = resolved_data.get('direct_url') if isinstance(resolved_data, dict) else None
        if not isinstance(direct_url, str) or not direct_url.strip():
            return
        direct_url = direct_url.strip()
        if self._has_active_url(direct_url):
            return
        ep = resolved_data.get('ep', {})
        q_badge = resolved_data.get('q_badge', '')

        title = f"{meta.get('safe_anime_title') or meta.get('title', 'Anime')} - {ep.get('name', 'Серия')}"
        if selected_v and isinstance(selected_v, dict) and selected_v.get('name') and selected_v.get('name') not in ('Default', 'Оригинал'):
            title += f" [{selected_v.get('name')}]"

        task = DownloadTask(direct_url)
        task.is_from_bot = is_from_bot
        task.title = title
        task.custom_title = title
        task.series_name = meta.get('safe_anime_title') or meta.get('title', '')
        task.season_name = ep.get('season_name') or '1 Сезон'
        task.episode_name = ep.get('name', '')
        task.platform = 'AnimeGO'
        task.custom_quality = selected_q or q_badge
        task.quality_badge = selected_q or q_badge or ""
        task.thumbnail_url = meta.get('poster_url')
        ref = StreamResolverHelper.get_stream_referer(direct_url, default_referer=meta.get('referer', ''))
        if ref:
            task.referer = ref
        task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
        task.set_status(DownloadTask.Status.PENDING)
        self.tasks.append(task)
        self.task_added.emit(task)
        if task.thumbnail_url:
            self.queue_thumbnail_load(task.thumbnail_url, task)
        self._query_direct_stream_size(task)
        self._schedule_queue_save()
        if self.is_downloading_active or is_from_bot or self.settings.value('auto_start_downloads', False, type=bool):
            self.start_task(task)

    def _start_custom_extractor_from_bot(self, meta, extractor, selected_v, selected_q, selected_targets):
        class ResolveStreamsWorker(QRunnable):
            def __init__(self, dm, meta, extractor, selected_v, selected_q, targets):
                super().__init__()
                self.dm = dm
                self.meta = meta
                self.extractor = extractor
                self.selected_v = selected_v
                self.selected_q = selected_q
                self.targets = targets

            def run(self):
                added_count = 0
                for ep in self.targets:
                    ep_meta = dict(self.meta)
                    ep_meta.update(ep)
                    ep_meta['selected_voiceover'] = self.selected_v
                    try:
                        direct_url, q_badge = self.extractor.resolve_stream(ep_meta, quality=self.selected_q)
                    except Exception as e:
                        logger.error(f"[{self.extractor.name}] Ошибка получения потока: {e}")
                        direct_url = None

                    if not direct_url:
                        logger.warning(f"[{self.extractor.name}] Не удалось получить прямую ссылку для {ep.get('name')}")
                        continue

                    title = f"{self.meta.get('safe_anime_title', 'Anime')} - {ep.get('name', 'Серия')}"
                    if self.selected_v and isinstance(self.selected_v, dict) and self.selected_v.get('name') and self.selected_v.get('name') not in ('Default', 'Оригинал'):
                        title += f" [{self.selected_v.get('name')}]"

                    task = DownloadTask(direct_url)
                    task.is_from_bot = True
                    task.title = title
                    task.custom_title = title
                    task.custom_quality = self.selected_q or q_badge
                    task.quality_badge = self.selected_q or q_badge or ""
                    task.thumbnail_url = self.meta.get('poster_url')
                    ref = StreamResolverHelper.get_stream_referer(direct_url, default_referer=self.meta.get('referer', ''))
                    if ref:
                        task.referer = ref
                    task.thumbnail_load_requested.connect(self.dm.queue_thumbnail_load)
                    task.set_status(DownloadTask.Status.PENDING)
                    self.dm.run_on_main(self.dm._add_and_start_task, task)
                    self.dm._query_direct_stream_size(task)
                    added_count += 1

                if added_count == 0:
                    self.dm.status_updated.emit(f"Не удалось получить видеопоток для {self.extractor.name}")
                    if hasattr(self.dm, 'bot_manager') and self.dm.bot_manager:
                        self.dm.bot_manager.send_message(f"Не удалось получить видеопоток для {self.extractor.name}")
                self.dm._update_summary()

        worker = ResolveStreamsWorker(self, meta, extractor, selected_v, selected_q, selected_targets)
        self.thread_pool.start(worker)

    def _start_lampa_scan(self, url):
        self.status_updated.emit("Ожидаю включения плеера в браузере...")
        worker = LampaScannerWorker(url, settings=self.settings)
        worker.signals.finished.connect(lambda results, u=url: self._on_lampa_finished(u, results))
        worker.signals.status.connect(self.status_updated.emit)
        self.thread_pool.start(worker)

    def _on_lampa_finished(self, url, results):
        if results:
            new_tasks = []
            for res in results:
                if not isinstance(res, dict) or not isinstance(res.get('url'), str):
                    continue
                link = res['url'].strip()
                if not link or self._has_active_url(link):
                    continue
                task = DownloadTask(link)
                task.custom_title = res.get('title') or res.get('episode_name') or 'Video'
                task.title = task.custom_title
                if res.get('quality'):
                    task.custom_quality = res['quality']
                    task.quality_badge = res['quality']
                if res.get('poster_url'):
                    task.thumbnail_url = res['poster_url']
                task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
                self.tasks.append(task)
                self.task_added.emit(task)
                self.fetch_video_info(task)
                if task.thumbnail_url:
                    self.queue_thumbnail_load(task.thumbnail_url, task)
                new_tasks.append(task)
            self._schedule_queue_save()
            if new_tasks and self.settings.value('auto_start_downloads', False, type=bool):
                self.start_all()
        else:
            task = DownloadTask(url)
            task.set_error("Видео не включено или браузер закрыт.")
            self.tasks.append(task)
            self.task_added.emit(task)
        self._update_summary()

    def _start_kinopub_scan(self, url, existing_dialog=None, is_from_bot=False):
        self.status_updated.emit("Анализ KinoPub / Rezka...")
        if is_from_bot:
            worker = KinoPubFetchWorker(url, settings=self.settings)
            worker.signals.ready.connect(lambda meta: self._on_kinopub_meta_ready(meta, is_from_bot=True))
            worker.signals.error.connect(lambda err, u=url: self._on_kinopub_scan_error(err, None, u, is_from_bot=True))
            self.thread_pool.start(worker)
            return

        from .kinopub_dialog import KinoPubScanDialog
        dialog = existing_dialog or KinoPubScanDialog(url, parent=self.parent_window)
        worker = KinoPubFetchWorker(url, settings=self.settings)

        dialog.cancelled.connect(worker.cancel)
        worker.signals.progress.connect(dialog.set_step_progress)
        worker.signals.ready.connect(lambda meta, d=dialog: self._on_kinopub_scan_ready(meta, d))
        worker.signals.error.connect(lambda err, d=dialog, u=url: self._on_kinopub_scan_error(err, d, u, is_from_bot=False))

        if not existing_dialog:
            dialog.retry_requested.connect(lambda d=dialog, u=url: self._start_kinopub_scan(u, existing_dialog=d, is_from_bot=False))
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

        self.thread_pool.start(worker)

    def _on_kinopub_scan_ready(self, meta, dialog):
        if dialog and not dialog.is_cancelled:
            try:
                dialog.accept()
            except Exception:
                pass
        self._on_kinopub_meta_ready(meta, is_from_bot=False)

    def _on_kinopub_scan_error(self, err, dialog, url, is_from_bot=False):
        from .kinopub_dialog import format_kinopub_error
        info = format_kinopub_error(str(err))
        logger.error(f"KinoPub scan error for {url}: {err}")
        self.status_updated.emit(f"KinoPub: {info['short_status']}")
        if is_from_bot:
            if hasattr(self, 'bot_manager') and self.bot_manager:
                self.bot_manager.send_message(f"Ошибка анализа видео:\n{info['message']}")
            return
        if dialog and not dialog.is_cancelled:
            dialog.show_error(str(err))

    def _on_kinopub_meta_ready(self, meta, is_from_bot=False):
        url = meta['url']
        post_id = meta['post_id']
        voiceovers = meta['voiceovers']
        seasons = meta['seasons']
        episodes = meta['episodes']
        qualities = meta['available_qualities']
        voice_qualities = meta.get('voice_qualities', {})
        favs = meta.get('favs', '')
        is_movie = meta['is_movie']

        self._current_kinopub_poster = meta.get('poster_url')

        if is_from_bot:
            if hasattr(self, 'bot_manager') and self.bot_manager:
                self.bot_manager.start_interactive_selection(
                    meta=meta,
                    on_complete=lambda voice, quality, targets, m=meta: self.run_on_main(self._start_kinopub_from_bot, m, voice, quality, targets),
                    on_cancel=lambda: self.status_updated.emit("Выбор KinoPub отменен в Telegram.")
                )
            return

        if post_id:
            logger.info(f"[KinoPub] Открытие диалога выбора серий для '{meta.get('safe_anime_title')}' (post_id: {post_id})...")
            from .episode_dialog import EpisodeSelectionDialog
            from .kinopub_dialog import KinoPubSeriesProgressDialog
            pref_q = self.settings.value('quality_kinopub', 'best')
            dialog = EpisodeSelectionDialog(
                voiceovers,
                seasons,
                episodes,
                qualities,
                voice_qualities=voice_qualities,
                is_movie=is_movie,
                parent=self.parent_window,
                preferred_quality=pref_q
            )
            if dialog.exec():
                selected_v_obj = dialog.get_selected_voiceover()
                selected_s_obj = dialog.get_selected_season()
                selected_voice = str(selected_v_obj.get('id', ''))
                if not selected_voice:
                    selected_voice = '59'
                selected_season = str(selected_s_obj.get('id', '1'))
                selected_quality = dialog.get_selected_quality()

                safe_v_name = re.sub(r'[\\/*?:"<>|]', "", selected_v_obj.get('name', 'Default'))
                safe_s_name = re.sub(r'[\\/*?:"<>|]', "", selected_s_obj.get('name', '1 Сезон'))
                targets = dialog.get_selected_targets()

                logger.info("[KinoPub] Диалог завершился подтверждением (OK).")
                logger.info(f"[KinoPub] Параметры: Озвучка='{safe_v_name}' (ID: {selected_voice}), Сезон='{safe_s_name}', Качество='{selected_quality}', Выбрано серий={len(targets)}")

                if not targets:
                    logger.warning("[KinoPub] Список выбранных серий пуст. Загрузка отменена.")
                    self.status_updated.emit("Серии не выбраны.")
                    return

                series_worker = KinoPubSeriesWorker(
                    url=url,
                    post_id=post_id,
                    selected_voice=selected_voice,
                    selected_season=selected_season,
                    selected_quality=selected_quality,
                    safe_anime_title=meta['safe_anime_title'],
                    safe_v_name=safe_v_name,
                    safe_s_name=safe_s_name,
                    is_movie=is_movie,
                    targets=targets,
                    cookies=meta['cookies'],
                    favs=favs,
                    settings=self.settings
                )

                # Сохраняем воркер в список, чтобы Python GC не уничтожил его во время выполнения
                self._active_series_workers.append(series_worker)

                series_dialog = KinoPubSeriesProgressDialog(len(targets), parent=self.parent_window)

                series_dialog.cancel_requested.connect(series_worker.cancel)
                series_worker.signals.progress.connect(series_dialog.update_progress)
                series_worker.signals.status.connect(self.status_updated.emit)

                def on_series_success(res, w=series_worker, d=series_dialog):
                    if w in self._active_series_workers:
                        self._active_series_workers.remove(w)
                    try:
                        d.accept()
                    except Exception:
                        pass
                    self._on_kinopub_series_finished(res, is_from_bot=False)

                def on_series_failed(err, w=series_worker, d=series_dialog):
                    if w in self._active_series_workers:
                        self._active_series_workers.remove(w)
                    try:
                        d.accept()
                    except Exception:
                        pass
                    self._on_kinopub_series_error(err, is_from_bot=False)

                series_worker.signals.finished.connect(on_series_success)
                series_worker.signals.error.connect(on_series_failed)

                series_dialog.show()
                series_dialog.raise_()
                series_dialog.activateWindow()

                logger.info("[KinoPub] Запуск KinoPubSeriesWorker в пуле потоков thread_pool...")
                self.thread_pool.start(series_worker)
            else:
                logger.info("[KinoPub] Выбор серий отменен пользователем.")
                self.status_updated.emit("Выбор отменен.")
        elif meta.get('direct_url'):
            task = DownloadTask(meta['direct_url'])
            task.custom_title = meta['safe_anime_title']
            if meta.get('direct_quality'):
                task.custom_quality = meta['direct_quality']
                task.quality_badge = meta['direct_quality']
            elif meta.get('available_qualities'):
                task.custom_quality = str(meta['available_qualities'][0])
                task.quality_badge = task.custom_quality
            task.referer = meta.get('url')
            if meta.get('available_streams'):
                task.available_streams = meta['available_streams']
            if meta.get('poster_url'):
                task.thumbnail_url = meta['poster_url']
            task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
            task.set_status(DownloadTask.Status.PENDING)
            self.tasks.append(task)
            self.task_added.emit(task)
            self._schedule_queue_save()
            self._query_direct_stream_size(task)
            if task.thumbnail_url:
                self.queue_thumbnail_load(task.thumbnail_url, task)
            if is_from_bot or self.settings.value('auto_start_downloads', False, type=bool):
                self.start_task(task)
            self._update_summary()
        else:
            task = DownloadTask(url)
            task.set_error("Видео не найдено.")
            self.tasks.append(task)
            self.task_added.emit(task)
            self._update_summary()

    def _start_kinopub_from_bot(self, meta, selected_v_obj, selected_quality, targets):
        url = meta['url']
        post_id = meta.get('post_id')
        seasons = meta.get('seasons', [])
        is_movie = meta.get('is_movie', False)
        selected_voice = str(selected_v_obj.get('id', '59') if isinstance(selected_v_obj, dict) else selected_v_obj or '59')
        safe_v_name = re.sub(r'[\\/*?:"<>|]', "", selected_v_obj.get('name', 'Default') if isinstance(selected_v_obj, dict) else 'Default')
        safe_s_name = re.sub(r'[\\/*?:"<>|]', "", seasons[0].get('name', '1 Сезон') if seasons else '1 Сезон')
        selected_season = str(seasons[0].get('id', '1') if seasons else '1')

        if post_id:
            logger.info(f"[KinoPub-Bot] Запуск сбора ссылок: '{meta.get('safe_anime_title')}', озвучка: {safe_v_name}, серий: {len(targets)}")
            self.status_updated.emit(f"KinoPub: сбор ссылок для {len(targets)} серий...")
            series_worker = KinoPubSeriesWorker(
                url=url,
                post_id=post_id,
                selected_voice=selected_voice,
                selected_season=selected_season,
                selected_quality=selected_quality,
                safe_anime_title=meta['safe_anime_title'],
                safe_v_name=safe_v_name,
                safe_s_name=safe_s_name,
                is_movie=is_movie,
                targets=targets,
                cookies=meta.get('cookies', []),
                favs=meta.get('favs', ''),
                settings=self.settings
            )
            self._active_series_workers.append(series_worker)

            def on_series_success(res, w=series_worker):
                if w in self._active_series_workers:
                    self._active_series_workers.remove(w)
                self.run_on_main(self._on_kinopub_series_finished, res, True)

            def on_series_failed(err, w=series_worker):
                if w in self._active_series_workers:
                    self._active_series_workers.remove(w)
                self.run_on_main(self._on_kinopub_series_error, err, True)

            series_worker.signals.finished.connect(on_series_success)
            series_worker.signals.error.connect(on_series_failed)
            self.thread_pool.start(series_worker)
        elif meta.get('direct_url'):
            task = DownloadTask(meta['direct_url'])
            task.is_from_bot = True
            task.custom_title = meta.get('safe_anime_title')
            task.custom_quality = selected_quality or meta.get('direct_quality') or '1080p'
            task.quality_badge = task.custom_quality
            task.referer = meta.get('url')
            if meta.get('poster_url'):
                task.thumbnail_url = meta['poster_url']
            self.run_on_main(self._add_and_start_task, task)

    def _on_kinopub_series_finished(self, results, is_from_bot=False):
        logger.info(f"[KinoPub] Завершение сбора серий: получено {len(results) if results else 0} рабочих ссылок.")
        if results:
            poster = getattr(self, '_current_kinopub_poster', None)
            new_tasks = []
            for res in results:
                if not isinstance(res, dict) or not isinstance(res.get('url'), str):
                    continue
                link = res['url'].strip()
                if not link or self._has_active_url(link):
                    continue
                task = DownloadTask(link)
                task.is_from_bot = is_from_bot
                task.custom_title = res.get('title') or res.get('episode_name') or 'Video'
                task.title = task.custom_title
                if res.get('series_name'):
                    task.series_name = res['series_name']
                if res.get('season_name'):
                    task.season_name = res['season_name']
                if res.get('episode_name'):
                    task.episode_name = res['episode_name']
                if res.get('platform'):
                    task.platform = res['platform']
                if res.get('quality'):
                    task.custom_quality = res['quality']
                    task.quality_badge = res['quality']
                if res.get('referer'):
                    task.referer = res['referer']
                if res.get('available_streams'):
                    task.available_streams = res['available_streams']
                if poster:
                    task.thumbnail_url = poster
                task.thumbnail_load_requested.connect(self.queue_thumbnail_load)
                task.set_status(DownloadTask.Status.PENDING)
                self.tasks.append(task)
                self.task_added.emit(task)
                self._query_direct_stream_size(task)
                if task.thumbnail_url:
                    self.queue_thumbnail_load(task.thumbnail_url, task)
                new_tasks.append(task)
                logger.info(f"[KinoPub] Добавлена серия в очередь: '{task.custom_title}' [{task.quality_badge}]")

            self._schedule_queue_save()
            self.status_updated.emit(self.translator.translate('episodes_added').format(count=len(new_tasks)))
            if new_tasks:
                if self.is_downloading_active:
                    self._advance_queue()
                elif is_from_bot or self.settings.value('auto_start_downloads', False, type=bool):
                    self.start_all()
        else:
            logger.warning("[KinoPub] Список серий пуст, ни одна ссылка не была получена.")
            self.status_updated.emit("Не удалось получить ссылки на серии.")
            if is_from_bot and hasattr(self, 'bot_manager') and self.bot_manager:
                self.bot_manager.send_message("Не удалось получить ссылки на выбранные серии.")
            elif self.parent_window:
                QMessageBox.warning(self.parent_window, "KinoPub", "Не удалось получить рабочие ссылки на выбранные серии.")
        self._update_summary()

    def _on_kinopub_series_error(self, err, is_from_bot=False):
        logger.error(f"[KinoPub] Ошибка сбора ссылок на серии: {err}")
        self.status_updated.emit(f"Ошибка получения серий: {err}")
        if is_from_bot and hasattr(self, 'bot_manager') and self.bot_manager:
            self.bot_manager.send_message(f"Ошибка KinoPub / Rezka:\n{err}")
        elif self.parent_window:
            QMessageBox.critical(self.parent_window, "Ошибка KinoPub / Rezka", f"Не удалось получить ссылки на серии:\n\n{err}")
        self._update_summary()
