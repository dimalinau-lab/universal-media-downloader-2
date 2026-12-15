import sys
import os
import json
import zipfile
import logging
import shutil
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                             QFileDialog, QGridLayout, QLabel, QComboBox,
                             QMessageBox, QApplication, QToolTip)
from PyQt6.QtCore import Qt, QTimer, QSettings, QThread, pyqtSignal, QObject, QEvent
from PyQt6.QtGui import QPixmap, QCursor, QColor
from qfluentwidgets import (SwitchButton, ComboBox, SpinBox, DoubleSpinBox, RadioButton,
                             PushButton, BodyLabel, SubtitleLabel, FluentIcon,
                             SingleDirectionScrollArea, IconWidget, LineEdit)
from .translation import Translator
from .file_status import FileStatusLabel
from .default_browser import DefaultBrowserRow
from .theme_manager import ThemeManager
from .ui_components import AccordionSectionCard

logger = logging.getLogger(__name__)


def export_app_backup(settings: QSettings, data_dir: str, zip_path: str) -> tuple[bool, str]:
    """Экспортирует настройки QSettings, историю (history.json) и archive.txt в ZIP-архив."""
    try:
        settings_dump = {}
        for key in settings.allKeys():
            val = settings.value(key)
            if isinstance(val, (bool, int, float, str, list)):
                settings_dump[key] = val
            elif val is not None:
                settings_dump[key] = str(val)

        with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('settings_backup.json', json.dumps(settings_dump, ensure_ascii=False, indent=2))
            if data_dir and os.path.isdir(data_dir):
                for fname in ('history.json', 'archive.txt', 'queue.json'):
                    fpath = os.path.join(data_dir, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, fname)
        return True, zip_path
    except Exception as e:
        logger.error(f"Ошибка экспорта резервной копии: {e}")
        return False, str(e)


def import_app_backup(settings: QSettings, data_dir: str, zip_path: str, manager=None) -> tuple[bool, int]:
    """В приложении добавляет задачи к живой очереди, при автономном импорте восстанавливает файл."""
    try:
        restored_keys = 0
        with zipfile.ZipFile(zip_path, 'r') as zf:
            names = set(zf.namelist())
            entries = None
            if 'queue.json' in names:
                entries = json.loads(zf.read('queue.json'))
                if not isinstance(entries, list) or not all(
                    isinstance(item, dict) and isinstance(item.get('url'), str) and item['url'].strip()
                    and item.get('status', 'pending') in ('pending', 'error', 'stopped')
                    and isinstance(item.get('raw_file_size_bytes', 0), (int, float))
                    for item in entries
                ):
                    raise ValueError('Invalid queue.json')
            if 'settings_backup.json' in names:
                raw = zf.read('settings_backup.json').decode('utf-8')
                data = json.loads(raw)
                if isinstance(data, dict):
                    for k, v in data.items():
                        settings.setValue(str(k), v)
                        restored_keys += 1
                    settings.sync()

            if data_dir:
                os.makedirs(data_dir, exist_ok=True)
                files = ['history.json', 'archive.txt']
                if manager is None:
                    files.append('queue.json')
                for fname in files:
                    if fname in names:
                        target = os.path.join(data_dir, fname)
                        tmp_target = f"{target}.tmp.{os.getpid()}"
                        with open(tmp_target, 'wb') as out_f:
                            out_f.write(zf.read(fname))
                        os.replace(tmp_target, target)
            if entries is not None and manager is not None:
                manager.restore_queue(entries)
                if not manager.save_queue():
                    raise OSError('Could not persist imported queue')
        return True, restored_keys
    except Exception as e:
        logger.error(f"Ошибка импорта резервной копии: {e}")
        return False, 0

SPEED_PRESETS = [
    (0, "speed_unlimited", "Без ограничений"),
    (256 * 1024, None, "256 КБ/с"),
    (512 * 1024, None, "512 КБ/с"),
    (1024 * 1024, None, "1 МБ/с"),
    (2 * 1024 * 1024, None, "2 МБ/с"),
    (3 * 1024 * 1024, None, "3 МБ/с"),
    (5 * 1024 * 1024, None, "5 МБ/с"),
    (8 * 1024 * 1024, None, "8 МБ/с"),
    (10 * 1024 * 1024, None, "10 МБ/с"),
    (15 * 1024 * 1024, None, "15 МБ/с"),
    (20 * 1024 * 1024, None, "20 МБ/с"),
    (30 * 1024 * 1024, None, "30 МБ/с"),
    (50 * 1024 * 1024, None, "50 МБ/с"),
    (100 * 1024 * 1024, None, "100 МБ/с"),
    (200 * 1024 * 1024, None, "200 МБ/с"),
    (-1, "speed_custom", "Своё значение..."),
]

PLATFORM_QUALITY_KEYS = {
    'YouTube': 'quality_youtube',
    'RuTube': 'quality_rutube',
    'TikTok': 'quality_tiktok',
    'Instagram': 'quality_instagram',
    'VK': 'quality_vk',
    'PornHub': 'quality_pornhub',
    'Facebook': 'quality_facebook',
    'X (Twitter)': 'quality_x_twitter',
    'Kinopoisk': 'quality_kinopoisk',
    'KinoPub / Rezka': 'quality_kinopub',
    'KinoPub': 'quality_kinopub',
    'AnimeGO': 'quality_animego',
    'Lampa (vi3000)': 'quality_lampa',
    'Twitch': 'quality_twitch',
    'Kick': 'quality_kick',
    'Pinterest': 'quality_pinterest',
}

_PLATFORM_PIXMAP_CACHE: dict[str, QPixmap] = {}
_LOGOS_DIR = os.path.join(os.path.dirname(__file__), '..', 'assets', 'logos')
_LOGO_FNAME_MAP = {
    'YouTube': 'youtube.png',
    'RuTube': 'rutube.png',
    'TikTok': 'tiktok.png',
    'Instagram': 'instagram.png',
    'VK': 'vk.png',
    'PornHub': 'pornhub.png',
    'Facebook': 'facebook.png',
    'X (Twitter)': 'x_(twitter).png',
    'Kinopoisk': 'kinopoisk.png',
    'KinoPub / Rezka': 'hdrezka.png',
    'KinoPub': 'hdrezka.png',
    'AnimeGO': 'animego.png',
    'Lampa (vi3000)': 'lampa.png',
    'Twitch': 'twitch.png',
    'Kick': 'kick.png',
    'Pinterest': 'pinterest.png',
}


class DelayedToolTipFilter(QObject):
    """Обеспечивает задержку появления всплывающей подсказки (~1.8-2 сек) при наведении курсора"""
    def __init__(self, delay_ms=1800, parent=None):
        super().__init__(parent)
        self.delay_ms = delay_ms
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._target_widget = None
        self._tooltip_text = ""

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype == QEvent.Type.ToolTip:
            tip = watched.toolTip()
            if tip:
                self._target_widget = watched
                self._tooltip_text = tip
                self._timer.stop()
                self._timer.start(self.delay_ms)
            return True
        elif etype in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel, QEvent.Type.FocusOut):
            self._timer.stop()
            QToolTip.hideText()
            self._target_widget = None
        elif etype == QEvent.Type.MouseMove:
            if self._target_widget != watched:
                self._timer.stop()
                QToolTip.hideText()
                self._target_widget = None
        return super().eventFilter(watched, event)

    def _on_timeout(self):
        if self._target_widget and self._tooltip_text:
            pos = QCursor.pos()
            under = QApplication.widgetAt(pos)
            if under and (under == self._target_widget or self._target_widget.isAncestorOf(under) or under.isAncestorOf(self._target_widget)):
                QToolTip.showText(pos, self._tooltip_text, self._target_widget)


class CookieTestThread(QThread):
    result_ready = pyqtSignal(bool, str)

    def __init__(self, browser, parent=None):
        super().__init__(parent)
        self.browser = browser

    def run(self):
        try:
            from .browser_cookies import extract_cookies_live, BROWSER_DEFINITIONS
            cookies = extract_cookies_live(self.browser)
            count = len(cookies)
            b_name = BROWSER_DEFINITIONS.get(self.browser, {}).get('name', self.browser.capitalize())
            if count > 0:
                self.result_ready.emit(True, f"Успешно! Найдено и расшифровано {count} cookies в {b_name}.")
            else:
                msg = f"Файл cookies в {b_name} заблокирован запущенным браузером или не найден. Закройте браузер или укажите файл cookies.txt (пункт «Файл cookie»)."
                self.result_ready.emit(False, msg)
        except Exception as e:
            self.result_ready.emit(False, f"Не удалось прочитать: {e}")


class PingTestThread(QThread):
    result_ready = pyqtSignal(str)

    def run(self):
        import time
        import requests
        sites = [
            ("YouTube", "https://www.youtube.com"),
            ("VK Video", "https://vk.com"),
            ("RuTube", "https://rutube.ru"),
            ("KinoPub/Rezka", "https://kinopub.me"),
        ]
        results = []
        for name, url in sites:
            try:
                t0 = time.time()
                requests.get(url, timeout=4, headers={'User-Agent': 'Mozilla/5.0'})
                latency = int((time.time() - t0) * 1000)
                color = "#107c41" if latency < 600 else ("#d97706" if latency < 1200 else "#d83b01")
                results.append(f'<b>{name}:</b> <span style="color:{color}; font-weight:600;">{latency} мс</span>')
            except Exception:
                results.append(f'<b>{name}:</b> <span style="color:#d83b01; font-weight:600;">недоступен</span>')
        self.result_ready.emit(" &nbsp;•&nbsp; ".join(results))


