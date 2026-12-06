import atexit
import json
import logging
import os
import threading
import weakref
from datetime import datetime

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    ComboBox,
    FluentIcon,
    PushButton,
    SearchLineEdit,
    SubtitleLabel,
    Theme,
    isDarkTheme,
)

from .ui_components import EmptyStateCard

logger = logging.getLogger(__name__)

_HISTORY_CARD_SIZE = QSize(560, 82)
_INITIAL_MATERIALIZE = 24
_HISTORY_ICON_CACHE: dict[bool, dict[str, object]] = {}


def _get_history_icons(is_dark: bool) -> dict[str, object]:
    cached = _HISTORY_ICON_CACHE.get(is_dark)
    if cached is not None:
        return cached
    theme = Theme.DARK if is_dark else Theme.LIGHT
    icons = {
        'sync': FluentIcon.SYNC.icon(theme),
        'folder': FluentIcon.FOLDER.icon(theme),
        'link': FluentIcon.LINK.icon(theme),
        'delete': FluentIcon.DELETE.icon(theme),
    }
    _HISTORY_ICON_CACHE[is_dark] = icons
    return icons


class HistoryManager:
    """JSON-backed download history storage (max 500 entries) with debounced async disk writes."""

    SAVE_DEBOUNCE_SEC = 0.5

    def __init__(self, data_dir):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.history_file = os.path.join(data_dir, 'history.json')
        self._history = []
        self._save_lock = threading.Lock()
        self._save_timer: threading.Timer | None = None
        self._dirty = False
        self._load()

        self_ref = weakref.ref(self)

        def _flush_on_exit():
            inst = self_ref()
            if inst is not None:
                inst.flush()

        atexit.register(_flush_on_exit)

    def _load(self):
        try:
            if os.path.exists(self.history_file):
                if _orjson is not None:
                    with open(self.history_file, 'rb') as f:
                        self._history = _orjson.loads(f.read())
                else:
                    with open(self.history_file, 'r', encoding='utf-8') as f:
                        self._history = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load history: {e}")
            self._history = []

    def _write_snapshot(self, snapshot: list):
        if not os.path.isdir(self.data_dir):
            return
        try:
            tmp_file = f"{self.history_file}.tmp.{os.getpid()}.{threading.get_ident()}"
            if _orjson is not None:
                with open(tmp_file, 'wb') as f:
                    f.write(_orjson.dumps(snapshot, option=_orjson.OPT_INDENT_2))
            else:
                with open(tmp_file, 'w', encoding='utf-8') as f:
                    json.dump(snapshot, f, ensure_ascii=False, indent=2)
            os.replace(tmp_file, self.history_file)
        except Exception as e:
            logger.error(f"Failed to save history: {e}")

    def _schedule_save(self):
        with self._save_lock:
            self._dirty = True
            if self._save_timer is not None:
                self._save_timer.cancel()
            timer = threading.Timer(self.SAVE_DEBOUNCE_SEC, self.flush)
            timer.daemon = True
            self._save_timer = timer
            timer.start()

    def flush(self):
        """Immediately writes pending history changes to disk if dirty."""
        snapshot = None
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            if not self._dirty:
                return
            snapshot = [dict(e) for e in self._history]
            self._dirty = False
        if snapshot is not None:
            self._write_snapshot(snapshot)

    def _save(self):
        self._schedule_save()

    def add_entry(self, url, title, platform, status, file_path=None):
        with self._save_lock:
            # Update a recent matching entry instead of duplicating it.
            for existing in self._history[:30]:
                if existing.get('url') == url:
                    existing['title'] = title or existing.get('title')
                    existing['platform'] = platform or existing.get('platform')
                    existing['status'] = status
                    if file_path:
                        existing['file_path'] = file_path
                    existing['date'] = datetime.now().isoformat()
                    self._dirty = True
                    res = existing
                    break
            else:
                max_id = max((e.get('id', 0) for e in self._history if isinstance(e.get('id'), int)), default=0)
                entry = {
                    'id': max_id + 1,
                    'url': url,
                    'title': title,
                    'platform': platform,
                    'status': status,
                    'file_path': file_path,
                    'date': datetime.now().isoformat(),
                }
                self._history.insert(0, entry)

                if len(self._history) > 500:
                    self._history = self._history[:500]
                self._dirty = True
                res = entry
        self._schedule_save()
        return res

    def get_all(self):
        return self._history.copy()

    def get_all_ref(self):
        return self._history

    def search(self, query):
        query = query.lower()
        return [
            entry
            for entry in self._history
            if query in entry.get('title', '').lower() or query in entry.get('url', '').lower()
        ]

    def clear(self):
        with self._save_lock:
            self._history = []
        self._schedule_save()

    def remove_entry(self, entry_id):
        with self._save_lock:
            self._history = [e for e in self._history if e.get('id') != entry_id]
        self._schedule_save()


