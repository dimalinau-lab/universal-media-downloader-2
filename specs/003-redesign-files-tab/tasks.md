---
description: "Task list for Feature 003: Redesign Files Tab — Fluent Studio + Inspector (Master-Detail)"
---

# Tasks: Редизайн вкладки «Файлы» — «Fluent Студия + Инспектор»

**Input**: Design documents from `specs/003-redesign-files-tab/`
**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/files-tab-ui-contract.md`

**Organization**: Задачи сгруппированы по фазам и пользовательским историям (`US1`–`US4`) для инкрементальной реализации и независимого тестирования.

---

## Phase 1: Setup & Design Tokens (Shared Infrastructure)

**Purpose**: Подготовить Dark/Light QSS-токены в `ThemeManager` и полный комплект ключей локализации RU/EN/UK.

- [x] T001 Добавить Dark- и Light-стили для `#FileMasterRow`, `#FileGridCard`, `#FileInspectorCard`, `#FileSpecsGrid`, `#FileBatchBar`, `#InspectorDangerBtn`, `#BadgeAudio`, `#BadgeExt` и динамических свойств `[active="true"]` / `[selected="true"]` в `app/theme_manager.py` (строго по `DESIGN.md` и `contracts/files-tab-ui-contract.md`, без `box-shadow`).
- [x] T002 [P] Добавить все новые ключи локализации вкладки «Файлы» (`files_stats_summary`, `files_select_mode`, `files_batch_*`, `files_inspector_*`, `files_empty_*`, `files_no_results_*`, `files_date_*`) в `assets/ru.json`.
- [x] T003 [P] Синхронно добавить соответствующие английские ключи локализации в `assets/en.json`.
- [x] T004 [P] Синхронно добавить соответствующие украинские ключи локализации в `assets/uk.json`.

---

## Phase 2: Foundational Data Models, Pure Helpers & Thumbnail Cache

**Purpose**: Создать тестируемый фундамент состояния, агрегации статистики и кэширования миниатюр в `app/files_tab.py` до перестройки UI.

**⚠️ CRITICAL**: Базовые хелперы и кэш должны быть готовы до реализации US1–US4.

- [x] T005 Добавить датаклассы `FileEntry`, `FilesSummary`, `BatchSelectionState` и чистые функции `is_video_file`, `is_audio_file`, `format_file_size`, `format_file_date`, `compute_files_summary`, `compute_selection_size` в `app/files_tab.py` (сохранив без изменений `filter_and_sort_file_entries`).
- [x] T006 Вынести кэш миниатюр и метаданных (`_thumb_cache`, `_meta_cache`) на уровень `FilesTab` в `app/files_tab.py`, чтобы `LocalThumbWorker` запускался не более одного раза на файл и рассылал обновления в активный виджет и Инспектор.
- [x] T007 Расширить `_get_files_icons(is_dark)` в `app/files_tab.py` иконками для переключателя вида (`list`/`grid`), выделения (`checkbox`), обновления (`sync`), переименования (`edit`) и сброса фильтров.

**Checkpoint**: Фундамент данных, i18n и QSS готов — можно переходить к реализации MVP (US1).

---

## Phase 3: User Story 1 — Единая шапка, Master-список и Инспектор в 1 клик (Priority: P1) 🎯 MVP

**Goal**: Заменить устаревшую шапку и карточки с сеткой 4×2 на унифицированный Fluent-интерфейс Master-Detail с закреплённой правой панелью Инспектора.

**Independent Test**: Открыть папку с видео- и аудиофайлами, отфильтровать по типу/поиску, выбрать файл в списке и проверить обновление Инспектора и запуск всех 7+ действий.

- [x] T008 [US1] Реализовать `FileMasterRowWidget(QFrame)` в `app/files_tab.py`: компактная строка (`68px`), миниатюра `96×54` с длительностью, elided имя, бейджи качества/формата/размера/даты и единственная кнопка быстрого воспроизведения справа (без сетки 4×2).
- [x] T009 [US1] Реализовать `FileInspectorPanel(QFrame)` в `app/files_tab.py`: 16:9 превью с оверлеем Play, полное имя + кликабельный путь, 2×2 `#FileSpecsGrid` (`Формат`, `Качество`, `Размер`, `Добавлен`), `PrimaryPushButton` «Воспроизвести», 2×2 сетку инструментов (`Нарезать`, `Сжать`, `Аудио`, `FFprobe`), нижнюю панель утилит (`Папка`, `Имя`, `Удалить`) и автоматическую блокировку `Сжать`/`Аудио` для аудиофайлов.
- [x] T010 [US1] Обновить `FilesTab.initUI()` в `app/files_tab.py`: перевести шапку на `SubtitleLabel#PageTitle` + `QLabel#StatsPill` + `PushButton` (`Выделить`, `Обновить`, `Открыть папку`), перевести фильтры в `#FilterBarCard` с сегментированными кнопками `Все / Видео / Аудио` со счётчиками, сортировкой и `SearchLineEdit`, и собрать `QSplitter` (слева `QListWidget`, справа `FileInspectorPanel`).
- [x] T011 [US1] Подключить синхронизацию выбора элемента списка с `FileInspectorPanel`, автовыбор первого файла после сканирования/фильтрации, двойной клик для предпросмотра, контекстное меню ПКМ и атомарное обновление кэшей при переименовании/удалении файла в `app/files_tab.py`.
- [x] T012 [P] [US1] Добавить unit- и headless Qt тесты (проверка чистых хелперов, `#StatsPill`, счётчиков фильтров, выбора в `FileInspectorPanel`, блокировки видео-кнопок на аудиофайлах) в `tests/test_files_tab_redesign.py`.

**Checkpoint**: MVP (US1) полностью функционален и протестирован.