class SettingsTab(QWidget):
    def __init__(self, translator: Translator, parent=None):
        super().__init__(parent)
        self.translator = translator
        self.parent_window = parent
        self.settings = parent.settings
        self._option_keys = []
        self.available_browsers = []
        self.detect_available_browsers()
        self.initUI()
        self.translator.language_changed.connect(self.update_translations)

    def detect_available_browsers(self):
        try:
            from .browser_cookies import detect_installed_browsers
            installed = detect_installed_browsers()
            self.available_browsers = [('none', 'Отключено')] + installed
        except Exception:
            self.available_browsers = [('none', 'Отключено')]

    def initUI(self):
        # Фильтр для задержки появления тултипов (~1.8-2 секунды)
        self.delayed_tooltip_filter = DelayedToolTipFilter(delay_ms=1800, parent=self)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(18, 14, 18, 14)
        outer_layout.setSpacing(10)

        # Компактная шапка настроек и управление аккордеонами
        top_header = QHBoxLayout()
        top_header.setSpacing(8)

        self.settings_title_lbl = SubtitleLabel(
            self.translator.translate('settings_page_title', 'Настройки'),
            self
        )
        self.settings_title_lbl.setObjectName('PageTitle')
        top_header.addWidget(self.settings_title_lbl)
        top_header.addStretch(1)

        self.btn_expand_all = PushButton(
            self.translator.translate('settings_expand_all', 'Развернуть все'),
            self
        )
        self.btn_expand_all.setFixedHeight(30)
        self.btn_expand_all.clicked.connect(self.expand_all_sections)
        top_header.addWidget(self.btn_expand_all)

        self.btn_collapse_all = PushButton(
            self.translator.translate('settings_collapse_all', 'Свернуть все'),
            self
        )
        self.btn_collapse_all.setFixedHeight(30)
        self.btn_collapse_all.clicked.connect(self.collapse_all_sections)
        top_header.addWidget(self.btn_collapse_all)

        outer_layout.addLayout(top_header)

        # Скролл-область Fluent UI: предотвращает сжатие и наложение элементов
        self.scroll_area = SingleDirectionScrollArea(orient=Qt.Orientation.Vertical, parent=self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.enableTransparentBackground()
        self.scroll_area.setStyleSheet("SingleDirectionScrollArea, QScrollArea { border: none; background: transparent; }")

        # Внутренний виджет, растягивающийся на полную высоту содержимого
        self.scroll_content = QWidget()
        self.scroll_content.setObjectName('SettingsScrollContent')
        self.scroll_content.setStyleSheet("#SettingsScrollContent { background: transparent; }")

        main_layout = QVBoxLayout(self.scroll_content)
        main_layout.setContentsMargins(0, 4, 6, 16)
        main_layout.setSpacing(10)
        main_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.accordion_sections: dict[str, AccordionSectionCard] = {}

        # 7 сворачиваемых карточек-аккордеонов настроек
        self.create_download_storage_settings(main_layout)
        self.create_formats_codecs_settings(main_layout)
        self.create_quality_settings(main_layout)
        self.create_sniffer_settings(main_layout)
        self.create_cookies_settings(main_layout)
        self.create_diagnostics_settings(main_layout)
        self.create_general_settings(main_layout)

        self.scroll_area.setWidget(self.scroll_content)
        outer_layout.addWidget(self.scroll_area, 1)

        self.update_translations()
        self.connect_signals()
        self.load_settings()

    def _create_accordion_section(
        self,
        section_key: str,
        title_key: str,
        default_title: str,
        icon: FluentIcon,
        default_expanded: bool = False,
    ) -> AccordionSectionCard:
        expanded = self.settings.value(f'settings_accordion/{section_key}', default_expanded, type=bool)
        card = AccordionSectionCard(
            section_key=section_key,
            title=self.translator.translate(title_key, default_title),
            icon=icon,
            expanded=expanded,
            settings=self.settings,
            parent=self,
        )
        card.setProperty('title_key', title_key)
        card.setProperty('default_title', default_title)
        self.accordion_sections[section_key] = card
        return card

    def expand_all_sections(self):
        """Разворачивает все секции настроек."""
        for card in self.accordion_sections.values():
            card.set_expanded(True)

    def collapse_all_sections(self):
        """Сворачивает все секции настроек, сохраняя значения."""
        for card in self.accordion_sections.values():
            card.set_expanded(False)

    def _apply_tooltip(self, widget, key: str):
        if widget and key:
            widget.setProperty("tooltip_key", key)
            widget.setToolTip(self.translator.translate(key))
            widget.installEventFilter(self.delayed_tooltip_filter)

    def create_download_storage_settings(self, layout):
        card = self._create_accordion_section(
            'download_storage',
            'download_storage_settings',
            'Загрузка и хранилище',
            FluentIcon.FOLDER,
            default_expanded=True,
        )
        v_layout = card.content_layout()

        # Путь сохранения
        save_path_layout = QHBoxLayout()
        self.save_path_lbl_title = BodyLabel()
        self.save_path_lbl_title.setProperty("text_key", "select_save_folder")
        self.save_path_lbl_title.setText(self.translator.translate("select_save_folder", "Папка сохранения"))

        self.save_path_lbl = BodyLabel()
        self.save_path_lbl.setObjectName('ActionLinkLabel')
        self.save_path_lbl.setOpenExternalLinks(True)
        self.save_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.save_path_lbl.setStyleSheet("color: #005fb8;")

        self.save_path_btn = PushButton(self.translator.translate("settings_change_path"))
        self.save_path_btn.setProperty("text_key", "settings_change_path")
        self.save_path_btn.setIcon(FluentIcon.FOLDER)

        save_path_layout.addWidget(self.save_path_lbl_title)
        save_path_layout.addSpacing(10)
        save_path_layout.addWidget(self.save_path_lbl, 1)
        save_path_layout.addWidget(self.save_path_btn)
        v_layout.addLayout(save_path_layout)

        self._apply_tooltip(self.save_path_lbl_title, "settings_tip_save")
        self._apply_tooltip(self.save_path_lbl, "settings_tip_save")
        self._apply_tooltip(self.save_path_btn, "settings_tip_save")

        # Автоматический старт загрузки
        autostart_layout = QHBoxLayout()
        self.auto_start_label = BodyLabel()
        self.auto_start_label.setProperty("text_key", "auto_start_downloads")
        self.auto_start_label.setText(self.translator.translate("auto_start_downloads", "Автоматически начинать скачивание"))
        self.auto_start_checkbox = SwitchButton()
        autostart_layout.addWidget(self.auto_start_label)
        autostart_layout.addStretch()
        autostart_layout.addWidget(self.auto_start_checkbox)
        v_layout.addLayout(autostart_layout)

        self._apply_tooltip(self.auto_start_label, "settings_tip_autostart")
        self._apply_tooltip(self.auto_start_checkbox, "settings_tip_autostart")

        # Ограничение скорости
        speed_layout = QHBoxLayout()
        self.speed_label = BodyLabel()
        self.speed_label.setProperty("text_key", "speed_limit")
        self.speed_label.setText(self.translator.translate("speed_limit", "Ограничение скорости"))
        self.speed_combo = ComboBox()
        self.speed_combo.setFixedWidth(170)
        self.populate_speed_presets()
        speed_layout.addWidget(self.speed_label)
        speed_layout.addStretch()
        speed_layout.addWidget(self.speed_combo)
        v_layout.addLayout(speed_layout)

        self._apply_tooltip(self.speed_label, "settings_tip_speed")
        self._apply_tooltip(self.speed_combo, "settings_tip_speed")

        # Кастомная скорость (показывается при выборе "Своё значение...")
        self.custom_speed_widget = QWidget()
        custom_speed_layout = QHBoxLayout(self.custom_speed_widget)
        custom_speed_layout.setContentsMargins(20, 0, 0, 0)
        custom_speed_layout.setSpacing(10)

        custom_lbl = BodyLabel(self.translator.translate("settings_custom_speed"))
        custom_lbl.setProperty("text_key", "settings_custom_speed")
        self.custom_speed_spin = DoubleSpinBox()
        self.custom_speed_spin.setRange(0.1, 9999.0)
        self.custom_speed_spin.setValue(10.0)
        self.custom_speed_spin.setSingleStep(1.0)
        self.custom_speed_spin.setDecimals(1)
        self.custom_speed_spin.setFixedWidth(110)

        self.custom_speed_unit = ComboBox()
        self.custom_speed_unit.setFixedWidth(90)
        self._add_option(self.custom_speed_unit, "settings_mb_sec", "MB")
        self._add_option(self.custom_speed_unit, "settings_kb_sec", "KB")

        custom_speed_layout.addWidget(custom_lbl)
        custom_speed_layout.addStretch()
        custom_speed_layout.addWidget(self.custom_speed_spin)
        custom_speed_layout.addWidget(self.custom_speed_unit)
        v_layout.addWidget(self.custom_speed_widget)
        self.custom_speed_widget.setVisible(False)

        # Параллельные загрузки (одновременные задачи)
        parallel_layout = QHBoxLayout()
        self.parallel_label = BodyLabel()
        self.parallel_label.setProperty("text_key", "parallel_downloads")
        self.parallel_label.setText(self.translator.translate("parallel_downloads", "Параллельные загрузки"))
        self.parallel_downloads_spin = SpinBox()
        self.parallel_downloads_spin.setRange(1, 10)
        self.parallel_downloads_spin.setFixedWidth(140)
        parallel_layout.addWidget(self.parallel_label)
        parallel_layout.addStretch()
        parallel_layout.addWidget(self.parallel_downloads_spin)
        v_layout.addLayout(parallel_layout)

        self._apply_tooltip(self.parallel_label, "settings_tip_parallel")
        self._apply_tooltip(self.parallel_downloads_spin, "settings_tip_parallel")

        # Автоматический повтор при сбое сети
        retry_layout = QHBoxLayout()
        self.auto_retry_label = BodyLabel()
        self.auto_retry_label.setProperty("text_key", "auto_retry_label")
        self.auto_retry_label.setText(self.translator.translate("auto_retry_label", "Авто-повтор при сбое сети"))
        self.auto_retry_spin = SpinBox()
        self.auto_retry_spin.setRange(0, 5)
        self.auto_retry_spin.setValue(2)
        self.auto_retry_spin.setFixedWidth(140)
        retry_layout.addWidget(self.auto_retry_label)
        retry_layout.addStretch()
        retry_layout.addWidget(self.auto_retry_spin)
        v_layout.addLayout(retry_layout)

        self._apply_tooltip(self.auto_retry_label, "auto_retry_tooltip")
        self._apply_tooltip(self.auto_retry_spin, "auto_retry_tooltip")

        # Параллельные фрагменты HLS/DASH (yt-dlp)
        frag_layout = QHBoxLayout()
        self.frag_label = BodyLabel()
        self.frag_label.setProperty("text_key", "concurrent_fragments_label")
        self.frag_label.setText(self.translator.translate("concurrent_fragments_label", "Параллельные фрагменты (HLS/DASH):"))
        self.frag_spin = SpinBox()
        self.frag_spin.setRange(1, 16)
        self.frag_spin.setValue(8)
        self.frag_spin.setFixedWidth(140)
        frag_layout.addWidget(self.frag_label)
        frag_layout.addStretch()
        frag_layout.addWidget(self.frag_spin)
        v_layout.addLayout(frag_layout)

        self._apply_tooltip(self.frag_label, "settings_tip_frags")
        self._apply_tooltip(self.frag_spin, "settings_tip_frags")

        # Шаблон имени и структуры подпапок сохранения
        tpl_layout = QHBoxLayout()
        self.tpl_label = BodyLabel()
        self.tpl_label.setProperty("text_key", "filename_template_label")
        self.tpl_label.setText(self.translator.translate("filename_template_label", "Шаблон имени и папок"))
        self.filename_template_combo = ComboBox()
        self.filename_template_combo.setFixedWidth(290)
        self._add_option(self.filename_template_combo, "settings_tpl_default", "{title} [{quality}]")
        self._add_option(self.filename_template_combo, "settings_tpl_platform", "{platform}/{title} [{quality}]")
        self._add_option(self.filename_template_combo, "settings_tpl_series", "{series}/{season}/{title} [{quality}]")
        self._add_option(self.filename_template_combo, "settings_tpl_author", "{uploader}/{title} [{quality}]")
        self._add_option(self.filename_template_combo, "settings_tpl_custom", "custom")
        tpl_layout.addWidget(self.tpl_label)
        tpl_layout.addStretch()
        tpl_layout.addWidget(self.filename_template_combo)
        v_layout.addLayout(tpl_layout)

        self._apply_tooltip(self.tpl_label, "settings_tip_tpl")
        self._apply_tooltip(self.filename_template_combo, "settings_tip_tpl")

        self.custom_tpl_widget = QWidget()
        custom_tpl_layout = QHBoxLayout(self.custom_tpl_widget)
        custom_tpl_layout.setContentsMargins(20, 0, 0, 0)
        custom_tpl_layout.setSpacing(10)
        custom_tpl_lbl = BodyLabel(self.translator.translate("settings_custom_template"))
        custom_tpl_lbl.setProperty("text_key", "settings_custom_template")
        self.custom_tpl_input = LineEdit()
        self.custom_tpl_input.setPlaceholderText("{platform}/{series}/{title} [{quality}]")
        self.custom_tpl_input.setFixedWidth(290)
        custom_tpl_layout.addWidget(custom_tpl_lbl)
        custom_tpl_layout.addStretch()
        custom_tpl_layout.addWidget(self.custom_tpl_input)
        v_layout.addWidget(self.custom_tpl_widget)
        self.custom_tpl_widget.setVisible(False)
        self._apply_tooltip(self.custom_tpl_input, "settings_tip_tpl")

        # Архив загрузок (download_archive)
        archive_layout = QHBoxLayout()
        self.archive_label = BodyLabel()
        self.archive_label.setProperty("text_key", "download_archive_label")
        self.archive_label.setText(self.translator.translate("download_archive_label", "Пропускать уже скачанные видео (архив)"))
        self.archive_checkbox = SwitchButton()
        self.btn_clear_archive = PushButton(self.translator.translate("clear_archive_btn", "Очистить архив"))
        self.btn_clear_archive.setProperty("text_key", "clear_archive_btn")
        self.btn_clear_archive.setFixedWidth(145)
        archive_layout.addWidget(self.archive_label)
        archive_layout.addStretch()
        archive_layout.addWidget(self.btn_clear_archive)
        archive_layout.addWidget(self.archive_checkbox)
        v_layout.addLayout(archive_layout)

        self._apply_tooltip(self.archive_label, "settings_tip_archive")
        self._apply_tooltip(self.archive_checkbox, "settings_tip_archive")

        # Очистка осиротевших временных файлов (.part / .ytdl / .temp.*)
        cleanup_layout = QHBoxLayout()
        self.cleanup_temp_label = BodyLabel()
        self.cleanup_temp_label.setProperty("text_key", "cleanup_temp_label")
        self.cleanup_temp_label.setText(self.translator.translate("cleanup_temp_label", "Временные файлы незавершённых загрузок"))
        self.btn_cleanup_temp = PushButton(self.translator.translate("cleanup_temp_btn", "Очистить временные файлы"))
        self.btn_cleanup_temp.setProperty("text_key", "cleanup_temp_btn")
        self.btn_cleanup_temp.setFixedWidth(210)
        self._apply_tooltip(self.cleanup_temp_label, "cleanup_temp_tooltip")
        self._apply_tooltip(self.btn_cleanup_temp, "cleanup_temp_tooltip")
        cleanup_layout.addWidget(self.cleanup_temp_label)
        cleanup_layout.addStretch()
        cleanup_layout.addWidget(self.btn_cleanup_temp)
        v_layout.addLayout(cleanup_layout)

        layout.addWidget(self.accordion_sections['download_storage'])

    def create_formats_codecs_settings(self, layout):
        card = self._create_accordion_section(
            'formats_codecs',
            'formats_codecs_settings',
            'Форматы, кодеки и звук',
            FluentIcon.MUSIC,
            default_expanded=True,
        )
        v_layout = card.content_layout()

        # Предпочитаемый видеокодек
        codec_layout = QHBoxLayout()
        self.codec_label = BodyLabel()
        self.codec_label.setProperty("text_key", "video_codec_preference")
        self.codec_label.setText(self.translator.translate("video_codec_preference", "Предпочтительный видеокодек"))
        self.codec_combo = ComboBox()
        self.codec_combo.setFixedWidth(260)
        self._add_option(self.codec_combo, "settings_codec_auto", "auto")
        self._add_option(self.codec_combo, "settings_codec_tv", "h264")
        self._add_option(self.codec_combo, "settings_codec_size", "av1_vp9")
        codec_layout.addWidget(self.codec_label)
        codec_layout.addStretch()
        codec_layout.addWidget(self.codec_combo)
        v_layout.addLayout(codec_layout)

        self._apply_tooltip(self.codec_label, "settings_tip_codec")
        self._apply_tooltip(self.codec_combo, "settings_tip_codec")

        # Формат извлечения аудио
        audio_fmt_layout = QHBoxLayout()
        self.audio_fmt_label = BodyLabel()
        self.audio_fmt_label.setProperty("text_key", "audio_format")
        self.audio_fmt_label.setText(self.translator.translate("audio_format", "Формат аудио (при извлечении)"))
        self.audio_fmt_combo = ComboBox()
        self.audio_fmt_combo.setFixedWidth(180)
        for fmt_name in ["MP3", "M4A", "FLAC", "Opus", "WAV"]:
            self.audio_fmt_combo.addItem(fmt_name, userData=fmt_name.lower())
        audio_fmt_layout.addWidget(self.audio_fmt_label)
        audio_fmt_layout.addStretch()
        audio_fmt_layout.addWidget(self.audio_fmt_combo)
        v_layout.addLayout(audio_fmt_layout)

        self._apply_tooltip(self.audio_fmt_label, "settings_tip_afmt")
        self._apply_tooltip(self.audio_fmt_combo, "settings_tip_afmt")

        # Качество аудио / битрейт
        audio_bitrate_layout = QHBoxLayout()
        self.audio_bitrate_label = BodyLabel()
        self.audio_bitrate_label.setProperty("text_key", "audio_bitrate")
        self.audio_bitrate_label.setText(self.translator.translate("audio_bitrate", "Качество / битрейт аудио"))
        self.audio_bitrate_combo = ComboBox()
        self.audio_bitrate_combo.setFixedWidth(180)
        self._add_option(self.audio_bitrate_combo, "settings_rate_high", "320")
        self.audio_bitrate_combo.addItem("256 kbps", userData="256")
        self._add_option(self.audio_bitrate_combo, "settings_rate_normal", "192")
        self._add_option(self.audio_bitrate_combo, "settings_rate_small", "128")
        self._add_option(self.audio_bitrate_combo, "settings_rate_vbr", "VBR/Best")
        audio_bitrate_layout.addWidget(self.audio_bitrate_label)
        audio_bitrate_layout.addStretch()
        audio_bitrate_layout.addWidget(self.audio_bitrate_combo)
        v_layout.addLayout(audio_bitrate_layout)

        self._apply_tooltip(self.audio_bitrate_label, "settings_tip_abitrate")
        self._apply_tooltip(self.audio_bitrate_combo, "settings_tip_abitrate")

        # Вшивание метаданных и тегов (ID3)
        meta_layout = QHBoxLayout()
        self.meta_lbl = BodyLabel()
        self.meta_lbl.setProperty("text_key", "embed_metadata")
        self.meta_lbl.setText(self.translator.translate("embed_metadata", "Вшивать метаданные и ID3-теги"))
        self.embed_metadata_checkbox = SwitchButton()
        meta_layout.addWidget(self.meta_lbl)
        meta_layout.addStretch()
        meta_layout.addWidget(self.embed_metadata_checkbox)
        v_layout.addLayout(meta_layout)

        self._apply_tooltip(self.meta_lbl, "settings_tip_meta")
        self._apply_tooltip(self.embed_metadata_checkbox, "settings_tip_meta")

        # Вшивание обложки в аудиофайлы
        thumb_layout = QHBoxLayout()
        self.thumb_lbl = BodyLabel()
        self.thumb_lbl.setProperty("text_key", "embed_thumbnail")
        self.thumb_lbl.setText(self.translator.translate("embed_thumbnail", "Вшивать обложку трека (Cover Art)"))
        self.embed_thumbnail_checkbox = SwitchButton()
        thumb_layout.addWidget(self.thumb_lbl)
        thumb_layout.addStretch()
        thumb_layout.addWidget(self.embed_thumbnail_checkbox)
        v_layout.addLayout(thumb_layout)

        self._apply_tooltip(self.thumb_lbl, "settings_tip_thumb")
        self._apply_tooltip(self.embed_thumbnail_checkbox, "settings_tip_thumb")

        # Субтитры
        sub_layout = QHBoxLayout()
        self.sub_lbl = BodyLabel()
        self.sub_lbl.setProperty("text_key", "download_subtitles")
        self.sub_lbl.setText(self.translator.translate("download_subtitles", "Скачивать субтитры (если доступны)"))
        self.subtitles_checkbox = SwitchButton()
        sub_layout.addWidget(self.sub_lbl)
        sub_layout.addStretch()
        sub_layout.addWidget(self.subtitles_checkbox)
        v_layout.addLayout(sub_layout)

        self._apply_tooltip(self.sub_lbl, "settings_tip_sub")
        self._apply_tooltip(self.subtitles_checkbox, "settings_tip_sub")

        # Параметры субтитров (языки, режим, формат)
        self.subtitles_options_widget = QWidget()
        sub_opts_layout = QHBoxLayout(self.subtitles_options_widget)
        sub_opts_layout.setContentsMargins(20, 0, 0, 0)
        sub_opts_layout.setSpacing(10)

        lbl_sub_langs = BodyLabel(self.translator.translate("settings_sub_languages"))
        lbl_sub_langs.setProperty("text_key", "settings_sub_languages")
        self.subtitles_langs_input = LineEdit()
        self.subtitles_langs_input.setPlaceholderText("ru, en")
        self.subtitles_langs_input.setFixedWidth(110)
        self._apply_tooltip(self.subtitles_langs_input, "settings_tip_langs")

        self.subtitles_mode_combo = ComboBox()
        self.subtitles_mode_combo.setFixedWidth(210)
        self._add_option(self.subtitles_mode_combo, "settings_sub_embed", "embed")
        self._add_option(self.subtitles_mode_combo, "settings_sub_file", "separate")
        self._add_option(self.subtitles_mode_combo, "settings_sub_both", "both")

        self.subtitles_format_combo = ComboBox()
        self.subtitles_format_combo.setFixedWidth(100)
        self.subtitles_format_combo.addItem("SRT (.srt)", userData="srt")
        self.subtitles_format_combo.addItem("VTT (.vtt)", userData="vtt")
        self.subtitles_format_combo.addItem("ASS (.ass)", userData="ass")

        sub_opts_layout.addWidget(lbl_sub_langs)
        sub_opts_layout.addWidget(self.subtitles_langs_input)
        sub_opts_layout.addStretch()
        sub_opts_layout.addWidget(self.subtitles_mode_combo)
        sub_opts_layout.addWidget(self.subtitles_format_combo)
        v_layout.addWidget(self.subtitles_options_widget)
        self.subtitles_options_widget.setVisible(False)

        # Sponsorblock
        sb_layout = QHBoxLayout()
        self.sb_lbl = BodyLabel()
        self.sb_lbl.setProperty("text_key", "sponsorblock")
        self.sb_lbl.setText(self.translator.translate("sponsorblock", "Вырезать спонсорскую рекламу (SponsorBlock)"))
        self.sponsorblock_checkbox = SwitchButton()
        sb_layout.addWidget(self.sb_lbl)
        sb_layout.addStretch()
        sb_layout.addWidget(self.sponsorblock_checkbox)
        v_layout.addLayout(sb_layout)

        self._apply_tooltip(self.sb_lbl, "settings_tip_sb")
        self._apply_tooltip(self.sponsorblock_checkbox, "settings_tip_sb")

        # Главы (Chapters): вшивание и нарезка
        ch_embed_layout = QHBoxLayout()
        self.embed_chapters_lbl = BodyLabel()
        self.embed_chapters_lbl.setProperty("text_key", "embed_chapters")
        self.embed_chapters_lbl.setText(self.translator.translate("embed_chapters", "Вшивать главы в видео и аудио (Chapters)"))
        self.embed_chapters_checkbox = SwitchButton()
        ch_embed_layout.addWidget(self.embed_chapters_lbl)
        ch_embed_layout.addStretch()
        ch_embed_layout.addWidget(self.embed_chapters_checkbox)
        v_layout.addLayout(ch_embed_layout)

        self._apply_tooltip(self.embed_chapters_lbl, "settings_tip_ch_embed")
        self._apply_tooltip(self.embed_chapters_checkbox, "settings_tip_ch_embed")

        ch_split_layout = QHBoxLayout()
        self.split_chapters_lbl = BodyLabel()
        self.split_chapters_lbl.setProperty("text_key", "split_chapters")
        self.split_chapters_lbl.setText(self.translator.translate("split_chapters", "Дополнительно сохранять главы отдельными файлами"))
        self.split_chapters_checkbox = SwitchButton()
        ch_split_layout.addWidget(self.split_chapters_lbl)
        ch_split_layout.addStretch()
        ch_split_layout.addWidget(self.split_chapters_checkbox)
        v_layout.addLayout(ch_split_layout)

        self._apply_tooltip(self.split_chapters_lbl, "settings_tip_ch_split")
        self._apply_tooltip(self.split_chapters_checkbox, "settings_tip_ch_split")

        layout.addWidget(self.accordion_sections['formats_codecs'])

    def create_quality_settings(self, layout):
        self.quality_group_box = self._create_accordion_section(
            'quality',
            'quality_settings',
            'Настройки качества по платформам',
            FluentIcon.VIDEO,
            default_expanded=False,
        )

        self._apply_tooltip(self.quality_group_box, "settings_tip_qual")

        grid_layout = QGridLayout()
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.setSpacing(12)
        grid_layout.setVerticalSpacing(10)
        grid_layout.setHorizontalSpacing(16)

        grid_layout.setColumnStretch(2, 1)
        grid_layout.setColumnStretch(5, 1)
        grid_layout.setColumnStretch(8, 1)

        platforms = [
            'YouTube', 'RuTube', 'TikTok',
            'Instagram', 'VK', 'PornHub',
            'Facebook', 'X (Twitter)', 'Kinopoisk',
            'KinoPub / Rezka', 'AnimeGO', 'Lampa (vi3000)',
            'Twitch', 'Kick', 'Pinterest'
        ]
        self.quality_combos = {}

        row, col = 0, 0
        for platform in platforms:
            platform_label = self._platform_label(platform)
            combo = QComboBox()
            combo.setMinimumWidth(130)
            self.quality_combos[platform] = combo

            self._apply_tooltip(combo, "settings_tip_qual")

            grid_col_offset = col * 3

            grid_layout.addWidget(platform_label, row, grid_col_offset)
            grid_layout.addWidget(combo, row, grid_col_offset + 1)

            col += 1
            if col > 2:
                col = 0
                row += 1

        self.quality_group_box.content_layout().addLayout(grid_layout)
        layout.addWidget(self.quality_group_box)

    def create_sniffer_settings(self, layout):
        card = self._create_accordion_section(
            'sniffer',
            'sniffer_settings',
            'Универсальный сниффер потоков (Sniffer)',
            FluentIcon.SEARCH,
            default_expanded=False,
        )
        v_layout = card.content_layout()

        self._apply_tooltip(card, "settings_tip_sniffer")

        # Тумблер включения каскадного сниффера
        sniffer_enable_layout = QHBoxLayout()
        self.sniffer_enable_label = BodyLabel()
        self.sniffer_enable_label.setProperty("text_key", "sniffer_enable_title")
        self.sniffer_enable_label.setText(self.translator.translate("sniffer_enable_title", "Использовать каскадный перехватчик (фоллбэк при сбое yt-dlp)"))
        self.sniffer_enabled_checkbox = SwitchButton()
        sniffer_enable_layout.addWidget(self.sniffer_enable_label)
        sniffer_enable_layout.addStretch()
        sniffer_enable_layout.addWidget(self.sniffer_enabled_checkbox)
        v_layout.addLayout(sniffer_enable_layout)

        self._apply_tooltip(self.sniffer_enable_label, "settings_tip_switch")
        self._apply_tooltip(self.sniffer_enabled_checkbox, "settings_tip_switch")

        # Контейнер дополнительных опций сниффера
        self.sniffer_options_widget = QWidget()
        opts_layout = QVBoxLayout(self.sniffer_options_widget)
        opts_layout.setContentsMargins(0, 0, 0, 0)
        opts_layout.setSpacing(12)

        # Таймаут поиска
        timeout_layout = QHBoxLayout()
        self.sniffer_timeout_label = BodyLabel()
        self.sniffer_timeout_label.setProperty("text_key", "sniffer_timeout_title")
        self.sniffer_timeout_label.setText(self.translator.translate("sniffer_timeout_title", "Таймаут поиска видеопотока:"))

        self.sniffer_timeout_spin = SpinBox()
        self.sniffer_timeout_spin.setRange(5, 60)
        self.sniffer_timeout_spin.setValue(18)
        self.sniffer_timeout_spin.setSingleStep(1)
        self.sniffer_timeout_spin.setMinimumWidth(110)
        self.sniffer_timeout_spin.setSuffix(self.translator.translate("settings_seconds_unit"))

        timeout_layout.addWidget(self.sniffer_timeout_label)
        timeout_layout.addSpacing(10)
        timeout_layout.addWidget(self.sniffer_timeout_spin)
        timeout_layout.addStretch()
        opts_layout.addLayout(timeout_layout)

        self._apply_tooltip(self.sniffer_timeout_label, "settings_tip_timeout")
        self._apply_tooltip(self.sniffer_timeout_spin, "settings_tip_timeout")

        v_layout.addWidget(self.sniffer_options_widget)
        layout.addWidget(self.accordion_sections['sniffer'])

    def update_sniffer_widgets_state(self):
        if hasattr(self, 'sniffer_options_widget') and hasattr(self, 'sniffer_enabled_checkbox'):
            self.sniffer_options_widget.setEnabled(self.sniffer_enabled_checkbox.isChecked())
        if hasattr(self, '_update_section_summaries'):
            self._update_section_summaries()

    def create_cookies_settings(self, layout):
        card = self._create_accordion_section(
            'cookies',
            'cookies_settings',
            'Cookies и авторизация',
            FluentIcon.DOCUMENT,
            default_expanded=False,
        )
        v_layout = card.content_layout()

        # Куки переключатель
        cookies_layout = QHBoxLayout()
        self.cookies_lbl_title = BodyLabel()
        self.cookies_lbl_title.setProperty("text_key", "use_cookies")
        self.cookies_lbl_title.setText(self.translator.translate("use_cookies", "Использовать Cookies"))
        self.cookies_checkbox = SwitchButton()
        cookies_layout.addWidget(self.cookies_lbl_title)
        cookies_layout.addStretch()
        cookies_layout.addWidget(self.cookies_checkbox)
        v_layout.addLayout(cookies_layout)

        self._apply_tooltip(self.cookies_lbl_title, "settings_tip_cookies")
        self._apply_tooltip(self.cookies_checkbox, "settings_tip_cookies")

        # Опции куки
        self.cookies_options_widget = QWidget()
        co_layout = QVBoxLayout(self.cookies_options_widget)
        co_layout.setContentsMargins(16, 0, 0, 0)
        co_layout.setSpacing(10)

        self.default_browser = DefaultBrowserRow(self.translator)
        co_layout.addWidget(self.default_browser)

        # Браузер куки
        browser_opt_layout = QHBoxLayout()
        self.rb_cookie_browser = RadioButton()
        self.rb_cookie_browser.setProperty("text_key", "cookie_browser")
        self.rb_cookie_browser.setText(self.translator.translate("cookie_browser", "Из браузера"))
        self.cookie_browser_combo = ComboBox()
        self.cookie_browser_combo.setFixedWidth(200)
        for item in self.available_browsers:
            if isinstance(item, tuple):
                browser_key, display_name = item
            else:
                browser_key = item
                display_name = browser_key.capitalize() if browser_key != 'none' else 'Отключено'
            self.cookie_browser_combo.addItem(display_name, userData=browser_key)

        browser_opt_layout.addWidget(self.rb_cookie_browser)
        browser_opt_layout.addStretch()
        browser_opt_layout.addWidget(self.cookie_browser_combo)
        co_layout.addLayout(browser_opt_layout)

        # Тестирование чтения cookies и справка
        cookie_test_layout = QHBoxLayout()
        self.btn_test_cookies = PushButton(self.translator.translate("settings_test_cookie"))
        self.btn_test_cookies.setProperty("text_key", "settings_test_cookie")
        self.btn_test_cookies.setIcon(FluentIcon.ACCEPT)
        self.btn_cookie_help = PushButton(self.translator.translate("settings_cookie_help"))
        self.btn_cookie_help.setProperty("text_key", "settings_cookie_help")
        self.btn_cookie_help.setIcon(FluentIcon.HELP)
        self.btn_cookie_help.clicked.connect(self.show_cookie_help_dialog)
        self.lbl_cookie_status = BodyLabel("")
        self.lbl_cookie_status.setObjectName('HintLabel')
        self.lbl_cookie_status.setWordWrap(True)
        cookie_test_layout.addWidget(self.btn_test_cookies)
        cookie_test_layout.addWidget(self.btn_cookie_help)
        cookie_test_layout.addSpacing(10)
        cookie_test_layout.addWidget(self.lbl_cookie_status, 1)
        co_layout.addLayout(cookie_test_layout)

        # Файл куки
        file_opt_layout = QHBoxLayout()
        self.rb_cookie_file = RadioButton()
        self.rb_cookie_file.setProperty("text_key", "cookie_file")
        self.rb_cookie_file.setText(self.translator.translate("cookie_file", "Файл cookie"))
        self.cookies_lbl = BodyLabel()
        self.cookies_lbl.setObjectName('ActionLinkLabel')
        self.cookies_btn = PushButton(self.translator.translate("settings_choose_file"))
        self.cookies_btn.setProperty("text_key", "settings_choose_file")
        self.cookies_btn.setIcon(FluentIcon.DOCUMENT)

        file_opt_layout.addWidget(self.rb_cookie_file)
        file_opt_layout.addSpacing(10)
        file_opt_layout.addWidget(self.cookies_lbl, 1)
        file_opt_layout.addWidget(self.cookies_btn)
        co_layout.addLayout(file_opt_layout)
        self.cookie_file_status = FileStatusLabel(self.translator)
        co_layout.addWidget(self.cookie_file_status)

        v_layout.addWidget(self.cookies_options_widget)
        layout.addWidget(self.accordion_sections['cookies'])

    def create_diagnostics_settings(self, layout):
        card = self._create_accordion_section(
            'diagnostics',
            'diagnostics_settings',
            'Диагностика окружения и сети',
            FluentIcon.SPEED_HIGH,
            default_expanded=False,
        )
        v_layout = card.content_layout()

        self._apply_tooltip(card, "settings_tip_diag")

        # Deno статус
        deno_layout = QHBoxLayout()
        self.lbl_deno_title = BodyLabel()
        self.lbl_deno_title.setProperty("text_key", "deno_status_title")
        self.lbl_deno_title.setText(self.translator.translate("deno_status_title", "Среда Deno (обход защиты YouTube):"))

        self.lbl_deno_icon = IconWidget()
        self.lbl_deno_icon.setFixedSize(16, 16)
        self.lbl_deno_status = BodyLabel()

        self.btn_copy_deno_cmd = PushButton(self.translator.translate("settings_copy_command"))
        self.btn_copy_deno_cmd.setProperty("text_key", "settings_copy_command")
        self.btn_copy_deno_cmd.setIcon(FluentIcon.COPY)
        self.btn_copy_deno_cmd.clicked.connect(lambda: QApplication.clipboard().setText("irm https://deno.land/install.ps1 | iex"))

        deno_layout.addWidget(self.lbl_deno_title)
        deno_layout.addSpacing(10)
        deno_layout.addWidget(self.lbl_deno_icon)
        deno_layout.addSpacing(4)
        deno_layout.addWidget(self.lbl_deno_status)
        deno_layout.addStretch()
        deno_layout.addWidget(self.btn_copy_deno_cmd)
        v_layout.addLayout(deno_layout)

        self._apply_tooltip(self.lbl_deno_title, "settings_tip_deno")
        self._apply_tooltip(self.lbl_deno_status, "settings_tip_deno")
        self._apply_tooltip(self.btn_copy_deno_cmd, "settings_tip_copy")

        # FFmpeg статус
        ffmpeg_layout = QHBoxLayout()
        self.lbl_ffmpeg_title = BodyLabel()
        self.lbl_ffmpeg_title.setProperty("text_key", "ffmpeg_status_title")
        self.lbl_ffmpeg_title.setText(self.translator.translate("ffmpeg_status_title", "Встроенный FFmpeg / FFprobe:"))

        self.lbl_ff_icon = IconWidget()
        self.lbl_ff_icon.setFixedSize(16, 16)
        self.lbl_ff_status = BodyLabel()

        ffmpeg_layout.addWidget(self.lbl_ffmpeg_title)
        ffmpeg_layout.addSpacing(10)
        ffmpeg_layout.addWidget(self.lbl_ff_icon)
        ffmpeg_layout.addSpacing(4)
        ffmpeg_layout.addWidget(self.lbl_ff_status)
        ffmpeg_layout.addStretch()
        v_layout.addLayout(ffmpeg_layout)

        self._apply_tooltip(self.lbl_ffmpeg_title, "settings_tip_ff")
        self._apply_tooltip(self.lbl_ff_status, "settings_tip_ff")

        # Playwright & Chromium статус
        playwright_layout = QHBoxLayout()
        self.lbl_playwright_title = BodyLabel()
        self.lbl_playwright_title.setProperty("text_key", "playwright_status_title")
        self.lbl_playwright_title.setText(self.translator.translate("playwright_status_title", "Движок Playwright / Chromium (сниффер):"))

        self.lbl_playwright_icon = IconWidget()
        self.lbl_playwright_icon.setFixedSize(16, 16)
        self.lbl_playwright_status = BodyLabel()

        self.btn_copy_playwright_cmd = PushButton(self.translator.translate("settings_copy_command"))
        self.btn_copy_playwright_cmd.setProperty("text_key", "settings_copy_command")
        self.btn_copy_playwright_cmd.setIcon(FluentIcon.COPY)
        self.btn_copy_playwright_cmd.clicked.connect(
            lambda: QApplication.clipboard().setText("pip install playwright && playwright install chromium")
        )

        playwright_layout.addWidget(self.lbl_playwright_title)
        playwright_layout.addSpacing(10)
        playwright_layout.addWidget(self.lbl_playwright_icon)
        playwright_layout.addSpacing(4)
        playwright_layout.addWidget(self.lbl_playwright_status)
        playwright_layout.addStretch()
        playwright_layout.addWidget(self.btn_copy_playwright_cmd)
        v_layout.addLayout(playwright_layout)

        self._apply_tooltip(self.lbl_playwright_title, "settings_tip_pw")
        self._apply_tooltip(self.lbl_playwright_status, "settings_tip_pw")
        self._apply_tooltip(self.btn_copy_playwright_cmd, "settings_tip_copy")

        self.update_status_indicators()

        # Тест сетевой доступности
        net_layout = QHBoxLayout()
        self.btn_test_net = PushButton(self.translator.translate("settings_net_test"))
        self.btn_test_net.setProperty("text_key", "settings_net_test")
        self.btn_test_net.setIcon(FluentIcon.SPEED_HIGH)
        self.btn_test_net.clicked.connect(self.on_test_net_clicked)
        self.lbl_net_status = BodyLabel()
        self.lbl_net_status.setObjectName('HintLabel')
        self.lbl_net_status.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_net_status.setProperty("text_key", "network_status_idle")
        self.lbl_net_status.setText(self.translator.translate("network_status_idle", "Нажмите для проверки сетевой задержки к YouTube, VK, RuTube, KinoPub"))
        self.lbl_net_status.setWordWrap(True)

        net_layout.addWidget(self.btn_test_net)
        net_layout.addSpacing(12)
        net_layout.addWidget(self.lbl_net_status, 1)
        v_layout.addLayout(net_layout)

        self._apply_tooltip(self.btn_test_net, "settings_tip_net")
        self._apply_tooltip(self.lbl_net_status, "settings_tip_net")

        layout.addWidget(self.accordion_sections['diagnostics'])

    def create_general_settings(self, layout):
        card = self._create_accordion_section(
            'app_system',
            'app_system_settings',
            'Приложение и система',
            FluentIcon.SETTING,
            default_expanded=False,
        )
        v_layout = card.content_layout()

        # Тема оформления
        theme_layout = QHBoxLayout()
        self.theme_label = BodyLabel()
        self.theme_label.setProperty("text_key", "select_theme")
        self.theme_label.setText(self.translator.translate("select_theme", "Тема оформления"))
        self.theme_combo = ComboBox()
        self.theme_combo.addItem('Dark', userData='dark')
        self.theme_combo.addItem('Light', userData='light')
        self.theme_combo.setFixedWidth(160)
        theme_layout.addWidget(self.theme_label)
        theme_layout.addStretch()
        theme_layout.addWidget(self.theme_combo)
        v_layout.addLayout(theme_layout)

        self._apply_tooltip(self.theme_label, "settings_tip_theme")
        self._apply_tooltip(self.theme_combo, "settings_tip_theme")

        # Настройка работы в трее
        tray_layout = QHBoxLayout()
        self.tray_label = BodyLabel()
        self.tray_label.setProperty("text_key", "tray")
        self.tray_label.setText(self.translator.translate("tray", "Сворачивать в трей при закрытии"))
        self.tray_checkbox = SwitchButton()
        tray_layout.addWidget(self.tray_label)
        tray_layout.addStretch()
        tray_layout.addWidget(self.tray_checkbox)
        v_layout.addLayout(tray_layout)

        self._apply_tooltip(self.tray_label, "settings_tip_tray")
        self._apply_tooltip(self.tray_checkbox, "settings_tip_tray")

        # Мониторинг буфера обмена
        clipboard_layout = QHBoxLayout()
        self.clipboard_label = BodyLabel()
        self.clipboard_label.setProperty("text_key", "clipboard_monitor")
        self.clipboard_label.setText(self.translator.translate("clipboard_monitor", "Отслеживать ссылки в буфере обмена"))
        self.clipboard_checkbox = SwitchButton()
        clipboard_layout.addWidget(self.clipboard_label)
        clipboard_layout.addStretch()
        clipboard_layout.addWidget(self.clipboard_checkbox)
        v_layout.addLayout(clipboard_layout)

        self._apply_tooltip(self.clipboard_label, "settings_tip_clip")
        self._apply_tooltip(self.clipboard_checkbox, "settings_tip_clip")

        # Действие по завершению всех загрузок
        completion_layout = QHBoxLayout()
        self.completion_label = BodyLabel()
        self.completion_label.setProperty("text_key", "on_completion_action")
        self.completion_label.setText(self.translator.translate("on_completion_action", "По завершению всех загрузок"))
        self.completion_combo = ComboBox()
        self.completion_combo.setFixedWidth(180)
        self._add_option(self.completion_combo, "settings_finish_none", "none")
        self._add_option(self.completion_combo, "settings_finish_shutdown", "shutdown")
        self._add_option(self.completion_combo, "settings_finish_sleep", "sleep")
        self._add_option(self.completion_combo, "settings_finish_exit", "exit_app")
        completion_layout.addWidget(self.completion_label)
        completion_layout.addStretch()
        completion_layout.addWidget(self.completion_combo)
        v_layout.addLayout(completion_layout)

        self._apply_tooltip(self.completion_label, "settings_tip_comp")
        self._apply_tooltip(self.completion_combo, "settings_tip_comp")

        # Портативный режим (data/settings.ini)
        portable_layout = QHBoxLayout()
        self.portable_label = BodyLabel()
        self.portable_label.setProperty("text_key", "portable_mode")
        self.portable_label.setText(self.translator.translate("portable_mode", "Портативный режим (хранить настройки в data/)"))
        self.portable_checkbox = SwitchButton()
        portable_layout.addWidget(self.portable_label)
        portable_layout.addStretch()
        portable_layout.addWidget(self.portable_checkbox)
        v_layout.addLayout(portable_layout)

        self._apply_tooltip(self.portable_label, "settings_tip_port")
        self._apply_tooltip(self.portable_checkbox, "settings_tip_port")

        # Экспорт и импорт резервной копии
        backup_layout = QHBoxLayout()
        self.backup_label = BodyLabel()
        self.backup_label.setProperty("text_key", "backup_settings_label")
        self.backup_label.setText(self.translator.translate("backup_settings_label", "Копия настроек, истории и очереди"))
        self.btn_export_backup = PushButton(FluentIcon.SAVE, self.translator.translate("export_backup_btn", "Экспорт..."))
        self.btn_import_backup = PushButton(FluentIcon.FOLDER, self.translator.translate("import_backup_btn", "Импорт..."))
        self.btn_export_backup.setProperty("text_key", "export_backup_btn")
        self.btn_import_backup.setProperty("text_key", "import_backup_btn")
        backup_layout.addWidget(self.backup_label)
        backup_layout.addStretch()
        backup_layout.addWidget(self.btn_export_backup)
        backup_layout.addWidget(self.btn_import_backup)
        v_layout.addLayout(backup_layout)

        layout.addWidget(self.accordion_sections['app_system'])

    def on_test_net_clicked(self):
        self.btn_test_net.setEnabled(False)
        self.lbl_net_status.setText(self.translator.translate("settings_testing_net"))
        self._ping_thread = PingTestThread(self)
        self._ping_thread.result_ready.connect(self._on_ping_result)
        self._ping_thread.start()

    def _on_ping_result(self, res_text):
        self.lbl_net_status.setText(res_text)
        self.btn_test_net.setEnabled(True)

    def _platform_label(self, name):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        pic = QLabel()
        scaled_pm = _PLATFORM_PIXMAP_CACHE.get(name)
        if scaled_pm is None:
            fname = _LOGO_FNAME_MAP.get(name, '')
            fpath = os.path.join(_LOGOS_DIR, fname) if fname else ''
            if fpath and os.path.exists(fpath):
                pm = QPixmap(fpath)
                if not pm.isNull():
                    scaled_pm = pm.scaled(
                        18, 18,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation
                    )
                    _PLATFORM_PIXMAP_CACHE[name] = scaled_pm
        if scaled_pm is not None:
            pic.setPixmap(scaled_pm)
        lbl = QLabel(f"{name}:")
        h.addWidget(pic)
        h.addWidget(lbl)
        return w

    def connect_signals(self):
        self.theme_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.auto_start_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.parallel_downloads_spin.valueChanged.connect(self.on_setting_changed)
        self.auto_retry_spin.valueChanged.connect(self.on_setting_changed)
        self.save_path_btn.clicked.connect(self.on_select_save_path)
        self.sniffer_enabled_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.sniffer_timeout_spin.valueChanged.connect(self.on_setting_changed)
        self.subtitles_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.sponsorblock_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.embed_chapters_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.split_chapters_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.archive_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.btn_clear_archive.clicked.connect(self.on_clear_archive_clicked)
        self.btn_cleanup_temp.clicked.connect(self.on_cleanup_temp_clicked)
        self.btn_export_backup.clicked.connect(self.on_export_backup_clicked)
        self.btn_import_backup.clicked.connect(self.on_import_backup_clicked)
        self.cookies_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.rb_cookie_file.toggled.connect(self.on_setting_changed)
        self.cookies_btn.clicked.connect(self.on_select_cookies_file)
        self.cookie_browser_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.tray_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.clipboard_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.completion_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.audio_fmt_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.audio_bitrate_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.embed_metadata_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.embed_thumbnail_checkbox.checkedChanged.connect(self.on_setting_changed)
        self.codec_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.speed_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.custom_speed_spin.valueChanged.connect(self.on_setting_changed)
        self.custom_speed_unit.currentIndexChanged.connect(self.on_setting_changed)
        self.frag_spin.valueChanged.connect(self.on_setting_changed)
        self.filename_template_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.custom_tpl_input.editingFinished.connect(self.on_setting_changed)
        self.subtitles_langs_input.editingFinished.connect(self.on_setting_changed)
        self.subtitles_mode_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.subtitles_format_combo.currentIndexChanged.connect(self.on_setting_changed)
        self.portable_checkbox.checkedChanged.connect(self.on_portable_toggled)
        self.btn_test_cookies.clicked.connect(self.on_test_cookies_clicked)
        for combo in self.quality_combos.values():
            combo.currentIndexChanged.connect(self.on_setting_changed)

    def disconnect_signals(self):
        signals_to_disconnect = [
            self.sniffer_enabled_checkbox.checkedChanged,
            self.sniffer_timeout_spin.valueChanged,
            self.theme_combo.currentIndexChanged,
            self.auto_start_checkbox.checkedChanged,
            self.parallel_downloads_spin.valueChanged,
            self.auto_retry_spin.valueChanged,
            self.save_path_btn.clicked,
            self.subtitles_checkbox.checkedChanged,
            self.sponsorblock_checkbox.checkedChanged,
            self.embed_chapters_checkbox.checkedChanged,
            self.split_chapters_checkbox.checkedChanged,
            self.archive_checkbox.checkedChanged,
            self.btn_clear_archive.clicked,
            self.btn_cleanup_temp.clicked,
            self.btn_export_backup.clicked,
            self.btn_import_backup.clicked,
            self.cookies_checkbox.checkedChanged,
            self.rb_cookie_file.toggled,
            self.cookies_btn.clicked,
            self.cookie_browser_combo.currentIndexChanged,
            self.tray_checkbox.checkedChanged,
            self.clipboard_checkbox.checkedChanged,
            self.completion_combo.currentIndexChanged,
            self.audio_fmt_combo.currentIndexChanged,
            self.audio_bitrate_combo.currentIndexChanged,
            self.embed_metadata_checkbox.checkedChanged,
            self.embed_thumbnail_checkbox.checkedChanged,
            self.codec_combo.currentIndexChanged,
            self.speed_combo.currentIndexChanged,
            self.custom_speed_spin.valueChanged,
            self.custom_speed_unit.currentIndexChanged,
            self.frag_spin.valueChanged,
            self.filename_template_combo.currentIndexChanged,
            self.custom_tpl_input.editingFinished,
            self.subtitles_langs_input.editingFinished,
            self.subtitles_mode_combo.currentIndexChanged,
            self.subtitles_format_combo.currentIndexChanged,
            self.portable_checkbox.checkedChanged,
            self.btn_test_cookies.clicked,
        ]
        for s in signals_to_disconnect:
            try:
                s.disconnect()
            except Exception:
                pass
        for combo in self.quality_combos.values():
            try:
                combo.currentIndexChanged.disconnect()
            except Exception:
                pass

    def populate_youtube_qualities(self, cbox):
        cbox.addItem(self.translator.translate('video_best_quality'), userData='bestvideo+bestaudio/best')
        cbox.addItem(self.translator.translate('audio_only'), userData='bestaudio/best')
        cbox.addItem('144p', userData='bestvideo[height<=144]+bestaudio/best')
        cbox.addItem('240p', userData='bestvideo[height<=240]+bestaudio/best')
        cbox.addItem('360p', userData='bestvideo[height<=360]+bestaudio/best')
        cbox.addItem('480p', userData='bestvideo[height<=480]+bestaudio/best')
        cbox.addItem('720p (HD)', userData='bestvideo[height<=720]+bestaudio/best')
        cbox.addItem('1080p (Full HD)', userData='bestvideo[height<=1080]+bestaudio/best')
        cbox.addItem('1440p (2K)', userData='bestvideo[height<=1440]+bestaudio/best')
        cbox.addItem('2160p (4K)', userData='bestvideo[height<=2160]+bestaudio/best')

    def populate_generic_qualities(self, cbox):
        cbox.addItem(self.translator.translate('best_quality'), userData='best')
        cbox.addItem(self.translator.translate('audio_only'), userData='bestaudio/best')
        cbox.addItem(self.translator.translate('video_only'), userData='video_only_stripped')
        cbox.addItem(self.translator.translate('worst_quality'), userData='worst')

    def populate_speed_presets(self):
        self.speed_combo.blockSignals(True)
        curr_data = self.speed_combo.currentData() if self.speed_combo.count() > 0 else None
        self.speed_combo.clear()
        for bytes_val, key, default_text in SPEED_PRESETS:
            if key:
                label = self.translator.translate(key, default_text)
            else:
                unit = "settings_mb_sec" if bytes_val >= 1024 ** 2 else "settings_kb_sec"
                label = f"{default_text.split()[0]} {self.translator.translate(unit)}"
            self.speed_combo.addItem(label, userData=bytes_val)
        if curr_data is not None:
            self.set_combo_by_data(self.speed_combo, curr_data)
        self.speed_combo.blockSignals(False)

    def _add_option(self, combo, key, value):
        self._option_keys.append((combo, combo.count(), key))
        combo.addItem(self.translator.translate(key), userData=value)

    def update_translations(self):
        self.default_browser.render()
        self.cookie_file_status.refresh()
        self.sniffer_timeout_spin.setSuffix(self.translator.translate("settings_seconds_unit"))
        for switch in self.findChildren(SwitchButton):
            switch.setOnText(self.translator.translate("on"))
            switch.setOffText(self.translator.translate("off"))
        for combo, index, key in self._option_keys:
            label = self.translator.translate(key)
            if combo is self.filename_template_combo and combo.itemData(index) != "custom":
                label = f"{label} ({combo.itemData(index)})"
            combo.setItemText(index, label)
        for widget in self.findChildren(QWidget):
            key = widget.property("tooltip_key")
            if key:
                widget.setToolTip(self.translator.translate(key))
        self.update_status_indicators()
        if hasattr(self, 'settings_title_lbl'):
            self.settings_title_lbl.setText(self.translator.translate('settings_page_title', 'Настройки'))
        if hasattr(self, 'btn_expand_all'):
            self.btn_expand_all.setText(self.translator.translate('settings_expand_all', 'Развернуть все'))
        if hasattr(self, 'btn_collapse_all'):
            self.btn_collapse_all.setText(self.translator.translate('settings_collapse_all', 'Свернуть все'))
        if hasattr(self, 'accordion_sections'):
            for card in self.accordion_sections.values():
                t_key = card.property('title_key')
                default_t = card.property('default_title') or ''
                if t_key:
                    card.set_title(self.translator.translate(t_key, default_t))

        if not hasattr(self, '_translatable_widgets') or self._translatable_widgets is None:
            self._translatable_widgets = [
                (w, w.property("text_key"), w.property("title_key"))
                for w in self.findChildren(QWidget)
                if w.property("text_key") or w.property("title_key")
            ]
        for widget, text_key, title_key in self._translatable_widgets:
            if text_key and hasattr(widget, 'setText'):
                widget.setText(self.translator.translate(text_key))
            if title_key and hasattr(widget, 'setTitle') and not isinstance(widget, AccordionSectionCard):
                widget.setTitle(self.translator.translate(title_key))

        self.populate_speed_presets()

        detailed_platforms = ['YouTube', 'KinoPub / Rezka', 'KinoPub', 'AnimeGO', 'Lampa (vi3000)']
        for platform_name, combo in self.quality_combos.items():
            current_data = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if platform_name in detailed_platforms:
                self.populate_youtube_qualities(combo)
            else:
                self.populate_generic_qualities(combo)
            self.set_combo_by_data(combo, current_data)
            combo.blockSignals(False)

        save_path = self.settings.value('save_path', '')
        if save_path:
            self.save_path_lbl.setText(f'<a href="file:///{save_path}">{save_path}</a>')
        else:
            self.save_path_lbl.setText(self.translator.translate('folder_not_selected'))

        cookies_path = self.settings.value('cookies_path', '')
        if cookies_path:
            self.cookies_lbl.setText(f'<a href="file:///{cookies_path}">{cookies_path}</a>')
        else:
            self.cookies_lbl.setText(self.translator.translate('file_not_selected'))
        self._update_section_summaries()

    def load_settings(self):
        self.disconnect_signals()

        theme = self.settings.value('theme', 'dark')
        self.set_combo_by_data(self.theme_combo, theme)

        self.parallel_downloads_spin.setValue(int(self.settings.value('parallel_downloads', 2)))
        self.auto_retry_spin.setValue(max(0, min(5, int(self.settings.value('auto_retry_count', 2, type=int)))))

        save_path = self.settings.value('save_path', '')
        if save_path:
            self.save_path_lbl.setText(f'<a href="file:///{save_path}">{save_path}</a>')
        else:
            self.save_path_lbl.setText(self.translator.translate('folder_not_selected'))

        self.auto_start_checkbox.setChecked(self.settings.value('auto_start_downloads', False, type=bool))
        self.sniffer_enabled_checkbox.setChecked(self.settings.value('sniffer_enabled', True, type=bool))
        self.sniffer_timeout_spin.setValue(int(self.settings.value('sniffer_timeout', 18, type=int)))
        self.update_sniffer_widgets_state()
        subs_on = self.settings.value('subtitles_enabled', False, type=bool)
        self.subtitles_checkbox.setChecked(subs_on)
        self.subtitles_options_widget.setVisible(subs_on)
        self.subtitles_langs_input.setText(str(self.settings.value('subtitles_langs', 'ru, en') or 'ru, en'))
        self.set_combo_by_data(self.subtitles_mode_combo, self.settings.value('subtitles_mode', 'embed'))
        self.set_combo_by_data(self.subtitles_format_combo, self.settings.value('subtitles_format', 'srt'))
        self.sponsorblock_checkbox.setChecked(self.settings.value('sponsorblock_enabled', False, type=bool))
        self.embed_chapters_checkbox.setChecked(self.settings.value('embed_chapters', True, type=bool))
        self.split_chapters_checkbox.setChecked(self.settings.value('split_chapters', False, type=bool))
        self.archive_checkbox.setChecked(self.settings.value('download_archive_enabled', False, type=bool))
        self.cookies_checkbox.setChecked(self.settings.value('use_cookies', False, type=bool))
        self.tray_checkbox.setChecked(self.settings.value('close_to_tray', True, type=bool))
        self.clipboard_checkbox.setChecked(self.settings.value('clipboard_monitor', False, type=bool))
        self.set_combo_by_data(self.completion_combo, self.settings.value('on_completion_action', 'none'))

        self.set_combo_by_data(self.audio_fmt_combo, self.settings.value('audio_format', 'mp3'))
        self.set_combo_by_data(self.audio_bitrate_combo, str(self.settings.value('audio_bitrate', '192')))
        self.embed_metadata_checkbox.setChecked(self.settings.value('embed_metadata', True, type=bool))
        self.embed_thumbnail_checkbox.setChecked(self.settings.value('embed_thumbnail', True, type=bool))
        self.set_combo_by_data(self.codec_combo, self.settings.value('video_codec_preference', 'auto'))

        cookie_source_type = self.settings.value('cookie_source_type', 'browser')
        self.rb_cookie_file.setChecked(cookie_source_type == 'file')
        self.rb_cookie_browser.setChecked(cookie_source_type != 'file')

        cookies_path = self.settings.value('cookies_path', '')
        if cookies_path:
            self.cookies_lbl.setText(f'<a href="file:///{cookies_path}">{cookies_path}</a>')
        else:
            self.cookies_lbl.setText(self.translator.translate('file_not_selected'))
        self._update_section_summaries()

        cookie_browser = self.settings.value('cookie_browser', 'none')
        self.set_combo_by_data(self.cookie_browser_combo, cookie_browser)

        self.update_cookie_widgets_state()

        # Portable
        self.portable_checkbox.setChecked(self.settings.value('portable_mode', False, type=bool))



        speed_val = self.settings.value('speed_limit', 0, type=int)
        matched = False
        for idx in range(self.speed_combo.count()):
            data = self.speed_combo.itemData(idx)
            if data == speed_val and data != -1:
                self.speed_combo.setCurrentIndex(idx)
                self.custom_speed_widget.setVisible(False)
                matched = True
                break
        if not matched and speed_val > 0:
            for idx in range(self.speed_combo.count()):
                if self.speed_combo.itemData(idx) == -1:
                    self.speed_combo.setCurrentIndex(idx)
                    break
            self.custom_speed_widget.setVisible(True)
            if speed_val >= 1024 * 1024:
                self.custom_speed_spin.setValue(round(speed_val / (1024.0 * 1024.0), 2))
                self.custom_speed_unit.setCurrentIndex(0)
            else:
                self.custom_speed_spin.setValue(round(speed_val / 1024.0, 1))
                self.custom_speed_unit.setCurrentIndex(1)
        elif not matched and speed_val <= 0:
            self.speed_combo.setCurrentIndex(0)
            self.custom_speed_widget.setVisible(False)

        concurrent_frags = self.settings.value('concurrent_fragments', 8, type=int)
        self.frag_spin.setValue(max(1, min(16, concurrent_frags)))

        saved_tpl = str(self.settings.value('filename_template', '{title} [{quality}]') or '{title} [{quality}]')
        matched_tpl = False
        for idx in range(self.filename_template_combo.count()):
            data = self.filename_template_combo.itemData(idx)
            if data == saved_tpl and data != 'custom':
                self.filename_template_combo.setCurrentIndex(idx)
                self.custom_tpl_widget.setVisible(False)
                matched_tpl = True
                break
        if not matched_tpl:
            for idx in range(self.filename_template_combo.count()):
                if self.filename_template_combo.itemData(idx) == 'custom':
                    self.filename_template_combo.setCurrentIndex(idx)
                    break
            self.custom_tpl_input.setText(saved_tpl)
            self.custom_tpl_widget.setVisible(True)

        for platform_name, combo in self.quality_combos.items():
            key = PLATFORM_QUALITY_KEYS.get(platform_name, f"quality_{platform_name.lower()}")
            default_quality = 'bestvideo+bestaudio/best' if platform_name in ['YouTube', 'AnimeGO', 'Lampa (vi3000)'] else 'best'
            quality = self.settings.value(key, default_quality)
            self.set_combo_by_data(combo, quality)

        self.connect_signals()

    def on_setting_changed(self):
        self.settings.setValue('theme', self.theme_combo.currentData())
        self.settings.setValue('auto_start_downloads', self.auto_start_checkbox.isChecked())
        self.settings.setValue('sniffer_enabled', self.sniffer_enabled_checkbox.isChecked())
        self.settings.setValue('sniffer_timeout', self.sniffer_timeout_spin.value())
        self.update_sniffer_widgets_state()
        self.settings.setValue('parallel_downloads', self.parallel_downloads_spin.value())
        self.settings.setValue('auto_retry_count', self.auto_retry_spin.value())
        if hasattr(self.parent_window, 'thread_pool') and self.parent_window.thread_pool:
            self.parent_window.thread_pool.setMaxThreadCount(max(self.parallel_downloads_spin.value() + 8, 10))

        subs_on = self.subtitles_checkbox.isChecked()
        self.settings.setValue('subtitles_enabled', subs_on)
        self.subtitles_options_widget.setVisible(subs_on)
        self.settings.setValue('subtitles_langs', self.subtitles_langs_input.text().strip() or 'ru, en')
        self.settings.setValue('subtitles_mode', self.subtitles_mode_combo.currentData() or 'embed')
        self.settings.setValue('subtitles_format', self.subtitles_format_combo.currentData() or 'srt')
        self.settings.setValue('sponsorblock_enabled', self.sponsorblock_checkbox.isChecked())
        self.settings.setValue('embed_chapters', self.embed_chapters_checkbox.isChecked())
        self.settings.setValue('split_chapters', self.split_chapters_checkbox.isChecked())
        self.settings.setValue('download_archive_enabled', self.archive_checkbox.isChecked())
        self.settings.setValue('use_cookies', self.cookies_checkbox.isChecked())
        self.settings.setValue('close_to_tray', self.tray_checkbox.isChecked())
        self.settings.setValue('clipboard_monitor', self.clipboard_checkbox.isChecked())
        self.settings.setValue('on_completion_action', self.completion_combo.currentData())
        self.settings.setValue('audio_format', self.audio_fmt_combo.currentData())
        self.settings.setValue('audio_bitrate', self.audio_bitrate_combo.currentData())
        self.settings.setValue('embed_metadata', self.embed_metadata_checkbox.isChecked())
        self.settings.setValue('embed_thumbnail', self.embed_thumbnail_checkbox.isChecked())
        self.settings.setValue('video_codec_preference', self.codec_combo.currentData())

        selected_speed_data = self.speed_combo.currentData()
        if selected_speed_data == -1:
            self.custom_speed_widget.setVisible(True)
            unit = self.custom_speed_unit.currentData()
            val = self.custom_speed_spin.value()
            multiplier = (1024 * 1024) if unit == "MB" else 1024
            speed_in_bytes = int(val * multiplier)
            self.settings.setValue('speed_limit', speed_in_bytes)
        else:
            self.custom_speed_widget.setVisible(False)
            speed_in_bytes = selected_speed_data or 0
            self.settings.setValue('speed_limit', speed_in_bytes)

        self.settings.setValue('concurrent_fragments', self.frag_spin.value())

        tpl_data = self.filename_template_combo.currentData()
        if tpl_data == 'custom':
            self.custom_tpl_widget.setVisible(True)
            custom_tpl = self.custom_tpl_input.text().strip() or '{title} [{quality}]'
            self.settings.setValue('filename_template', custom_tpl)
        else:
            self.custom_tpl_widget.setVisible(False)
            self.settings.setValue('filename_template', tpl_data or '{title} [{quality}]')

        if hasattr(self.parent_window, 'update_quick_speed_display'):
            self.parent_window.update_quick_speed_display()
        if self.rb_cookie_file.isChecked():
            self.settings.setValue('cookie_source_type', 'file')
            self.settings.setValue('cookie_source', 'file')
        else:
            self.settings.setValue('cookie_source_type', 'browser')
            browser_value = self.cookie_browser_combo.currentData()
            self.settings.setValue('cookie_source', browser_value)
            self.settings.setValue('cookie_browser', browser_value)

        for platform_name, combo in self.quality_combos.items():
            key = PLATFORM_QUALITY_KEYS.get(platform_name, f"quality_{platform_name.lower()}")
            self.settings.setValue(key, combo.currentData())

        self.settings.sync()
        self.update_cookie_widgets_state()

        if self.sender() == self.theme_combo:
            ThemeManager(self.settings, self.parent_window).apply_theme()
            if hasattr(self.parent_window, 'quick_theme_combo'):
                self.parent_window.quick_theme_combo.blockSignals(True)
                new_theme = self.theme_combo.currentData()
                self.parent_window.quick_theme_combo.setCurrentIndex(0 if new_theme == 'dark' else 1)
                self.parent_window.quick_theme_combo.blockSignals(False)
            self.update_status_indicators()
        self._update_section_summaries()



    def on_clear_archive_clicked(self):
        from .path_manager import get_data_dir
        archive_path = os.path.join(get_data_dir(), 'archive.txt')
        if not os.path.exists(archive_path):
            QMessageBox.information(
                self,
                self.translator.translate('info', 'Информация'),
                self.translator.translate('archive_already_empty', 'Архив загрузок пока пуст.')
            )
            return
        reply = QMessageBox.question(
            self,
            self.translator.translate('clear_archive_btn', 'Очистить архив'),
            self.translator.translate('confirm_clear_archive', 'Удалить список ID ранее скачанных видео (archive.txt)?'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                os.remove(archive_path)
            except Exception as e:
                QMessageBox.warning(self, self.translator.translate('error', 'Ошибка'), str(e))

    def on_cleanup_temp_clicked(self):
        from .path_manager import get_downloads_dir
        from .queue_store import cleanup_temp_download_files

        from .download_task import DownloadTask

        dm = getattr(self.parent_window, 'download_manager', None)

        def has_unfinished_tasks():
            return dm is None or dm.queue_busy or any(
                task.status != DownloadTask.Status.COMPLETED for task in dm.tasks
            )

        if has_unfinished_tasks():
            QMessageBox.warning(
                self,
                self.translator.translate('warning', 'Внимание'),
                self.translator.translate(
                    'cleanup_temp_active_warn',
                    'Перед очисткой завершите или удалите незавершённые задачи из очереди.'
                )
            )
            return

        target_dir = str(self.settings.value('save_path', '') or '').strip() or get_downloads_dir()
        if QMessageBox.question(
            self, self.translator.translate('cleanup_temp_btn'),
            self.translator.translate('cleanup_temp_confirm').format(folder=target_dir),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
        ) != QMessageBox.StandardButton.Yes:
            return
        # The modal dialog runs a nested event loop. A new task may have arrived.
        if has_unfinished_tasks():
            return
        removed, freed = cleanup_temp_download_files(target_dir)
        if removed > 0:
            freed_mb = freed / (1024 * 1024)
            msg = self.translator.translate(
                'cleanup_temp_done',
                'Удалено временных файлов: {count} (освобождено {mb:.1f} МБ).'
            ).format(count=removed, mb=freed_mb)
            if hasattr(self.parent_window, 'update_disk_space'):
                self.parent_window.update_disk_space()
        else:
            msg = self.translator.translate('cleanup_temp_none', 'Осиротевшие временные файлы не найдены.')
        QMessageBox.information(self, self.translator.translate('info', 'Информация'), msg)

    def on_export_backup_clicked(self):
        from .path_manager import get_data_dir
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.translator.translate('export_backup_title', 'Экспорт настроек, истории и очереди'),
            'umd_backup.zip',
            'ZIP Archives (*.zip)'
        )
        if not path:
            return
        if getattr(self.parent_window, '_history_manager', None) is not None:
            self.parent_window._history_manager.flush()
        elif getattr(self.parent_window, '_history_page', None) and hasattr(self.parent_window._history_page, 'history_manager'):
            self.parent_window._history_page.history_manager.flush()
        manager = getattr(self.parent_window, 'download_manager', None)
        if manager is not None and not manager.save_queue():
            QMessageBox.warning(self, self.translator.translate('error'), self.translator.translate('backup_queue_error'))
            return
        ok, res = export_app_backup(self.settings, get_data_dir(), path)
        if ok:
            QMessageBox.information(
                self,
                self.translator.translate('success', 'Успешно'),
                self.translator.translate('export_backup_ok', 'Резервная копия успешно сохранена.')
            )
        else:
            QMessageBox.warning(self, self.translator.translate('error', 'Ошибка'), res)

    def on_import_backup_clicked(self):
        from .path_manager import get_data_dir
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.translator.translate('import_backup_title', 'Импорт настроек, истории и очереди'),
            '',
            'ZIP Archives (*.zip)'
        )
        if not path:
            return
        manager = getattr(self.parent_window, 'download_manager', None)
        if manager is not None and manager.queue_busy:
            QMessageBox.warning(self, self.translator.translate('warning'), self.translator.translate('backup_busy'))
            return
        ok, count = import_app_backup(self.settings, get_data_dir(), path, manager)
        if ok:
            self.load_settings()
            ThemeManager(self.settings, self.parent_window).apply_theme()
            if getattr(self.parent_window, '_history_page', None):
                self.parent_window._history_page.history_manager._load()
                self.parent_window._history_page.load_history()
            elif getattr(self.parent_window, '_history_manager', None) is not None:
                self.parent_window._history_manager._load()
            QMessageBox.information(
                self,
                self.translator.translate('success', 'Успешно'),
                self.translator.translate('import_backup_ok', 'Импортировано параметров: {count}.').format(count=count)
            )
        else:
            QMessageBox.warning(
                self,
                self.translator.translate('error', 'Ошибка'),
                self.translator.translate('import_backup_fail', 'Не удалось прочитать файл резервной копии.')
            )

    def update_cookie_widgets_state(self):
        use_cookies = self.cookies_checkbox.isChecked()
        self.cookies_options_widget.setVisible(use_cookies)
        show_file = use_cookies and self.rb_cookie_file.isChecked()
        self.cookie_file_status.set_path(self.settings.value("cookies_path", "") if show_file else "")
        if use_cookies:
            is_file = self.rb_cookie_file.isChecked()
            self.rb_cookie_file.setEnabled(True)
            self.cookies_btn.setEnabled(is_file)
            self.cookie_browser_combo.setEnabled(not is_file)
            self.btn_test_cookies.setEnabled(not is_file)

    def on_portable_toggled(self, checked):
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(sys.executable)
        else:
            base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
        data_dir = os.path.join(base_dir, 'data')
        os.makedirs(data_dir, exist_ok=True)
        portable_marker = os.path.join(data_dir, 'portable.dat')
        ini_path = os.path.join(data_dir, 'settings.ini')

        self.settings.setValue('portable_mode', checked)
        if checked:
            try:
                with open(portable_marker, 'w', encoding='utf-8') as f:
                    f.write("portable=1\n")
                ini_settings = QSettings(ini_path, QSettings.Format.IniFormat)
                for key in self.settings.allKeys():
                    ini_settings.setValue(key, self.settings.value(key))
                ini_settings.sync()
                QMessageBox.information(
                    self,
                    "Портативный режим",
                    "Портативный режим активирован!\nНастройки сохранены в data/settings.ini.\nПри следующем запуске программа будет работать полностью автономно с флешки/папки."
                )
            except Exception as e:
                logger.error(f"Error enabling portable mode: {e}")
        else:
            try:
                if os.path.exists(portable_marker):
                    os.remove(portable_marker)
                QMessageBox.information(
                    self,
                    "Портативный режим",
                    "Портативный режим отключен. Настройки будут сохраняться в системе."
                )
            except Exception as e:
                logger.error(f"Error disabling portable mode: {e}")
        self.settings.sync()



    def on_test_cookies_clicked(self):
        browser = self.cookie_browser_combo.currentData()
        if not browser or browser == 'none':
            self.lbl_cookie_status.setText(self.translator.translate("settings_select_browser"))
            self.lbl_cookie_status.setObjectName("StatusLabelDanger")
            self._polish_widget(self.lbl_cookie_status)
            return

        self.btn_test_cookies.setEnabled(False)
        self.lbl_cookie_status.setText(f"Чтение cookies из {browser.capitalize()}...")
        self.lbl_cookie_status.setObjectName("ActionLinkLabel")
        self._polish_widget(self.lbl_cookie_status)

        self._cookie_thread = CookieTestThread(browser, self)
        self._cookie_thread.result_ready.connect(self._on_cookies_test_result)
        self._cookie_thread.finished.connect(lambda: self.btn_test_cookies.setEnabled(True))
        self._cookie_thread.start()

    def _on_cookies_test_result(self, ok, msg):
        self.lbl_cookie_status.setText(msg)
        self.lbl_cookie_status.setObjectName("StatusLabelSuccess" if ok else "StatusLabelDanger")
        self._polish_widget(self.lbl_cookie_status)
        self.btn_test_cookies.setEnabled(True)

    @staticmethod
    def _polish_widget(widget):
        style = widget.style() if widget else None
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)

    def show_cookie_help_dialog(self):
        from PyQt6.QtWidgets import QMessageBox
        from PyQt6.QtGui import QDesktopServices
        from PyQt6.QtCore import QUrl

        box = QMessageBox(self)
        box.setWindowTitle("Использование cookies авторизации")
        box.setText(
            "<b>Использование cookies браузера:</b><br><br>"
            "Программа безопасно считывает сохраненную сессию выбранного браузера для загрузки закрытых видео.<br><br>"
            "- Если браузер запущен и блокирует свою базу данных, закройте браузер перед началом скачивания.<br><br>"
            "- <b>Надежный способ:</b> экспортировать файл cookie через расширение "
            "<b>Get cookies.txt LOCALLY</b> и выбрать его в пункте <b>«Файл cookie»</b>."
        )
        btn_open = box.addButton("Открыть расширение в магазине Chrome", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Понятно", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() == btn_open:
            QDesktopServices.openUrl(QUrl("https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc"))


    def on_select_save_path(self):
        folder = QFileDialog.getExistingDirectory(self, self.translator.translate('select_save_folder'))
        if folder:
            self.save_path_lbl.setText(f'<a href="file:///{folder}">{folder}</a>')
            self.settings.setValue('save_path', folder)
            self.settings.sync()

    def on_select_cookies_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, self.translator.translate('select_cookies_file'), '',
                                                   'Text Files (*.txt *.cookies);;All Files (*)')
        if file_path:
            self.cookies_lbl.setText(f'<a href="file:///{file_path}">{file_path}</a>')
            self.settings.setValue('cookies_path', file_path)
            self.update_cookie_widgets_state()
            self.settings.sync()

    def set_combo_by_data(self, combo, data):
        for i in range(combo.count()):
            if combo.itemData(i) == data:
                combo.setCurrentIndex(i)
                break

    def scroll_to_quality_settings(self):
        if hasattr(self, 'quality_group_box') and self.quality_group_box and hasattr(self, 'scroll_area'):
            if hasattr(self.quality_group_box, 'set_expanded'):
                self.quality_group_box.set_expanded(True)
            QTimer.singleShot(
                20,
                lambda: self.scroll_area.ensureWidgetVisible(self.quality_group_box, 0, 20),
            )

    def update_theme_icons(self):
        """Обновляет иконки на кнопках вкладки настроек при смене темы."""
        if hasattr(self, 'save_path_btn'):
            self.save_path_btn.setIcon(FluentIcon.FOLDER)
        if hasattr(self, 'btn_test_cookies'):
            self.btn_test_cookies.setIcon(FluentIcon.ACCEPT)
        if hasattr(self, 'btn_cookie_help'):
            self.btn_cookie_help.setIcon(FluentIcon.HELP)
        if hasattr(self, 'cookies_btn'):
            self.cookies_btn.setIcon(FluentIcon.DOCUMENT)
        if hasattr(self, 'btn_copy_deno_cmd'):
            self.btn_copy_deno_cmd.setIcon(FluentIcon.COPY)
        if hasattr(self, 'btn_test_net'):
            self.btn_test_net.setIcon(FluentIcon.SPEED_HIGH)
        self.update_status_indicators()

    def _update_section_summaries(self):
        """Обновляет краткие сводки и бейджи в заголовках аккордеонов."""
        sections = getattr(self, 'accordion_sections', {})
        if not sections:
            return

        if 'download_storage' in sections:
            save_path = str(self.settings.value('save_path', '') or '')
            short_path = os.path.basename(save_path.rstrip('/\\')) or save_path
            threads = int(self.settings.value('parallel_downloads', 2) or 2)
            sections['download_storage'].set_summary(
                f"{short_path or self.translator.translate('folder_not_selected')} · {threads}×"
            )

        if 'formats_codecs' in sections and hasattr(self, 'audio_fmt_combo'):
            fmt = str(self.audio_fmt_combo.currentData() or 'mp3').upper()
            codec = str(self.codec_combo.currentData() or 'auto')
            sections['formats_codecs'].set_summary(f"{fmt} · {codec}")

        if 'quality' in sections and hasattr(self, 'quality_combos'):
            yt_combo = self.quality_combos.get('YouTube')
            yt_text = yt_combo.currentText() if yt_combo else ''
            sections['quality'].set_summary(f"YouTube: {yt_text}" if yt_text else "")

        if 'sniffer' in sections and hasattr(self, 'sniffer_enabled_checkbox'):
            on = self.sniffer_enabled_checkbox.isChecked()
            badge_text = self.translator.translate(
                'settings_summary_on' if on else 'settings_summary_off',
                'Включено' if on else 'Отключено',
            )
            sections['sniffer'].set_status_badge(badge_text, 'success' if on else 'muted')

        if 'cookies' in sections and hasattr(self, 'cookies_checkbox'):
            on = self.cookies_checkbox.isChecked()
            browser = self.cookie_browser_combo.currentData() if hasattr(self, 'cookie_browser_combo') else 'none'
            source = ""
            if on and self.rb_cookie_file.isChecked():
                source = self.translator.translate("cookie_file")
            elif on and browser and browser != 'none':
                source = str(browser).capitalize()
            sections['cookies'].set_summary(source)
            badge_text = self.translator.translate(
                'settings_summary_on' if on else 'settings_summary_off',
                'Включено' if on else 'Отключено',
            )
            sections['cookies'].set_status_badge(badge_text, 'success' if on else 'muted')

        if 'app_system' in sections:
            theme = str(self.settings.value('theme', 'dark') or 'dark').capitalize()
            lang = self.translator.current_language.upper()
            sections['app_system'].set_summary(f"{theme} · {lang}")

    def update_status_indicators(self):
        """Обновляет индикаторы Deno, FFmpeg и Playwright с устойчивыми к смене темы стилями."""
        env_cache = getattr(self, '_env_status_cache', None)
        if env_cache is None:
            import importlib.util
            deno_installed = bool(shutil.which('deno') or os.path.exists(os.path.expanduser('~/.deno/bin/deno.exe')))
            ffmpeg_ok = bool(hasattr(self.parent_window, 'ffmpeg_path') and self.parent_window.ffmpeg_path and os.path.exists(self.parent_window.ffmpeg_path))
            has_playwright = importlib.util.find_spec('playwright') is not None
            has_edge_or_chrome = any(os.path.exists(p) for p in [
                os.path.join(os.environ.get('ProgramFiles(x86)', 'C:\\Program Files (x86)'), 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                os.path.join(os.environ.get('ProgramFiles', 'C:\\Program Files'), 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                os.path.join(os.environ.get('ProgramFiles', 'C:\\Program Files'), 'Google', 'Chrome', 'Application', 'chrome.exe'),
                os.path.join(os.environ.get('ProgramFiles(x86)', 'C:\\Program Files (x86)'), 'Google', 'Chrome', 'Application', 'chrome.exe')
            ]) or bool(shutil.which('msedge') or shutil.which('chrome'))
            env_cache = (deno_installed, ffmpeg_ok, has_playwright, has_edge_or_chrome)
            self._env_status_cache = env_cache
        else:
            deno_installed, ffmpeg_ok, has_playwright, has_edge_or_chrome = env_cache

        if hasattr(self, 'lbl_deno_icon') and hasattr(self, 'lbl_deno_status'):
            if deno_installed:
                self.lbl_deno_icon.setIcon(FluentIcon.ACCEPT.colored(QColor('#107c41'), QColor('#10b981')))
                self.lbl_deno_status.setText(self.translator.translate("settings_installed"))
                self.lbl_deno_status.setObjectName("StatusLabelSuccess")
            else:
                self.lbl_deno_icon.setIcon(FluentIcon.INFO.colored(QColor('#b45309'), QColor('#f59e0b')))
                self.lbl_deno_status.setText(self.translator.translate("settings_missing_rec"))
                self.lbl_deno_status.setObjectName("StatusLabelWarning")

            f = self.lbl_deno_status.font()
            f.setBold(True)
            self.lbl_deno_status.setFont(f)
            self._polish_widget(self.lbl_deno_status)

        if hasattr(self, 'btn_copy_deno_cmd'):
            self.btn_copy_deno_cmd.setVisible(not deno_installed)

        if hasattr(self, 'lbl_ff_icon') and hasattr(self, 'lbl_ff_status'):
            if ffmpeg_ok:
                self.lbl_ff_icon.setIcon(FluentIcon.ACCEPT.colored(QColor('#107c41'), QColor('#10b981')))
                self.lbl_ff_status.setText(self.translator.translate("settings_ff_active"))
                self.lbl_ff_status.setObjectName("StatusLabelSuccess")
            else:
                self.lbl_ff_icon.setIcon(FluentIcon.CLOSE.colored(QColor('#dc2626'), QColor('#ef4444')))
                self.lbl_ff_status.setText(self.translator.translate("settings_missing"))
                self.lbl_ff_status.setObjectName("StatusLabelDanger")

            f = self.lbl_ff_status.font()
            f.setBold(True)
            self.lbl_ff_status.setFont(f)
            self._polish_widget(self.lbl_ff_status)

        if hasattr(self, 'lbl_playwright_icon') and hasattr(self, 'lbl_playwright_status'):
            if has_playwright and has_edge_or_chrome:
                self.lbl_playwright_icon.setIcon(FluentIcon.ACCEPT.colored(QColor('#107c41'), QColor('#10b981')))
                self.lbl_playwright_status.setText(self.translator.translate("settings_pw_active"))
                self.lbl_playwright_status.setObjectName("StatusLabelSuccess")
            elif has_playwright:
                self.lbl_playwright_icon.setIcon(FluentIcon.INFO.colored(QColor('#b45309'), QColor('#f59e0b')))
                self.lbl_playwright_status.setText(self.translator.translate("settings_pw_browser"))
                self.lbl_playwright_status.setObjectName("StatusLabelWarning")
            else:
                self.lbl_playwright_icon.setIcon(FluentIcon.INFO.colored(QColor('#b45309'), QColor('#f59e0b')))
                self.lbl_playwright_status.setText(self.translator.translate("settings_pw_missing"))
                self.lbl_playwright_status.setObjectName("StatusLabelWarning")

            f_pw = self.lbl_playwright_status.font()
            f_pw.setBold(True)
            self.lbl_playwright_status.setFont(f_pw)
            self._polish_widget(self.lbl_playwright_status)

        if hasattr(self, 'btn_copy_playwright_cmd'):
            self.btn_copy_playwright_cmd.setVisible(not (has_playwright and has_edge_or_chrome))

        diag_card = getattr(self, 'accordion_sections', {}).get('diagnostics')
        if diag_card is not None:
            all_ok = ffmpeg_ok and has_playwright and has_edge_or_chrome
            diag_card.set_summary(
                f"FFmpeg: {'OK' if ffmpeg_ok else '—'} · Sniffer: {'OK' if (has_playwright and has_edge_or_chrome) else '—'} · Deno: {'OK' if deno_installed else '—'}"
            )
            diag_card.set_status_badge(
                self.translator.translate(
                    'settings_summary_ok' if all_ok else 'settings_summary_attention',
                    'Готово' if all_ok else 'Требует внимания',
                ),
                'success' if all_ok else ('danger' if not ffmpeg_ok else 'warning'),
            )