def _format_entry_date(date_str: str) -> str:
    if not date_str:
        return ''
    # Fast path for standard ISO-8601 'YYYY-MM-DDTHH:MM...'
    if len(date_str) >= 16 and date_str[10] in ('T', ' '):
        return f"{date_str[:10]} {date_str[11:16]}"
    try:
        return datetime.fromisoformat(date_str).strftime('%Y-%m-%d %H:%M')
    except Exception:
        return date_str[:16] if len(date_str) > 16 else date_str


def _status_badge_object_name(status: str) -> str:
    if status == 'completed':
        return 'StatusBadgeSuccess'
    if status == 'error':
        return 'StatusBadgeDanger'
    if status == 'stopped':
        return 'StatusBadgeWarning'
    return 'StatusBadgeMuted'


class HistoryItemWidget(QFrame):
    """Compact Fluent card for a single history entry matching DownloadItem geometry."""

    redownload_requested = pyqtSignal(dict)
    open_file_requested = pyqtSignal(dict)
    copy_link_requested = pyqtSignal(dict)
    remove_requested = pyqtSignal(dict)

    def __init__(self, entry: dict, translator, parent=None, exists_cache: dict | None = None):
        super().__init__(parent)
        self.entry = entry
        self.translator = translator
        self._is_selected = False
        self._is_dark = isDarkTheme()
        self.setObjectName('HistoryItem')

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)

        self.title_label = QLabel(self)
        self.title_label.setObjectName('TitleLabel')
        self.title_label.setWordWrap(False)
        info_layout.addWidget(self.title_label)

        self.url_label = QLabel(self)
        self.url_label.setObjectName('UrlLabel')
        info_layout.addWidget(self.url_label)

        meta_layout = QHBoxLayout()
        meta_layout.setSpacing(6)
        meta_layout.setContentsMargins(0, 2, 0, 0)

        self.platform_badge = QLabel(self)
        self.platform_badge.setObjectName('StatsPill')
        meta_layout.addWidget(self.platform_badge)

        self.status_badge = QLabel(self)
        meta_layout.addWidget(self.status_badge)

        self.date_label = QLabel(self)
        self.date_label.setObjectName('HintLabel')
        meta_layout.addWidget(self.date_label)
        meta_layout.addStretch(1)

        info_layout.addLayout(meta_layout)
        layout.addLayout(info_layout, 1)

        actions_layout = QHBoxLayout()
        actions_layout.setSpacing(4)

        icons = _get_history_icons(self._is_dark)
        icon_sz = QSize(16, 16)

        def _make_btn(icon_key: str, tip_key: str, tip_default: str):
            btn = QToolButton(self)
            btn.setObjectName('CardActionBtn')
            btn.setAutoRaise(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(32, 32)
            btn.setIconSize(icon_sz)
            btn.setIcon(icons[icon_key])
            btn.setToolTip(self.translator.translate(tip_key, tip_default))
            return btn

        self.btn_redownload = _make_btn('sync', 'history_redownload_tooltip', 'Скачать повторно')
        self.btn_redownload.clicked.connect(lambda: self.redownload_requested.emit(self.entry))
        actions_layout.addWidget(self.btn_redownload)

        self.btn_open_file = _make_btn('folder', 'history_open_file_tooltip', 'Открыть файл')
        self.btn_open_file.clicked.connect(lambda: self.open_file_requested.emit(self.entry))
        actions_layout.addWidget(self.btn_open_file)

        self.btn_copy = _make_btn('link', 'history_copy_link_tooltip', 'Копировать ссылку')
        self.btn_copy.clicked.connect(lambda: self.copy_link_requested.emit(self.entry))
        actions_layout.addWidget(self.btn_copy)

        self.btn_remove = _make_btn('delete', 'history_remove_tooltip', 'Удалить из истории')
        self.btn_remove.clicked.connect(lambda: self.remove_requested.emit(self.entry))
        actions_layout.addWidget(self.btn_remove)

        layout.addLayout(actions_layout)
        self.set_entry(entry, exists_cache=exists_cache)

    def set_entry(self, entry: dict, exists_cache: dict | None = None, refresh_tooltips: bool = False):
        self.entry = entry
        full_title = entry.get('title') or 'Unknown'
        display_title = full_title if len(full_title) <= 90 else f"{full_title[:87]}..."
        self.title_label.setText(display_title)
        self.title_label.setToolTip(full_title)

        url = entry.get('url', '') or ''
        display_url = url if len(url) <= 80 else f"{url[:77]}..."
        self.url_label.setText(display_url)
        self.url_label.setToolTip(url)

        self.platform_badge.setText(entry.get('platform') or 'Unknown')

        status = entry.get('status', 'unknown') or 'unknown'
        status_text = self.translator.translate(f'status_{status}', status.capitalize())
        badge_obj = _status_badge_object_name(status)
        if self.status_badge.objectName() != badge_obj:
            self.status_badge.setObjectName(badge_obj)
            st = self.status_badge.style()
            if st is not None:
                st.unpolish(self.status_badge)
                st.polish(self.status_badge)
        self.status_badge.setText(status_text)

        self.date_label.setText(_format_entry_date(entry.get('date', '')))

        file_path = entry.get('file_path') or ''
        if file_path:
            if exists_cache is not None:
                has_file = exists_cache.get(file_path)
                if has_file is None:
                    has_file = os.path.exists(file_path)
                    exists_cache[file_path] = has_file
            else:
                has_file = os.path.exists(file_path)
        else:
            has_file = False
        self.btn_open_file.setVisible(has_file)

        if refresh_tooltips:
            self.btn_redownload.setToolTip(self.translator.translate('history_redownload_tooltip', 'Скачать повторно'))
            self.btn_open_file.setToolTip(self.translator.translate('history_open_file_tooltip', 'Открыть файл'))
            self.btn_copy.setToolTip(self.translator.translate('history_copy_link_tooltip', 'Копировать ссылку'))
            self.btn_remove.setToolTip(self.translator.translate('history_remove_tooltip', 'Удалить из истории'))

    def update_theme_icons(self, is_dark: bool):
        if self._is_dark == is_dark:
            return
        self._is_dark = is_dark
        icons = _get_history_icons(is_dark)
        self.btn_redownload.setIcon(icons['sync'])
        self.btn_open_file.setIcon(icons['folder'])
        self.btn_copy.setIcon(icons['link'])
        self.btn_remove.setIcon(icons['delete'])
        if self._is_selected:
            self.update()

    def set_selected(self, selected: bool):
        if self._is_selected != selected:
            self._is_selected = selected
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._is_selected:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#4cc2ff') if self._is_dark else QColor('#005fb8'))
        pill_h = min(42, max(20, self.height() - 36))
        pill_y = (self.height() - pill_h) / 2.0
        painter.drawRoundedRect(QRectF(4.0, pill_y, 3.0, float(pill_h)), 1.5, 1.5)

    def sizeHint(self):
        return _HISTORY_CARD_SIZE


class HistoryTab(QWidget):
    """Unified card-based History tab matching Downloads styling, filters, and empty states."""

    redownload_requested = pyqtSignal(str)
    redownload_timerange_requested = pyqtSignal(str)
    go_downloads_requested = pyqtSignal()

    def __init__(self, translator, parent=None, history_manager=None):
        super().__init__(parent)
        self.translator = translator
        self.parent_window = parent
        self.current_status_filter = 'all'
        self._selected_widgets: set[HistoryItemWidget] = set()
        self._last_platforms_sig = None

        if history_manager is not None:
            self.history_manager = history_manager
        else:
            from app.path_manager import get_data_dir

            data_dir = get_data_dir()
            self.history_manager = HistoryManager(data_dir)

        self.initUI()
        self.load_history()

    def initUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        # Page header: title + stats pill + top actions
        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        self.header_label = SubtitleLabel(
            self.translator.translate('history_title', 'Download History'),
            self,
        )
        self.header_label.setObjectName('PageTitle')
        header_row.addWidget(self.header_label)

        self.stats_label = QLabel('', self)
        self.stats_label.setObjectName('StatsPill')
        header_row.addWidget(self.stats_label)

        header_row.addStretch(1)

        self.btn_refresh = PushButton(
            FluentIcon.SYNC,
            self.translator.translate('refresh', 'Refresh'),
            self,
        )
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.clicked.connect(self.load_history)
        header_row.addWidget(self.btn_refresh)

        self.btn_clear_all = PushButton(
            FluentIcon.DELETE,
            self.translator.translate('clear_all_history', 'Clear All'),
            self,
        )
        self.btn_clear_all.setFixedHeight(32)
        self.btn_clear_all.clicked.connect(self.clear_history)
        header_row.addWidget(self.btn_clear_all)

        layout.addLayout(header_row)

        # Unified filter toolbar matching Downloads
        self.filter_toolbar = QFrame(self)
        self.filter_toolbar.setObjectName('FilterBarCard')
        ft_layout = QHBoxLayout(self.filter_toolbar)
        ft_layout.setContentsMargins(10, 8, 10, 8)
        ft_layout.setSpacing(6)

        self.btn_filter_all = PushButton(self.translator.translate('filter_all', 'Все'), self)
        self.btn_filter_completed = PushButton(
            self.translator.translate('filter_completed', 'Завершенные'),
            self,
        )
        self.btn_filter_errors = PushButton(
            self.translator.translate('filter_errors', 'Ошибки'),
            self,
        )
        self.btn_filter_stopped = PushButton(
            self.translator.translate('filter_stopped', 'Остановленные'),
            self,
        )

        self.filter_btn_group = QButtonGroup(self)
        filter_buttons = [
            (0, 'all', self.btn_filter_all),
            (1, 'completed', self.btn_filter_completed),
            (2, 'error', self.btn_filter_errors),
            (3, 'stopped', self.btn_filter_stopped),
        ]
        for btn_id, status_key, btn in filter_buttons:
            btn.setFixedHeight(30)
            btn.setCheckable(True)
            btn.setProperty('status_key', status_key)
            self.filter_btn_group.addButton(btn, btn_id)
            ft_layout.addWidget(btn)

        self.btn_filter_all.setChecked(True)
        self.filter_btn_group.idClicked.connect(self._on_status_filter_clicked)

        ft_layout.addStretch(1)

        self.platform_combo = ComboBox(self)
        self.platform_combo.setFixedHeight(30)
        self.platform_combo.setMinimumWidth(145)
        self.platform_combo.currentIndexChanged.connect(lambda _idx: self._apply_filters())
        ft_layout.addWidget(self.platform_combo)

        self.search_input = SearchLineEdit(self)
        self.search_input.setPlaceholderText(
            self.translator.translate('search_history', 'Search by title or URL...')
        )
        self.search_input.setMinimumWidth(180)
        self.search_input.setMaximumWidth(260)
        self.search_input.setFixedHeight(30)
        self.search_input.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.search_input.textChanged.connect(self.on_search)
        ft_layout.addWidget(self.search_input)

        layout.addWidget(self.filter_toolbar)

        # Stacked content: cards list vs empty / no-results state card
        self.content_stack = QStackedWidget(self)

        self.history_list = QListWidget(self)
        self.history_list.setObjectName('DownloadsList')
        self.history_list.setSpacing(6)
        self.history_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_list.customContextMenuRequested.connect(self.show_context_menu)
        self.history_list.itemSelectionChanged.connect(self._sync_selection_states)
        self.history_list.verticalScrollBar().valueChanged.connect(self._on_history_scroll)
        self.content_stack.addWidget(self.history_list)

        self.empty_container = QWidget(self)
        empty_layout = QVBoxLayout(self.empty_container)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_card = EmptyStateCard(
            icon=FluentIcon.HISTORY,
            title=self.translator.translate('history_empty_title', 'История загрузок пока пуста'),
            subtitle=self.translator.translate(
                'history_empty_subtitle',
                'Завершённые и остановленные загрузки появятся здесь для быстрого повтора и доступа к файлам.',
            ),
            action_text=self.translator.translate('history_go_downloads', 'Перейти к загрузкам'),
            action_callback=self.go_downloads_requested.emit,
            parent=self.empty_container,
        )
        self.empty_card.setMinimumWidth(420)
        self.empty_card.setMaximumWidth(560)
        empty_layout.addWidget(self.empty_card, 0, Qt.AlignmentFlag.AlignCenter)
        self.content_stack.addWidget(self.empty_container)

        layout.addWidget(self.content_stack, 1)

    def _on_status_filter_clicked(self, btn_id: int):
        mapping = {0: 'all', 1: 'completed', 2: 'error', 3: 'stopped'}
        self.current_status_filter = mapping.get(btn_id, 'all')
        self._apply_filters()

    def _populate_platforms(self, entries: list[dict]):
        current_platform = (
            self.platform_combo.currentData() if self.platform_combo.count() > 0 else 'all'
        )
        if not current_platform:
            current_platform = 'all'

        seen_set = set()
        for entry in entries:
            p = (entry.get('platform') or '').strip()
            if p:
                seen_set.add(p)

        sorted_plats = tuple(sorted(seen_set, key=str.lower))
        lang = getattr(self.translator, 'current_language', 'ru')
        sig = (lang, sorted_plats)
        if sig == self._last_platforms_sig and self.platform_combo.count() > 0:
            return
        self._last_platforms_sig = sig

        self.platform_combo.blockSignals(True)
        self.platform_combo.clear()
        self.platform_combo.addItem(
            self.translator.translate('all_platforms', 'Все платформы'),
            icon=FluentIcon.GLOBE,
            userData='all',
        )
        target_idx = 0
        for idx, plat in enumerate(sorted_plats, start=1):
            self.platform_combo.addItem(plat, userData=plat)
            if plat == current_platform:
                target_idx = idx
        self.platform_combo.setCurrentIndex(target_idx)
        self.platform_combo.blockSignals(False)

    def load_history(self):
        """Load and display history."""
        entries = self.history_manager.get_all_ref()
        self._populate_platforms(entries)
        self._update_stats(entries)
        self._apply_filters(entries, force_rebind=True)

    def _filter_entries(self, entries: list[dict]) -> list[dict]:
        query = self.search_input.text().strip().lower()
        selected_platform = (
            self.platform_combo.currentData() if self.platform_combo.count() > 0 else 'all'
        )
        if not selected_platform:
            selected_platform = 'all'

        status_filter = self.current_status_filter
        if status_filter == 'all' and selected_platform == 'all' and not query:
            return entries

        filtered = []
        for entry in entries:
            if status_filter != 'all' and entry.get('status') != status_filter:
                continue
            if selected_platform != 'all' and (entry.get('platform') or '').strip() != selected_platform:
                continue
            if query:
                title = (entry.get('title') or '').lower()
                url = (entry.get('url') or '').lower()
                if query not in title and query not in url:
                    continue
            filtered.append(entry)
        return filtered

    def _apply_filters(self, all_entries: list[dict] | None = None, force_rebind: bool = False):
        if all_entries is None:
            all_entries = self.history_manager.get_all_ref()

        filtered = self._filter_entries(all_entries)
        self._populate_list(filtered, force_rebind=force_rebind)

        if not all_entries:
            self.empty_card.set_state(
                icon=FluentIcon.HISTORY,
                title=self.translator.translate('history_empty_title', 'История загрузок пока пуста'),
                subtitle=self.translator.translate(
                    'history_empty_subtitle',
                    'Завершённые и остановленные загрузки появятся здесь для быстрого повтора и доступа к файлам.',
                ),
                action_text=self.translator.translate('history_go_downloads', 'Перейти к загрузкам'),
                action_callback=self.go_downloads_requested.emit,
            )
            self.content_stack.setCurrentWidget(self.empty_container)
        elif not filtered:
            self.empty_card.set_state(
                icon=FluentIcon.SEARCH,
                title=self.translator.translate('history_no_results_title', 'В истории ничего не найдено'),
                subtitle=self.translator.translate(
                    'history_no_results_subtitle',
                    'Попробуйте изменить строку поиска, фильтр статуса или выбранную платформу.',
                ),
                action_text=self.translator.translate('filter_reset', 'Сбросить фильтры'),
                action_callback=self.reset_filters,
            )
            self.content_stack.setCurrentWidget(self.empty_container)
        else:
            self.content_stack.setCurrentWidget(self.history_list)

    def reset_filters(self):
        """Clear status, platform, and text filters."""
        self.current_status_filter = 'all'
        self.btn_filter_all.setChecked(True)
        self.platform_combo.blockSignals(True)
        if self.platform_combo.count() > 0:
            self.platform_combo.setCurrentIndex(0)
        self.platform_combo.blockSignals(False)
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self._apply_filters()

    def _attach_card_widget(self, item: QListWidgetItem, entry: dict, exists_cache: dict | None = None):
        card = HistoryItemWidget(entry, self.translator, parent=self.history_list, exists_cache=exists_cache)
        card.redownload_requested.connect(self.redownload)
        card.open_file_requested.connect(self.open_file)
        card.copy_link_requested.connect(self.copy_link)
        card.remove_requested.connect(self.remove_entry)
        self.history_list.setItemWidget(item, card)
        return card

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.history_list.count() > _INITIAL_MATERIALIZE:
            QTimer.singleShot(0, self._on_history_scroll)

    def showEvent(self, event):
        super().showEvent(event)
        if self.history_list.count() > _INITIAL_MATERIALIZE:
            QTimer.singleShot(0, self._on_history_scroll)

    def _on_history_scroll(self, _value: int = 0):
        count = self.history_list.count()
        if count == 0:
            return
        top_idx = self.history_list.indexAt(QPoint(4, 4)).row()
        if top_idx < 0:
            top_idx = max(0, min(count - 1, self.history_list.verticalScrollBar().value()))
        vp_h = self.history_list.viewport().height()
        vis_count = max(_INITIAL_MATERIALIZE, (vp_h // 82) + 6)
        start = max(0, top_idx - 3)
        end = min(count, top_idx + vis_count)

        exists_cache: dict[str, bool] = {}
        self.history_list.setUpdatesEnabled(False)
        try:
            for idx in range(start, end):
                item = self.history_list.item(idx)
                if item is not None and self.history_list.itemWidget(item) is None:
                    entry = item.data(Qt.ItemDataRole.UserRole)
                    if isinstance(entry, dict):
                        self._attach_card_widget(item, entry, exists_cache=exists_cache)
        finally:
            self.history_list.setUpdatesEnabled(True)

    def _populate_list(self, entries: list[dict], force_rebind: bool = False):
        needed = len(entries)
        existing = self.history_list.count()
        exists_cache: dict[str, bool] = {}

        self.history_list.setUpdatesEnabled(False)
        self.history_list.blockSignals(True)
        try:
            while existing > needed:
                existing -= 1
                item = self.history_list.item(existing)
                widget = self.history_list.itemWidget(item)
                if widget in self._selected_widgets:
                    self._selected_widgets.discard(widget)
                self.history_list.takeItem(existing)
                if widget is not None:
                    widget.deleteLater()

            overlap = min(existing, needed)
            for idx in range(overlap):
                entry = entries[idx]
                item = self.history_list.item(idx)
                old_entry = item.data(Qt.ItemDataRole.UserRole)
                item.setSelected(False)
                card = self.history_list.itemWidget(item)
                if isinstance(card, HistoryItemWidget):
                    card.set_selected(False)
                    if force_rebind or old_entry is not entry:
                        item.setData(Qt.ItemDataRole.UserRole, entry)
                        card.set_entry(entry, exists_cache=exists_cache, refresh_tooltips=force_rebind)
                else:
                    if force_rebind or old_entry is not entry:
                        item.setData(Qt.ItemDataRole.UserRole, entry)
                    if idx < _INITIAL_MATERIALIZE:
                        self._attach_card_widget(item, entry, exists_cache=exists_cache)

            for idx in range(overlap, needed):
                entry = entries[idx]
                item = QListWidgetItem(self.history_list)
                item.setData(Qt.ItemDataRole.UserRole, entry)
                item.setSizeHint(_HISTORY_CARD_SIZE)
                self.history_list.addItem(item)
                if idx < _INITIAL_MATERIALIZE:
                    self._attach_card_widget(item, entry, exists_cache=exists_cache)

            self._selected_widgets.clear()
        finally:
            self.history_list.blockSignals(False)
            self.history_list.setUpdatesEnabled(True)

    def update_theme_icons(self, is_dark: bool):
        for i in range(self.history_list.count()):
            item = self.history_list.item(i)
            widget = self.history_list.itemWidget(item)
            if isinstance(widget, HistoryItemWidget):
                widget.update_theme_icons(is_dark)

    def _sync_selection_states(self):
        new_selected: set[HistoryItemWidget] = set()
        for item in self.history_list.selectedItems():
            widget = self.history_list.itemWidget(item)
            if widget is None:
                entry = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(entry, dict):
                    widget = self._attach_card_widget(item, entry)
            if isinstance(widget, HistoryItemWidget):
                new_selected.add(widget)
                widget.set_selected(True)
        for old_widget in self._selected_widgets - new_selected:
            old_widget.set_selected(False)
        self._selected_widgets = new_selected

    def _update_stats(self, entries):
        """Update statistics badge."""
        total = len(entries)
        completed = len([e for e in entries if e.get('status') == 'completed'])
        errors = len([e for e in entries if e.get('status') == 'error'])

        template = self.translator.translate(
            'history_stats',
            'Total: {total} | Completed: {completed} | Errors: {errors}',
        )
        if '{total}' in template:
            text = template.format(total=total, completed=completed, errors=errors)
        else:
            text = f'Total: {total} | Completed: {completed} | Errors: {errors}'
        self.stats_label.setText(text)

    def on_search(self, text):
        """Handle search input."""
        if self.search_input.text() != text:
            self.search_input.blockSignals(True)
            self.search_input.setText(text)
            self.search_input.blockSignals(False)
        self._apply_filters()

    def show_context_menu(self, position):
        """Show context menu for selected history card."""
        item = self.history_list.itemAt(position)
        if item is None:
            return

        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, dict):
            return

        menu = QMenu(self)

        redownload_action = QAction(self.translator.translate('redownload', 'Re-download'), self)
        redownload_action.triggered.connect(lambda: self.redownload(entry))
        menu.addAction(redownload_action)

        redownload_tr_action = QAction(self.translator.translate('redownload_timerange', 'Скачать отрезок...'), self)
        redownload_tr_action.triggered.connect(lambda: self.redownload_timerange(entry))
        menu.addAction(redownload_tr_action)

        copy_action = QAction(self.translator.translate('copy_link', 'Copy link'), self)
        copy_action.triggered.connect(lambda: self.copy_link(entry))
        menu.addAction(copy_action)

        if entry.get('file_path') and os.path.exists(entry.get('file_path', '')):
            open_action = QAction(self.translator.translate('open_file', 'Open file'), self)
            open_action.triggered.connect(lambda: self.open_file(entry))
            menu.addAction(open_action)

        menu.addSeparator()

        remove_action = QAction(self.translator.translate('remove_from_history', 'Remove from history'), self)
        remove_action.triggered.connect(lambda: self.remove_entry(entry))
        menu.addAction(remove_action)

        menu.exec(self.history_list.viewport().mapToGlobal(position))

    def redownload(self, entry):
        """Re-download the entry."""
        url = entry.get('url')
        if url:
            self.redownload_requested.emit(url)

    def redownload_timerange(self, entry):
        """Re-download specific time range of the entry."""
        url = entry.get('url')
        if url:
            self.redownload_timerange_requested.emit(url)

    def copy_link(self, entry):
        """Copy link to clipboard."""
        url = entry.get('url', '')
        QApplication.clipboard().setText(url)

    def open_file(self, entry):
        """Open the downloaded file."""
        file_path = entry.get('file_path', '')
        if file_path and os.path.exists(file_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(file_path))

    def remove_entry(self, entry):
        """Remove entry from history."""
        entry_id = entry.get('id')
        if entry_id:
            self.history_manager.remove_entry(entry_id)
            self.load_history()

    def clear_history(self):
        """Clear all history."""
        reply = QMessageBox.question(
            self,
            self.translator.translate('confirm', 'Confirm'),
            self.translator.translate('clear_history_confirm', 'Are you sure you want to clear all history?'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.history_manager.clear()
            self.load_history()

    def add_to_history(self, url, title, platform, status, file_path=None):
        """Add new entry to history (called from download manager)."""
        self.history_manager.add_entry(url, title, platform, status, file_path)
        self.load_history()

    def update_translations(self):
        """Update UI translations."""
        self.header_label.setText(self.translator.translate('history_title', 'Download History'))
        self.search_input.setPlaceholderText(
            self.translator.translate('search_history', 'Search by title or URL...')
        )
        self.btn_refresh.setText(self.translator.translate('refresh', 'Refresh'))
        self.btn_clear_all.setText(self.translator.translate('clear_all_history', 'Clear All'))
        self.btn_filter_all.setText(self.translator.translate('filter_all', 'Все'))
        self.btn_filter_completed.setText(self.translator.translate('filter_completed', 'Завершенные'))
        self.btn_filter_errors.setText(self.translator.translate('filter_errors', 'Ошибки'))
        self.btn_filter_stopped.setText(self.translator.translate('filter_stopped', 'Остановленные'))

        self.load_history()