---

## Phase 4: User Story 2 — Переключатель вида «Список / Плитка» с сохранением настроек (Priority: P2)

**Goal**: Добавить полноценный режим «Плитка» (Grid) с крупными 16:9 превью в левой области, синхронизацию с Инспектором и персистентность в `QSettings`.

**Independent Test**: Переключиться `Список ↔ Плитка`, выбрать разные карточки, убедиться в обновлении Инспектора без повторной генерации миниатюр и проверить сохранение выбора в `QSettings`.

- [x] T013 [US2] Реализовать `FileGridCardWidget(QFrame)` в `app/files_tab.py`: адаптивная карточка (ориентир `236×198`), 16:9 превью (ориентир `216×122`) с бейджем качества и длительностью, 2-строчный заголовок, строка метаданных (`ext`, дата, размер) и визуальное состояние `[active="true"]`.
- [x] T014 [US2] Добавить сегментированный переключатель `Список | Плитка` в `#FilterBarCard` и переключение `QListWidget` между `ListMode` (`FileMasterRowWidget`) и `IconMode` (`FileGridCardWidget`, `ResizeMode.Adjust`, `setUniformItemSizes(True)`) с переиспользованием `_thumb_cache` в `app/files_tab.py`.
- [x] T015 [US2] Добавить сохранение и восстановление `files_tab/view_mode` и `files_tab/sort_mode` через `QSettings` в `app/files_tab.py`.
- [x] T016 [P] [US2] Дополнить `tests/test_files_tab_redesign.py` тестами переключения `Список ↔ Плитка`, сохранения активного файла в Инспекторе и персистентности `QSettings`.

---

## Phase 5: User Story 3 — Массовое выделение и пустые состояния `EmptyStateCard` (Priority: P3)

**Goal**: Реализовать безопасные батч-операции над файлами и информативные пустые состояния для пустой папки и нулевой выдачи фильтров.

**Independent Test**: Выделить 2 файла, проверить подсчёт суммарного веса и массовое удаление с одним подтверждением; проверить оба сценария `EmptyStateCard` и кнопку «Сбросить фильтры».

- [x] T017 [US3] Реализовать `FilesBatchBar(QFrame)` в `app/files_tab.py` и поддержку чекбоксов выделения в `FileMasterRowWidget` и `FileGridCardWidget` (счётчик `Выбрано: N · X.XX ГБ`, `Выбрать все`, `Показать в папке`, `Удалить выбранные` с единым `QMessageBox` подтверждения, `Снять выделение`).
- [x] T018 [US3] Интегрировать `QStackedWidget` и `EmptyStateCard` (`app/ui_components.py`) в `FilesTab` (`app/files_tab.py`) для двух состояний: «папка загрузок пуста» (действие «Перейти к загрузкам» через сигнал `go_downloads_requested`) и «ничего не найдено» (действие «Сбросить фильтры»).
- [x] T019 [US3] Подключить сигнал `self._files_page.go_downloads_requested` к переключению на вкладку «Загрузки» в `app/main_window.py` (по аналогии с `_history_page.go_downloads_requested`).
- [x] T020 [P] [US3] Дополнить `tests/test_files_tab_redesign.py` тестами массового выделения/удаления и переключения `EmptyStateCard` (пустая папка vs пустой результат поиска + сброс фильтров).

---

## Phase 6: User Story 4 & Polish — Темы, Локализация, Клавиатура и Регрессия (Priority: P4)

**Goal**: Довести до идеала паритет Dark/Light, живое переключение языков RU/EN/UK, работу с клавиатуры, адаптивность и пройти полный прогон `pytest`.

- [x] T021 [US4] Обновить `FilesTab.update_theme_icons(is_dark)` и `FilesTab.update_translations()` в `app/files_tab.py` так, чтобы смена темы и языка мгновенно перерисовывала шапку, фильтры, строки/плитки, батч-панель, `FileInspectorPanel` и `EmptyStateCard`.
- [x] T022 [US4] Добавить клавиатурные шорткаты в `FilesTab` (`↑/↓` выбор, `Enter` предпросмотр, `F2` переименование, `Delete` удаление, `Esc` выход из режима выделения) и проверить адаптивное поведение `QSplitter` при сужении окна.
- [x] T023 [P] [US4] Добавить в `tests/test_files_tab_redesign.py` тест 100% паритета всех ключей `assets/{ru,en,uk}.json` для вкладки «Файлы» и тест переключения `update_theme_icons` / `update_translations` без исключений.
- [x] T024 Запустить полный регрессионный набор `.\.venv\Scripts\python.exe -m pytest -q` (с `QT_QPA_PLATFORM=offscreen`), убедиться в 0 падений и синхронизировать статус в `.memory-bank/activeContext.md` (`speckit-auto-sync`).

---

## Dependencies & Execution Order

- **Phase 1 (T001–T004)** и **Phase 2 (T005–T007)** выполняются первыми (T002/T003/T004 параллельно).
- **Phase 3 (US1, T008–T012)** формирует полностью рабочий MVP вкладки «Файлы» с Инспектором.
- **Phase 4 (US2, T013–T016)** и **Phase 5 (US3, T017–T020)** опираются на Phase 3 и могут выполняться последовательно или независимо по веткам.
- **Phase 6 (US4, T021–T024)** финализирует темы, локализацию, клавиатуру и полный прогон тестов.

## Проверка на реальных медиа

- [x] T025 Проверить воспроизведение и свойства MP3 и MP4, нарезку семи аудиоформатов, видео и GIF, короткий ролик, шесть форматов извлечения аудио и четыре пресета сжатия.
- [x] T026 Проверить сохранность предыдущих файлов, ошибочные интервалы, отсутствие аудио и копирование отчёта на трёх языках.
