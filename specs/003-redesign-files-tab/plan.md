# Implementation Plan: Редизайн вкладки «Файлы» — «Fluent Студия + Инспектор»

**Branch**: `003-redesign-files-tab` | **Date**: 2026-12-15 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/003-redesign-files-tab/spec.md` и дизайн-исследование `specs/003-redesign-files-tab/research.md` (выбран Концепт 3 «Fluent Студия + Инспектор» Master-Detail).

## Summary

Переработать вкладку «Файлы» (`app/files_tab.py`) по архитектуре **Master-Detail («Fluent Студия + Инспектор»)**, полностью унифицировав её с обновлёнными вкладками «Загрузки» и «История» (`DESIGN.md`, `app/theme_manager.py`, `EmptyStateCard`):
- Унифицированная шапка (`#PageTitle` + `#StatsPill` с количеством и суммарным объёмом + кнопки `Выделить`, `Обновить`, `Открыть папку`).
- Единый `#FilterBarCard` (сегментированные фильтры `Все / Видео / Аудио` со счётчиками, сортировка, поиск и переключатель вида `Список | Плитка`).
- Облегчённая левая Master-область (`FileMasterRowWidget` в режиме «Список» и `FileGridCardWidget` в режиме «Плитка») без сетки 4×2 из 7 кнопок.
- Закреплённая правая панель `FileInspectorPanel` с крупным 16:9 превью из общего кэша миниатюр, 2×2 сеткой характеристик и доступом в 1 клик ко всем 7+ действиям (`Воспроизвести`, `Нарезать`, `Сжать`, `Аудио`, `FFprobe`, `Папка`, `Имя`, `Удалить`).
- Контекстная панель массового выделения (`FilesBatchBar`) с массовым удалением через единое подтверждение и `EmptyStateCard` для пустой папки / нулевой выдачи фильтров.
- Встроенные диалоги (`VideoPreviewDialog`, `VideoCompressDialog`, `VideoCutterDialog`, `MediaInfoDialog`, `AudioConvertDialog`) не переписываются.

## Technical Context

**Language/Version**: Python 3.12 (`3.11+` compatible)

**Primary Dependencies**: `PyQt6`, `PyQt6-Fluent-Widgets` (`SubtitleLabel`, `PushButton`, `PrimaryPushButton`, `ComboBox`, `SearchLineEdit`, `TransparentToolButton`, `CheckBox`, `FluentIcon`, `Theme`, `isDarkTheme`), `EmptyStateCard` (`app/ui_components.py`), `ThemeManager`, `Translator`

**Storage**: `QSettings` (`files_tab/view_mode`, `files_tab/sort_mode`), in-memory кэши миниатюр и метаданных (`_thumb_cache`, `_meta_cache`), плоское асинхронное сканирование папки загрузок (`FileScanWorker`)

**Testing**: `.\.venv\Scripts\python.exe -m pytest -q` (headless Qt через `QT_QPA_PLATFORM=offscreen` + unit-тесты чистых хелперов, `FilesTab` UI-контрактов и 100% паритета переводов в `assets/{ru,en,uk}.json`)

**Target Platform**: Windows 10 (1809+) / Windows 11, High-DPI 100%–200%, Dark и Light темы

**Project Type**: Desktop GUI application (Windows PyQt6 client)

**Performance Goals**: Переключение «Список ↔ Плитка», фильтрация и выбор элемента для Инспектора `< 200 ms`; плавный рендеринг 200+ файлов за счёт пакетной подгрузки (`_batch_timer`) и переиспользования `_thumb_cache` без повторных запусков FFmpeg

**Constraints**: Нулевые блокировки главного UI-потока Qt; сохранение публичных контрактов диалогов при исправлениях обработки; сохранение публичного API `FilesTab` и функции `filter_and_sort_file_entries`; 100% локализация RU/EN/UK; строгое следование `DESIGN.md` (без размытых теней, 1px микро-бордеры, радиусы `8px`/`6px`)

**Scale/Scope**: `app/files_tab.py`, `app/theme_manager.py`, минимальное подключение сигнала `go_downloads_requested` в `app/main_window.py`, 3 словаря `assets/{ru,en,uk}.json`, новый тест-файл `tests/test_files_tab_redesign.py`

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Non-Blocking Desktop UI (PyQt6 Architecture):** PASS — сканирование каталога (`FileScanWorker`) и генерация миниатюр (`LocalThumbWorker`) остаются полностью в `QThreadPool`; кэш `_thumb_cache` исключает повторные фоновые запуски FFmpeg при смене вида или выборе в Инспекторе.
- **II. Multi-Engine Media Extraction & Resilience:** PASS — ядро загрузки, экстракторы и сниффер не затрагиваются.
- **III. Multilingual Localization (RU / EN / UK):** PASS — все новые ~30 ключей из `contracts/files-tab-ui-contract.md` добавляются синхронно в `assets/ru.json`, `assets/en.json`, `assets/uk.json` и проверяются автотестом паритета.
- **IV. Automated Testing Before Commits & Releases:** PASS — добавляется `tests/test_files_tab_redesign.py` и выполняется полный прогон `.\.venv\Scripts\python.exe -m pytest -q`.
- **V. Windows Packaging & Frozen Path Safety:** PASS — все пути загрузок, FFmpeg и переводов разрешаются через `app/path_manager.py` и `FluentIcon` без хардкода относительных путей.

*Post-Design Re-Check:* После детализации `research.md`, `data-model.md` и `contracts/files-tab-ui-contract.md` нарушений конституции нет.

## Project Structure

### Documentation (this feature)

