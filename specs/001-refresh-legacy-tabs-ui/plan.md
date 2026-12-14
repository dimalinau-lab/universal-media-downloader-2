# Implementation Plan: Обновление дизайна вкладок «Загрузки», «История» и «Настройки»

**Branch**: `001-refresh-legacy-tabs-ui` | **Date**: 2026-11-27 | **Spec**: [spec.md](file:///d:/pton/PythonProject9/specs/001-refresh-legacy-tabs-ui/spec.md)

**Input**: Feature specification from `specs/001-refresh-legacy-tabs-ui/spec.md`

## Summary

Унифицировать визуальный язык, структуру шапок, карточки и пустые состояния ровно на трёх целевых вкладках («Загрузки», «История», «Настройки») на базе дизайн-системы `DESIGN.md` и QSS-токенов `app/theme_manager.py`. В «Настройках» все 7 разделов переводятся из статических `QGroupBox#SettingsGroup` в компактные сворачиваемые карточки-аккордеоны (`AccordionSectionCard`) с сохранением состояния открытости и всех введённых значений (`FR-005`). «История» переводится с таблицы `QTableWidget` на унифицированный с «Загрузками» карточный список (`HistoryItemWidget`), верхнюю панель фильтров (статус, платформа, поиск) и общий паттерн `EmptyStateCard` (для пустых данных и нулевой выдачи поиска).

## Technical Context

**Language/Version**: Python 3.12 (`3.11+` compatible)

**Primary Dependencies**: `PyQt6`, `PyQt6-Fluent-Widgets` (`PushButton`, `ComboBox`, `SearchLineEdit`, `SingleDirectionScrollArea`, `TransparentToolButton`, `FluentIcon`, `BodyLabel`, `SubtitleLabel`, `CaptionLabel`), existing `FlowLayout`, `Translator`, `ThemeManager`

**Storage**: `QSettings` (состояние аккордеонов `settings_accordion/*` и текущие настройки без изменения существующих ключей); `data/history.json` через существующий `HistoryManager` без изменения схемы

**Testing**: `.\.venv\Scripts\python.exe -m pytest -v` (headless Qt через `QT_QPA_PLATFORM=offscreen` + unit-тесты паритета локализации `assets/{ru,en,uk}.json`)

**Target Platform**: Windows 10 (1809+) / Windows 11, High-DPI 100%–200%, Dark и Light темы

**Project Type**: Desktop GUI application (Windows PyQt6 client)

**Performance Goals**: Переключение вкладок, фильтрация списков и переключение аккордеонов с откликом `< 250 ms` без визуального мерцания (`SC-002`, `SC-003`)

**Constraints**: Не блокировать главный GUI-поток Qt; сохранять обратную совместимость всех публичных сигналов и методов (`HistoryTab`, `SettingsTab`, `MainWindow`); 100% перевод всех новых строк в `ru.json`, `en.json`, `uk.json`; 0 изменений во вкладках «Файлы», «Telegram-бот», «О программе» (`FR-001`)

**Scale/Scope**: 3 целевые вкладки (`app/main_window.py`, `app/history_tab.py`, `app/settings_tab.py`), общие UI-компоненты и тема (`app/ui_components.py` или `app/theme_manager.py`), 3 словаря локализации (`assets/{ru,en,uk}.json`), UI/локализация-тесты (`tests/`)

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Non-Blocking Desktop UI (PyQt6 Architecture):** PASS — редизайн затрагивает только визуальный слой, фильтрацию в памяти (`<= 500` записей истории) и скрытие/показ контента аккордеонов без синхронного сетевого или дискового I/O в UI-потоке; существующие `QThread`-проверки (`CookieTestThread`, `PingTestThread`, `DownloadManager`) не меняются.
- **II. Multi-Engine Media Extraction & Resilience:** PASS — ядро загрузки, сниффер и экстракторы не затрагиваются; диагностика окружения в «Настройках» остаётся доступной и наглядной даже при свёрнутых карточках за счёт статус-сводки в заголовке секции.
- **III. Multilingual Localization (RU / EN / UK):** PASS — все новые заголовки, подсказки, фильтры и пустые состояния проходят через `Translator` и добавляются синхронно в `assets/ru.json`, `assets/en.json`, `assets/uk.json`.
- **IV. Automated Testing Before Commits & Releases:** PASS — план включает расширение `tests/` проверками аккордеонов, фильтров/пустых состояний и 100% паритета переводов перед завершением задачи.
- **V. Windows Packaging & Frozen Path Safety:** PASS — все ресурсы/иконки и файлы переводов продолжают загружаться через существующие хелперы путей (`app/path_manager.py`, `FluentIcon`) без жёстких относительных путей, ломающих PyInstaller-сборку.

*Post-Design Re-Check:* Нарушений конституции после проработки `research.md`, `data-model.md` и `contracts/ui-tabs-contract.md` нет.

## Project Structure

### Documentation (this feature)

```text
specs/001-refresh-legacy-tabs-ui/
├── plan.md                         # This file (/speckit-plan output)
├── research.md                     # Phase 0 design decisions & rationale
├── data-model.md                   # UI state & presentation entities
├── quickstart.md                   # End-to-end validation guide
├── contracts/
│   └── ui-tabs-contract.md         # Component, QSS, signal & i18n contracts
└── tasks.md                        # Phase 2 output (/speckit-tasks)
```

### Source Code (repository root)

```text
app/
├── ui_components.py                # Shared EmptyStateCard & AccordionSectionCard components (new)
├── theme_manager.py                # Unified Dark/Light QSS tokens for cards, accordions, badges
├── main_window.py                  # Downloads tab filter polish, no-results EmptyStateCard, FlowLayout wrap
├── history_tab.py                  # Unified filter bar, HistoryItemWidget cards, EmptyStateCard
└── settings_tab.py                 # 7 AccordionSectionCard blocks + Collapse/Expand All bar + QSettings state

assets/
├── ru.json                         # Russian localization keys for unified UI & accordions
├── en.json                         # English localization keys
└── uk.json                         # Ukrainian localization keys

tests/
└── test_ui_refresh_tabs.py         # Offscreen PyQt6 tests (accordions, history cards, empty states, i18n parity)
```

**Structure Decision**: Выбран вариант единого десктопного проекта (`app/`, `assets/`, `tests/`) с вынесением общих UI-компонентов (`AccordionSectionCard`, `EmptyStateCard`) в небольшой переиспользуемый модуль `app/ui_components.py`, чтобы избежать дублирования кода между `main_window.py`, `history_tab.py` и `settings_tab.py`.

## Complexity Tracking

Отклонений от конституции и усложнений сверх архитектуры нет.
