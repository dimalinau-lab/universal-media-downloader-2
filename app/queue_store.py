import json
import logging
import os
import re
import shutil

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

logger = logging.getLogger(__name__)

_TEMP_SUFFIXES = ('.part', '.ytdl', '.aria2', '.temp.mp4', '.temp.mkv', '.temp.webm', '.temp.m4a', '.temp.mp3')
_TEMP_FRAG_RE = re.compile(r'\.part-frag\d+', re.IGNORECASE)

_NON_RETRYABLE_PATTERNS = (
    'остановлено',
    'cancelled',
    'canceled',
    'widevine',
    'playready',
    'fairplay',
    'drm',
    'private video',
    'приватное видео',
    'video unavailable',
    'видео недоступно',
    'this video has been removed',
    'this clip was deleted',
    'this video was deleted',
    'cannot parse data',
    'видео удалено',
    'sign in to confirm',
    'login required',
    'only available for registered users',
    'ip address is blocked',
    'no video could be found in this tweet',
    'empty media response',
    'http error 400',
    '400 client error',
    '400 bad request',
    'conflicting range',
    'is not currently live',
    'channel is offline',
    'stream is offline',
    'members-only',
    'copyright',
    'account associated with this video has been terminated',
    'geo-restricted',
    'not available in your country',
    'http error 403',
    'status 403',
    '403 forbidden',
    'http error 404',
    'status 404',
    '404 not found',
    'http error 410',
    'status 410',
    'недостаточно места',
    'no space left',
    'disk full',
)


def serialize_queue_tasks(tasks) -> list[dict]:
    """Сериализует незавершенные задачи очереди для сохранения в queue.json."""
    items: list[dict] = []
    for task in tasks or []:
        if getattr(task, 'is_removed', False):
            continue
        status_obj = getattr(task, 'status', None)
        status_val = getattr(status_obj, 'value', str(status_obj or 'pending'))
        if status_val == 'completed':
            continue

        # Активные/промежуточные состояния при восстановлении переводятся в pending
        restored_status = 'pending' if status_val in ('downloading', 'processing', 'fetching_info') else status_val
        time_range = getattr(task, 'time_range', None)
        tr_val = list(time_range) if isinstance(time_range, (tuple, list)) and len(time_range) == 2 else None

        info = getattr(task, 'info', None) or {}
        items.append({
            'refresh_live': info.get('is_live') is True or info.get('live_status') == 'is_live',
            'url': getattr(task, 'url', '') or '',
            'original_url': getattr(task, 'original_url', '') or '',
            'title': getattr(task, 'title', '...') or '...',
            'custom_title': getattr(task, 'custom_title', None),
            'platform': getattr(task, 'platform', 'Unknown') or 'Unknown',
            'status': restored_status,
            'quality_badge': getattr(task, 'quality_badge', '') or '',
            'custom_quality': getattr(task, 'custom_quality', None),
            'quality_override': getattr(task, 'quality_override', None),
            'audio_only': bool(getattr(task, 'audio_only', False)),
            'thumbnail_url': getattr(task, 'thumbnail_url', None),
            'time_range': tr_val,
            'time_range_str': getattr(task, 'time_range_str', '') or '',
            'series_name': getattr(task, 'series_name', '') or '',
            'season_name': getattr(task, 'season_name', '') or '',
            'episode_name': getattr(task, 'episode_name', '') or '',
            'error_message': getattr(task, 'error_message', '') or '' if restored_status == 'error' else '',
            'file_size_str': getattr(task, 'file_size_str', '') or '',
            'raw_file_size_bytes': getattr(task, '_raw_file_size_bytes', 0) or 0,
            'is_direct_stream': bool(getattr(task, 'is_direct_stream', False)),
            'referer': getattr(task, 'referer', None),
            'available_streams': dict(getattr(task, 'available_streams', None) or {}),
        })
    return items


