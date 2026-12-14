---

description: "Actionable dependency-ordered task list for refreshing Downloads, History, and Settings UI"
---

# Tasks: Обновление дизайна вкладок «Загрузки», «История» и «Настройки»

**Input**: Design documents from `specs/001-refresh-legacy-tabs-ui/`
**Prerequisites**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/ui-tabs-contract.md`, `quickstart.md`

**Organization**: Tasks are grouped by user story (US1 = P1, US2 = P2, US3 = P3) so each increment is independently testable.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies on incomplete tasks)
- **[Story]**: User story mapping (`[US1]`, `[US2]`, `[US3]`); Setup, Foundational, and Polish tasks omit `[Story]`

---

## Phase 1: Setup (Baseline & Test Harness)

**Purpose**: Verify baseline test suite and establish audit baseline for the 3 target tabs and 3 locale files.

- [X] T001 Run baseline test suite (`.\.venv\Scripts\python.exe -m pytest -v`) and verify passing baseline in `tests/`
- [X] T002 [P] Audit inline styles and legacy `QGroupBox`/`QTableWidget` selectors in `app/main_window.py`, `app/history_tab.py`, and `app/settings_tab.py`
- [X] T003 [P] Verify current translation key sets across `assets/ru.json`, `assets/en.json`, and `assets/uk.json`

---

## Phase 2: Foundational (Shared Components & Theme Tokens)

**Purpose**: Shared UI building blocks and symmetric Dark/Light QSS tokens required before tab-specific work.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T004 Create `EmptyStateCard` implementing `EmptyStateSpec.icon`, `EmptyStateSpec.title_key`, `EmptyStateSpec.subtitle_key`, and `EmptyStateSpec.primary_action` from `data-model.md` in `app/ui_components.py`
- [X] T005 Create `AccordionSectionCard` implementing `AccordionSectionConfig.section_key`, `AccordionSectionConfig.title_key`, `AccordionSectionConfig.summary_text`, and `AccordionSectionConfig.expanded` from `data-model.md` (with `set_expanded()` preserving child widget state per `FR-005` and `< 250 ms` transition) in `app/ui_components.py` (depends on T004)
- [X] T006 Update `ThemeManager.get_dark_theme()` and `ThemeManager.get_light_theme()` with unified selectors `#AccordionCard`, `#AccordionHeader`, `#AccordionTitle`, `#AccordionSummary`, `#AccordionBody`, `#HistoryItem`, `#EmptyCard`, `#StatusBadgeSuccess`, `#StatusBadgeWarning`, `#StatusBadgeDanger`, and `#HintLabel` in `app/theme_manager.py`
- [X] T007 Add foundational shared localization keys for accordion controls, filter chips, empty states, and history actions symmetrically across `assets/ru.json`, `assets/en.json`, and `assets/uk.json`

**Checkpoint**: Shared `EmptyStateCard`, `AccordionSectionCard`, QSS theme selectors, and localization keys are ready.

---

## Phase 3: User Story 1 - Единая современная дизайн-система (Priority: P1) 🎯 MVP

**Goal**: Align typography, surface cards, headers, borders, and Dark/Light + RU/EN/UK behavior across «Загрузки», «История», and «Настройки» with zero inline legacy styling.

**Independent Test**: Switch sequentially between «Загрузки», «История», and «Настройки» in both Dark and Light themes and RU/EN/UK languages; confirm consistent headers, 8px card radii, 1px micro-borders, and zero clipped/untranslated labels.

### Implementation for User Story 1

