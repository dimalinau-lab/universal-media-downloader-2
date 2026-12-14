# Data Model: Обновление дизайна вкладок «Загрузки», «История» и «Настройки»

**Feature Branch**: `001-refresh-legacy-tabs-ui`\
**Date**: 2026-11-27

## 1. AccordionSectionConfig & AccordionSectionState (`SettingsTab`)
Описывает сворачиваемую карточку-секцию настроек в вертикальной ленте.

| Field | Type | Validation / Rules | Persistence |
| --- | --- | --- | --- |
| `section_key` | `str` | Непустой уникальный идентификатор (`download_storage`, `formats_codecs`, `quality`, `sniffer`, `cookies`, `diagnostics`, `app_system`) | `QSettings`: `settings_accordion/<section_key>` |
| `title_key` | `str` | Ключ перевода в `assets/{ru,en,uk}.json` | Динамически переводится через `Translator` |
| `summary_text` | `str` | Краткий статус или подсказка при свёрнутой карточке (например, активный путь/статус утилит) | Вычисляется из состояния вкладки |
| `expanded` | `bool` | По умолчанию `True` для основных разделов (`download_storage`, `formats_codecs`), сохраняется при клике | `QSettings` (bool) |

**State Transitions:**
- `collapsed -> expanded`: показывает `body_widget`, обновляет иконку шеврона, сохраняет `True` в `QSettings`, НЕ изменяет значения вложенных полей (`FR-005`).
- `expanded -> collapsed`: скрывает `body_widget`, сохраняет `False` в `QSettings`, сохраняет все привязанные значения и сигналы активными.

## 2. HistoryFilterState (`HistoryTab`) & QueueFilterState (`MainWindow`)
Унифицированное состояние фильтрации для списочных вкладок «Загрузки» и «История».

| Field | Type | Validation / Rules |
| --- | --- | --- |
| `status_filter` | `str` | `HistoryTab`: `'all' \| 'completed' \| 'error' \| 'stopped'`; `Downloads`: `'all' \| 'downloading' \| 'completed' \| 'error'` |
| `platform_filter` | `str` | `'all'` или нормализованное имя платформы из доступных записей |
| `search_query` | `str` | Поиск без учёта регистра по `title` и `url` |

**Derived Display State (View Mode):**
- `has_items == False` → показать `EmptyStateCard` (режим `empty`: нет записей, кнопка быстрого действия — вставить/перейти к загрузкам или обновить).
- `has_items == True` и `filtered_items == []` → показать `EmptyStateCard` (режим `no_results`: «Ничего не найдено», кнопка «Сбросить фильтры»).
- `filtered_items != []` → показать список карточек элементов.

## 3. HistoryCardEntry (`HistoryTab` -> `HistoryManager` mapping)
Проекция существующей записи `history.json` (формат хранения в `HistoryManager` не меняется!).

| Field | Type | Source / Rules |
| --- | --- | --- |
| `id` | `int` | Идентификатор из `history.json` |
| `url` | `str` | Ссылка источника (tooltip + действие «Копировать» / «Повторить») |
| `title` | `str` | Название с безопасным усечением и tooltip полного текста |
| `platform` | `str` | Метка платформы для бейджа и фильтрации |
| `status` | `str` | `'completed' \| 'error' \| 'stopped' \| ...`, маппится на семантический стиль бейджа |
| `file_path` | `str \| None` | Локальный путь; кнопка «Открыть файл» активна только если файл существует |
| `date` | `str` (ISO) | Форматируется в читаемое локальное время `YYYY-MM-DD HH:MM` |

## 4. EmptyStateSpec (Shared Presentation Model)
Единый контракт для карточек пустых состояний в «Загрузках» и «Истории».

| Field | Type | Description |
| --- | --- | --- |
| `icon` | `FluentIcon` | Иконка контекста (`DOWNLOAD`, `HISTORY`, `SEARCH`) |
| `title_key` | `str` | Локализованный заголовок |
| `subtitle_key` | `str` | Краткое пояснение или подсказка |
| `primary_action` | `(label_key, callback) \| None` | Опциональная кнопка действия (например, «Сбросить фильтры» или «Вставить ссылку») |