```text
specs/003-redesign-files-tab/
├── spec.md                              # Функциональная спецификация (US1-US4, FR-001..FR-013)
├── research.md                          # Исследование 3 концептов и технические решения PyQt6
├── data-model.md                        # Модели FileEntry/FilesSummary/BatchSelectionState и хелперы
├── plan.md                              # Этот документ
├── quickstart.md                        # Команды pytest и ручной чек-лист QA
├── tasks.md                             # Пофазный план задач для /speckit-implement
├── checklists/
│   └── requirements.md                  # Чек-лист готовности спецификации
├── contracts/
│   └── files-tab-ui-contract.md         # Контракты виджетов, QSS-токенов и ключей RU/EN/UK
└── mockups/
    ├── concept_1_media_grid.png         # Архивный рендер Концепта 1
    ├── concept_2_precision_list.png     # Архивный рендер Концепта 2
    └── concept_3_studio_inspector.png   # Целевой рендер Концепта 3 (Master-Detail)
```

### Source Code (repository root)

```text
app/
├── files_tab.py         # Рефакторинг FilesTab + FileMasterRowWidget, FileGridCardWidget, FileInspectorPanel, FilesBatchBar
├── theme_manager.py     # Новые Dark/Light QSS-токены (#FileMasterRow, #FileGridCard, #FileInspectorCard, #FileSpecsGrid, #FileBatchBar, #InspectorDangerBtn, #BadgeAudio, #BadgeExt)
├── main_window.py       # Подключение FilesTab.go_downloads_requested к переключению на вкладку «Загрузки»
└── ui_components.py     # Переиспользование EmptyStateCard (без ломающих правок)

assets/
├── ru.json              # Новые ключи вкладки «Файлы» (RU)
├── en.json              # Новые ключи вкладки «Файлы» (EN)
└── uk.json              # Новые ключи вкладки «Файлы» (UK)

tests/
└── test_files_tab_redesign.py  # Unit + headless Qt тесты хелперов, Master-Detail, Grid, Batch, EmptyState, i18n
```

## Architecture & Component Breakdown

1. **Pure Helpers & State (`app/files_tab.py`):** `FileEntry`, `FilesSummary`, `BatchSelectionState`, `compute_files_summary`, `compute_selection_size`, `format_file_size`, `format_file_date`, `is_video_file`, `is_audio_file` (плюс сохранение `filter_and_sort_file_entries`).
2. **Header & Filter Chrome (`FilesTab`):**
   - Верхняя строка: `SubtitleLabel#PageTitle`, `QLabel#StatsPill`, `PushButton` (`Выделить`, `Обновить`, `Открыть папку`).
   - `#FilterBarCard`: 3 кнопки `QPushButton` с единым состоянием выбора (`Все`, `Видео`, `Аудио` со счётчиками), `ComboBox` сортировки, `SearchLineEdit`, сегментированный переключатель вида (`Список` / `Плитка`).
   - Контекстная `FilesBatchBar` под `#FilterBarCard` (показывается только при `selection_mode=True`).
3. **Content Stack (`QStackedWidget`):**
   - Страница 0: `QSplitter(Horizontal)` → слева `QListWidget#DownloadsList` (переключаемый между `ListMode` с `FileMasterRowWidget` и `IconMode` с `FileGridCardWidget`), справа `FileInspectorPanel#FileInspectorCard` в `QScrollArea`.
   - Страница 1: центрированный `EmptyStateCard` (динамически переключает тексты и кнопку действия между «папка пуста» и «ничего не найдено»).
4. **Thumbnail & Metadata Hub (`FilesTab`):**
   - `_thumb_cache: dict[str, QPixmap]` и `_meta_cache: dict[str, FileEntry]` заполняются один раз для неизменённого файла (видео — `LocalThumbWorker`, аудио — `MediaProbeWorker` с FFprobe) и синхронно обновляют текущий виджет списка/плитки + `FileInspectorPanel`.
   - При переименовании файла ключи в `_thumb_cache`, `_meta_cache`, `_all_files`, `batch.selected_paths` и `_active_filepath` обновляются атомарно без мерцающего рескана.

## Risks & Mitigations

| Риск | Митигация |
| :--- | :--- |
| Просадка FPS при переключении List ↔ Grid на 200+ файлах | Переиспользовать `self._filtered_entries`, `_thumb_cache` и пакетную вставку `_batch_timer` (до 40 карточек в видимой области и соседних рядах); `setUniformItemSizes(True)` |
| Регрессии в существующих тестах или импортах `LocalFileItemWidget` | Сохранить обратную совместимость `filter_and_sort_file_entries` и `LocalFileItemWidget` (или проверить все ссылки в `app/` и `tests/` до рефакторинга) |
| Утечка незакрытых воркеров при быстром переключении фильтров/вида | Поколенческая защита (`_scan_generation` для скана и идентичность объекта `FileEntry` для воркеров) и игнор устаревших сигналов миниатюр |
| Разъезжание QSS между Dark и Light темами | Обновлять `get_dark_theme()` и `get_light_theme()` синхронно + реализовать `update_theme_icons(is_dark)` во всех дочерних виджетах |

## Дополнительная проверка обработки (15.12.2026)

- В диалогах включена публикация без замены занятой цели через `MediaWorker(keep_existing=True)`. У загрузчика сохранён прежний режим замены.
- `app/audio_convert_dialog.py` задаёт 48 кГц после loudnorm и для Vorbis. Для Vorbis и Opus 320 кбит/с используется стереовыход. `app/media_info_dialog.py` локализует отчёт и исключает обложки.
- `tests/test_files_real_media.py` создаёт короткий локальный клип, запускает диалоги с настоящими FFmpeg и FFprobe, проверяет потоки и длительность без сети.