- [X] T008 [P] [US1] Replace hardcoded inline hint/label stylesheets in empty queue card and top/filter toolbars with semantic QSS object names (`#HintLabel`, `#EmptyCard`) in `app/main_window.py`
- [X] T009 [P] [US1] Standardize top header, spacing, and theme-aware button/label roles in `app/history_tab.py` per `DESIGN.md` and `contracts/ui-tabs-contract.md`
- [X] T010 [P] [US1] Standardize page header, toolbar controls, status indicator object names, and margins in `app/settings_tab.py` per `DESIGN.md`
- [X] T011 [US1] Verify live `ThemeManager.apply_theme()` and `Translator.language_changed` propagation across `MainWindow`, `HistoryTab`, and `SettingsTab` in `app/theme_manager.py` and `app/main_window.py` (depends on T008, T009, T010)
- [X] T012 [US1] Add headless offscreen tests verifying Dark/Light theme switching and 100% translation parity across `assets/ru.json`, `assets/en.json`, and `assets/uk.json` in `tests/test_ui_refresh_tabs.py`

**Checkpoint**: User Story 1 is independently functional — all 3 tabs share a cohesive Fluent look across themes and languages.

---

## Phase 4: User Story 2 - Сворачиваемые секции-аккордеоны в «Настройках» (Priority: P2)

**Goal**: Convert all 7 sections in «Настройки» into collapsible `AccordionSectionCard` blocks inside the vertical scroll feed, preserving entered/saved values and showing live status summaries when collapsed.

**Independent Test**: Collapse/expand each of the 7 settings sections, click Expand All / Collapse All, modify an option inside a section, collapse it, re-open `SettingsTab`, and verify values and `QSettings` accordion states persist accurately.

### Implementation for User Story 2

- [X] T013 [US2] Add a compact header bar with Expand All / Collapse All actions above the settings scroll feed in `app/settings_tab.py`
- [X] T014 [US2] Replace the 7 `QGroupBox#SettingsGroup` builders (`create_download_storage_settings`, `create_formats_codecs_settings`, `create_quality_settings`, `create_sniffer_settings`, `create_cookies_settings`, `create_diagnostics_settings`, `create_general_settings`) with `AccordionSectionCard` containers using `AccordionSectionConfig.section_key` and `QSettings` persistence in `app/settings_tab.py` (depends on T005, T013)
- [X] T015 [US2] Wire dynamic `AccordionSectionConfig.summary_text` updates (save folder, active quality profile, sniffer mode, cookie browser, FFmpeg/Playwright/Deno diagnostic status badges) into `SettingsTab.load_settings()`, `update_translations()`, and `update_status_indicators()` in `app/settings_tab.py` (depends on T014)
- [X] T016 [US2] Add headless PyQt6 tests in `tests/test_ui_refresh_tabs.py` verifying accordion collapse/expand `< 250 ms`, `QSettings` persistence, and value retention (`FR-005`) in `app/settings_tab.py`

**Checkpoint**: User Stories 1 and 2 work independently — Settings uses collapsible accordion cards with persistent state and live summaries.

---

## Phase 5: User Story 3 - Унификация списков, фильтров и пустых состояний (Priority: P3)

**Goal**: Unify «Загрузки» and «История» with matching filter/search bars, card-based history entries (`HistoryItemWidget`), and shared `EmptyStateCard` views for both empty data and empty filter/search results.

**Independent Test**: Inspect both «Загрузки» and «История» with 0 items, with items matching filters, and with 0 filter/search matches across wide and narrow window sizes; verify quick actions and right-click menu on history cards work without regression.

### Implementation for User Story 3

- [X] T017 [P] [US3] Implement `HistoryItemWidget` rendering `HistoryCardEntry.id`, `HistoryCardEntry.title`, `HistoryCardEntry.url`, `HistoryCardEntry.platform`, `HistoryCardEntry.status`, `HistoryCardEntry.file_path`, and `HistoryCardEntry.date` from `data-model.md` with quick action buttons (Re-download, Open File, Copy Link, Remove) in `app/history_tab.py`
- [X] T018 [US3] Replace `QTableWidget` and bottom `#StatsFrame` in `HistoryTab` with a unified filter toolbar (`HistoryFilterState.status_filter`, `HistoryFilterState.platform_filter`, `HistoryFilterState.search_query` from `data-model.md`, Refresh, Clear All), card list, and `EmptyStateCard` (`empty` and `no_results` modes) while preserving `redownload_requested` and `redownload_timerange_requested` contracts in `app/history_tab.py` (depends on T004, T017)
- [X] T019 [P] [US3] Unify `MainWindow` Downloads queue `EmptyCard` with `EmptyStateCard` (`empty` + `no_results` reset-filters mode via `QueueFilterState.status_filter`, `QueueFilterState.platform_filter`, `QueueFilterState.search_query` from `data-model.md`) and make `filter_toolbar` responsive on narrow/High-DPI widths in `app/main_window.py`
- [X] T020 [US3] Add headless PyQt6 tests verifying `HistoryTab` card actions, `HistoryFilterState` filtering, `no_results` reset flow, and `Downloads` empty/no-results states in `tests/test_ui_refresh_tabs.py`

