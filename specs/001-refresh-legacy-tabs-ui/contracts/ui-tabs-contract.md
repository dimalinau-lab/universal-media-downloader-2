# UI & Component Contracts: «Загрузки», «История», «Настройки»

**Feature Branch**: `001-refresh-legacy-tabs-ui`\
**Date**: 2026-11-27

## 1. Backward-Compatibility Contract (`MainWindow` & Tests)
Все публичные сигналы, атрибуты и методы существующих модулей, на которые опираются `app/main_window.py`, `app/telegram_bot.py` и `tests/`, сохраняются без ломающих изменений:

- **`HistoryTab`**:
  - Signals: `redownload_requested(str)`, `redownload_timerange_requested(str)`
  - Attribute: `history_manager` (`HistoryManager`)
  - Methods: `load_history()`, `add_to_history(url, title, platform, status, file_path=None)`, `on_search(text)`, `update_translations()`
- **`SettingsTab`**:
  - Methods: `load_settings()`, `save_settings()` (при наличии), `update_translations()`, `update_theme_icons()`, `update_status_indicators()`
  - Preserved widget bindings & `QSettings` keys: все существующие ключи конфигурации (`theme`, `language`, `save_path`, `sniffer_*`, `cookies_*`, и т.д.) читаются и записываются в том же формате.
- **`MainWindow` (вкладка «Загрузки»)**:
  - Сохраняются все существующие контролы и сигналы очереди, фильтра статуса, фильтра платформ, пакетного выбора качества (`btn_batch_quality`) и поиска (`search_downloads_input`).

## 2. New / Unified UI Component Contracts

### `AccordionSectionCard` (в `app/settings_tab.py` или общем UI-модуле)
- **Role:** Заменяет `QGroupBox#SettingsGroup` в `SettingsTab`.
- **Object Names for QSS:** `#AccordionCard`, `#AccordionHeader`, `#AccordionTitle`, `#AccordionSummary`, `#AccordionBody`.
- **Behavior:**
  - Клик по заголовку или нажатие `Space`/`Enter` в фокусе переключает `set_expanded(bool)` (< 200 мс).
  - Поддерживает `set_title(text)`, `set_summary(text)`, `set_status_badge(text, level)` (опционально) и `content_layout()` для добавления строк параметров.
  - Вызов `set_expanded(False)` скрывает контент визуально, не удаляя виджеты и не очищая значения (`FR-005`).

### `HistoryItemWidget` & Unified Filter Bar (`app/history_tab.py`)
- **Object Names for QSS:** `#HistoryItem` (или общий стиль с `#DownloadItem`), `#BadgeQuality`, `#StatusBadgeSuccess` / `#StatusBadgeWarning` / `#StatusBadgeDanger`, `#EmptyCard`.
- **Filter Controls:**
  - Чипы статуса: `Все`, `Завершённые`, `Ошибки`, `Остановленные`.
  - Селектор платформы (`ComboBox`) + строка поиска (`SearchLineEdit`).
  - Быстрые кнопки на карточке: Повторная загрузка, Открыть файл (если существует на диске), Копировать ссылку, Удалить из истории; контекстное меню по правому клику сохраняется.

### Shared `EmptyStateCard` (`app/main_window.py`, `app/history_tab.py`)
- **Object Name:** `#EmptyCard`.
- **Modes:**
  - `empty`: при 0 записях в очереди/истории.
  - `no_results`: при непустой коллекции и 0 совпадений после фильтрации/поиска, с кнопкой сброса фильтров.

## 3. Theme & Localization Parity Contract
- **`ThemeManager` (`app/theme_manager.py`):** Определяет стили для `#AccordionCard`, `#AccordionHeader`, `#HistoryItem`, `#EmptyCard`, `#StatusBadge*`, `#HintLabel` и скроллбаров симметрично в `get_dark_theme()` и `get_light_theme()`. Инлайн-цвета в целевых вкладках не допускаются.
- **`assets/{ru,en,uk}.json`:** Каждый новый ключ перевода обязан присутствовать во всех трёх файлах с корректными плейсхолдерами форматирования.
