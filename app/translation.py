import os
import json
import logging
from typing import ClassVar
from PyQt6.QtCore import QObject, pyqtSignal

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

logger = logging.getLogger(__name__)


class Translator(QObject):
    language_changed = pyqtSignal()
    _cache: ClassVar[dict] = {}

    def __init__(self, project_root=None, parent=None):
        super().__init__(parent)
        if not project_root:
            here = os.path.dirname(os.path.abspath(__file__))
            if os.path.exists(os.path.join(here, 'assets')):
                self.project_root = here
            else:
                self.project_root = os.path.abspath(os.path.join(here, '..'))
        else:
            self.project_root = project_root
        self.current_language = 'ru'
        self.translations = {}
        self.load_translations()

    def _read_json(self, path, silent_if_missing=False):
        if os.path.exists(path):
            try:
                if _orjson is not None:
                    with open(path, 'rb') as f:
                        return _orjson.loads(f.read())
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f'Ошибка чтения файла перевода: {path} - {e}')
        elif not silent_if_missing:
            logger.warning(f'Не найден файл перевода: {path}')
        return {}

    def load_translations(self):
        if self.current_language in self._cache:
            self.translations = self._cache[self.current_language]
            return

        candidates = [
            os.path.join(self.project_root, 'assets', 'locales', f'{self.current_language}.json'),
            os.path.join(self.project_root, 'assets', f'{self.current_language}.json'),
        ]
        data = {}
        for p in candidates:
            data = self._read_json(p, silent_if_missing=True)
            if data:
                break
        if not data:
            for fp in [
                os.path.join(self.project_root, 'assets', 'locales', 'en.json'),
                os.path.join(self.project_root, 'assets', 'en.json'),
            ]:
                data = self._read_json(fp, silent_if_missing=True)
                if data:
                    break
        if not data:
            logger.warning(f'Не удалось загрузить ни один файл перевода для языка: {self.current_language}')
        self.translations = data or {}
        self._cache[self.current_language] = self.translations

    def translate(self, key: str, fallback: str = None) -> str:
        if not isinstance(key, str):
            return fallback or str(key)
        if key in self.translations:
            return self.translations[key]
        lk = key.lower()
        if lk in self.translations:
            return self.translations[lk]
        return fallback or key

    def set_language(self, language_code: str):
        if self.current_language != language_code:
            self.current_language = language_code
            self.load_translations()
            self.language_changed.emit()
        else:
            self.load_translations()