def save_queue_file(path: str, tasks) -> bool:
    """Атомарно сохраняет список незавершенных задач очереди на диск."""
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = serialize_queue_tasks(tasks)
        tmp_path = f"{path}.tmp.{os.getpid()}"
        if _orjson is not None:
            raw_bytes = _orjson.dumps(payload, option=_orjson.OPT_INDENT_2)
            with open(tmp_path, 'wb') as f:
                f.write(raw_bytes)
        else:
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
        return True
    except Exception as e:
        logger.warning(f"[QueueStore] Не удалось сохранить очередь в {path}: {e}")
        return False


def load_queue_file(path: str) -> list[dict]:
    """Безопасно загружает сохраненную очередь из JSON-файла."""
    if not path or not os.path.isfile(path):
        return []
    try:
        if _orjson is not None:
            with open(path, 'rb') as f:
                data = _orjson.loads(f.read())
        else:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict) and item.get('url')]
    except Exception as e:
        logger.warning(f"[QueueStore] Не удалось прочитать очередь из {path}: {e}")
        return []


def is_retryable_download_error(error_msg: str) -> bool:
    """Определяет, имеет ли смысл автоматически повторять загрузку после ошибки."""
    msg = (error_msg or '').strip().lower()
    if not msg:
        return True
    for pat in _NON_RETRYABLE_PATTERNS:
        if pat in msg:
            return False
    return True


def check_disk_space_for_task(
    save_path: str,
    estimated_bytes: int | float | None,
    margin_bytes: int = 100 * 1024 * 1024,
) -> tuple[bool, int, int]:
    """
    Проверяет достаточность свободного места на диске перед началом скачивания.
    Возвращает (has_enough, required_bytes, free_bytes).
    """
    if not save_path or not estimated_bytes or estimated_bytes <= 0:
        return True, 0, 0

    check_dir = os.path.abspath(save_path)
    while check_dir and not os.path.exists(check_dir):
        parent = os.path.dirname(check_dir)
        if parent == check_dir:
            break
        check_dir = parent

    if not check_dir or not os.path.exists(check_dir):
        return True, 0, 0

    try:
        free_bytes = int(shutil.disk_usage(check_dir).free)
        required_bytes = int(estimated_bytes) + int(margin_bytes)
        return free_bytes >= required_bytes, required_bytes, free_bytes
    except OSError:
        return True, 0, 0


def _is_temp_download_filename(filename: str) -> bool:
    lower = (filename or '').lower()
    if any(lower.endswith(sfx) for sfx in _TEMP_SUFFIXES):
        return True
    return bool(_TEMP_FRAG_RE.search(lower))


def cleanup_temp_download_files(
    directory: str,
    active_prefixes: set[str] | None = None,
) -> tuple[int, int]:
    """
    Удаляет осиротевшие временные файлы загрузок (.part, .ytdl, .part-Frag*, .temp.*)
    в указанной директории и ее непосредственных подпапках.
    Возвращает (removed_count, freed_bytes).
    """
    if not directory or not os.path.isdir(directory):
        return 0, 0

    prefixes = [p.lower() for p in (active_prefixes or set()) if p]
    removed_count = 0
    freed_bytes = 0

    def _scan_dir(target_dir: str, recurse: bool):
        nonlocal removed_count, freed_bytes
        try:
            with os.scandir(target_dir) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        if recurse:
                            _scan_dir(entry.path, recurse=False)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    name = entry.name
                    if not _is_temp_download_filename(name):
                        continue
                    name_l = name.lower()
                    if any(name_l.startswith(pfx) for pfx in prefixes):
                        continue
                    try:
                        sz = entry.stat(follow_symlinks=False).st_size
                        os.remove(entry.path)
                        removed_count += 1
                        freed_bytes += sz
                    except OSError:
                        pass
        except OSError:
            pass

    _scan_dir(directory, recurse=True)
    return removed_count, freed_bytes
