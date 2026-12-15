# Implementation Plan: Редизайн вкладки «Telegram-бот» — «Fluent Консоль + Инспектор доступа»

**Branch**: `004-redesign-telegram-tab` | **Date**: 2026-12-15 | **Status**: Implemented & Verified | **Spec**: [spec.md](./spec.md)

## Summary

Перевести `app/telegram_tab.py` на двухколоночную Fluent-архитектуру **Концепт 3 («Fluent Консоль + Инспектор доступа»)**, добавить санитизированный потокобезопасный журнал событий в `app/telegram_bot.py`, синхронные Dark/Light QSS-токены в `app/theme_manager.py` и полную локализацию в `assets/{ru,en,uk}.json`.

## Post-Implementation Notes (2026-12-15)

- По результатам живой визуальной проверки под Windows QPA:
  - 3-шаговая полоса `@BotFather` переведена на `FlowLayout` (`app/flow_layout.py`) для исключения горизонтального переполнения на узких окнах.
  - Кнопка обновления PIN переведена с `PushButton` на `ToolButton` для идеального центрирования иконки.
  - Бейдж `admin_display` компактно прижат влево (`addStretch(1)`), а `event_log_view` настроен на `minHeight: 88px` для чистого размещения в `1280×820` без вертикального клиппинга.
- Живые скриншоты сохранены в [`./mockups/live_tg_dark.png`](./mockups/live_tg_dark.png) и [`./mockups/live_tg_light.png`](./mockups/live_tg_light.png).

## Technical Context

- **Language/Version**: Python 3.12 (`3.11+` compatible)
- **Dependencies**: `PyQt6`, `PyQt6-Fluent-Widgets` (`SubtitleLabel`, `PasswordLineEdit`, `SwitchButton`, `PushButton`, `PrimaryPushButton`, `InfoBar`, `SingleDirectionScrollArea`, `IconWidget`, `FluentIcon`)
- **Storage**: `QSettings` (существующие ключи `tg_*`), in-memory `deque(maxlen=50)` в `TelegramBotManager`
- **Testing**: `pytest` (`QT_QPA_PLATFORM=offscreen`), `compileall`, интерактивный live click-through + визуальная проверка Dark/Light рендеров

## Constitution Check

- **I. Non-Blocking Desktop UI:** PASS — события фиксируются в памяти с `threading.Lock` и доставляются в UI через `pyqtSignal(str, str, str)`.
- **II. Multi-Engine Media Extraction & Resilience:** PASS — ядро загрузки не затрагивается.
- **III. Multilingual Localization (RU / EN / UK):** PASS — все новые ключи `tg_*` добавляются синхронно в `ru.json`, `en.json`, `uk.json`.
- **IV. Automated Testing Before Commits & Releases:** PASS — создаётся `tests/test_telegram_tab_redesign.py` и запускается полный набор `pytest`.
- **V. Windows Packaging & Frozen Path Safety:** PASS — используются только `FluentIcon` и существующие пути ресурсов.

## Project Structure

```text
app/
├── telegram_bot.py      # BotSignals.event_logged, _event_log (deque 50), sanitize_bot_event_text
├── telegram_tab.py      # Концепт 3: Fluent Консоль + Инспектор доступа
└── theme_manager.py     # Dark/Light QSS-токены #Telegram* + обновление _telegram_page

assets/
├── ru.json              # Ключи локализации tg_*
├── en.json              # Ключи локализации tg_*
└── uk.json              # Ключи локализации tg_*

tests/
└── test_telegram_tab_redesign.py  # Полный набор unit + headless Qt тестов
```

## Дополнительная проверка 15.12.2026

Тестовое уведомление выполняется в QThreadPool. Сигнал результата относится к текущему поколению проверки. Отображение журнала использует снимок менеджера, а системные записи локализуются при выводе. Для узких окон QSplitter меняет ориентацию. При ширине главного окна менее 1060 пикселей безлимитная скорость обозначается символом ∞ с полной подсказкой.
