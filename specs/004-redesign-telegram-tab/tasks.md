# Tasks: Редизайн вкладки «Telegram-бот» — «Fluent Консоль + Инспектор доступа»

**Input**: `specs/004-redesign-telegram-tab/` (`spec.md`, `plan.md`, `contracts/telegram-tab-ui-contract.md`)

---

## Phase 1: Setup, Event Log Backend & Design Tokens

- [x] T001 Добавить `BotSignals.event_logged`, кольцевой буфер `_event_log` (`deque(maxlen=50)`), `sanitize_bot_event_text`, `record_event`, `get_recent_events`, `clear_event_log` и запись событий в ключевых точках `app/telegram_bot.py`.
- [x] T002 Добавить Dark- и Light-стили `#Telegram*` и вызов `update_theme_icons(want_dark)` для `_telegram_page` в `app/theme_manager.py`.
- [x] T003 [P] Добавить все новые ключи локализации `tg_*` в `assets/ru.json`, `assets/en.json`, `assets/uk.json`.

## Phase 2: US1 & US2 — Fluent Консоль, Токен (`PasswordLineEdit`), Инспектор доступа

- [x] T004 [US1] Реализовать чистые хелперы (`BOT_COMMANDS`, `format_pin_display`, `build_auth_command`, `format_bot_event_line`) в `app/telegram_tab.py`.
- [x] T005 [US1] Реализовать шапку (`SubtitleLabel#PageTitle`, `#TelegramStatusOnline`/`Offline`, `btn_test`, `btn_stop`) и `QSplitter` с левой консолью и правой панелью `#TelegramInspectorCard` в `app/telegram_tab.py`.
- [x] T006 [US2] Реализовать карточку «Токен бота» с `PasswordLineEdit` (глаз показа/скрытия), кнопками Запустить/Сбросить и 3-шаговой подсказкой `@BotFather` в `app/telegram_tab.py`.
- [x] T007 [US1] Реализовать в правой панели блок PIN (`316-875`, копирование `/auth <PIN>` в буфер обмена, «Новый PIN»), блок Chat ID («Отвязать») и кликабельные команды бота в `app/telegram_tab.py`.

## Phase 3: US3 — `SwitchButton` с описаниями и Журнал событий бота

- [x] T008 [US3] Реализовать карточку «Параметры работы в чате» с 3 строками `SwitchButton` (`cb_interactive_quality`, `cb_live_progress`, `cb_silent_mode`) и синхронизацией `_silent_mode` в `app/telegram_tab.py`.
- [x] T009 [US3] Реализовать карточку «Журнал событий бота» (`QPlainTextEdit#TelegramLogView` + «Очистить», подписка на `event_logged`) в `app/telegram_tab.py`.

## Phase 4: US4 — Темы, Локализация RU/EN/UK и Автотесты

- [x] T010 [US4] Реализовать `update_theme_icons(is_dark)` и полную `update_translations()` (0 захардкоженных строк) в `app/telegram_tab.py`.
- [x] T011 Создать `tests/test_telegram_tab_redesign.py` (хелперы, санитайзер токена, все кнопки/переключатели/команды/буфер обмена/лог, паритет RU/EN/UK, Dark/Light темы, ресайз).
- [x] T012 Запустить полный набор `pytest -v`, `compileall`, живой интерактивный click-through в `MainWindow` и визуальную проверку Dark/Light скриншотов.

## Повторная проверка

- [x] T013 Проверить лимит и очистку журнала, переводы событий, отвязку, ошибку запуска и поздний ответ после остановки.
- [x] T014 Пройти переключение тем и языков в MainWindow и проверить обработчики команд, ссылок и тестового уведомления на локальном имитаторе Telegram.