**Checkpoint**: All 3 user stories are independently complete and verified.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Final cross-tab verification, non-scope check, and regression testing.

- [X] T021 Verify tabs «Файлы», «Telegram-бот», and «О программе» (`app/files_tab.py`, `app/telegram_tab.py`, `app/about_tab.py`) have zero unintended behavioral regressions (`FR-001`)
- [X] T022 [P] Audit `assets/ru.json`, `assets/en.json`, and `assets/uk.json` for unused/duplicate keys and format placeholder consistency
- [X] T023 Run full validation per `specs/001-refresh-legacy-tabs-ui/quickstart.md` (`$env:QT_QPA_PLATFORM="offscreen"; .\.venv\Scripts\python.exe -m pytest -v`) and verify window responsiveness/theme parity (`SC-001`..`SC-005`)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: Starts immediately.
- **Phase 2 (Foundational)**: Depends on Phase 1 completion — BLOCKS all user stories (`T004`–`T007`).
- **Phase 3 (US1 - P1 MVP)**: Depends on Phase 2 (`T006`, `T007`). Delivers visual design alignment across all 3 target tabs.
- **Phase 4 (US2 - P2)**: Depends on Phase 2 (`T005`, `T006`, `T007`) and Phase 3 (`T010`). Refactoring Settings into accordions is safest right after header/QSS alignment.
- **Phase 5 (US3 - P3)**: Depends on Phase 2 (`T004`, `T006`, `T007`) and Phase 3 (`T008`, `T009`). Can run in parallel with Phase 4 once US1 settles `main_window.py` and `history_tab.py` headers.
- **Phase 6 (Polish)**: Depends on Phases 3, 4, and 5 completion.

### Parallel Opportunities

- **Phase 1**: `T002` and `T003` run in parallel.
- **Phase 3 (US1)**: `T008` (`main_window.py`), `T009` (`history_tab.py`), and `T010` (`settings_tab.py`) modify separate files and run in parallel.
- **Phase 5 (US3)**: `T017` (`history_tab.py`) and `T019` (`main_window.py`) run in parallel.
- **Phase 4 vs Phase 5**: Once Phase 3 completes, US2 (`app/settings_tab.py`) and US3 (`app/history_tab.py` + `app/main_window.py`) affect independent modules and can proceed in parallel.

---

## Parallel Example: User Story 1

```text
T008 [P] [US1] -> app/main_window.py (Downloads QSS alignment)
T009 [P] [US1] -> app/history_tab.py (History header & theme role alignment)
T010 [P] [US1] -> app/settings_tab.py (Settings header & margins alignment)
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1 (`T001`–`T003`) + Phase 2 (`T004`–`T007`).
2. Complete Phase 3 (`T008`–`T012`).
3. Validate unified visual system across «Загрузки», «История», and «Настройки» in Dark/Light and RU/EN/UK.

### Incremental Delivery

1. **MVP (`US1`)**: Unified Fluent visual polish across the 3 target tabs.
2. **Increment 2 (`US2`)**: Collapsible accordion architecture in «Настройки» (`AccordionSectionCard`).
3. **Increment 3 (`US3`)**: Card-based «История», unified filter bars, and `EmptyStateCard` parity with «Загрузки».
4. **Final (`Phase 6`)**: Full offscreen `pytest` suite + quickstart verification.
