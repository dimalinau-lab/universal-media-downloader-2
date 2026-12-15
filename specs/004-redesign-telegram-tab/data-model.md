# Data Model & Helpers: Вкладка «Telegram-бот» (`004-redesign-telegram-tab`)

## 1. Модели и структуры

### `BotEventEntry`
Кортеж `(timestamp: str, tag: str, message: str)` в `TelegramBotManager._event_log` (`deque(maxlen=50)`):
- `timestamp`: `"HH:MM:SS"` локального времени
- `tag`: `"ONLINE" | "OFFLINE" | "AUTH" | "PIN" | "TEST" | "WARN" | "CMD" | "URL"`
- `message`: очищенный текст без токена или ключ tg_evt_* с необязательным значением после пробела. Вкладка подставляет перевод при отображении

### `BotCommandSpec` (`BOT_COMMANDS`)
Список реальных команд, поддерживаемых `app/telegram_bot.py`:
- `("/status", "tg_cmd_status_desc", "/status")`
- `("/list", "tg_cmd_list_desc", "/list")`
- `("/pause", "tg_cmd_pause_desc", "/pause")`
- `("/resume", "tg_cmd_resume_desc", "/resume")`
- `("/speed N", "tg_cmd_speed_desc", "/speed 500")`
- `("/help", "tg_cmd_help_desc", "/help")`

## 2. Чистые функции-хелперы

В `app/telegram_bot.py`:
- `sanitize_bot_event_text(text: str, token: str | None = None) -> str`

В `app/telegram_tab.py`:
- `format_pin_display(pin: str) -> str` (`"316875"` → `"316-875"`)
- `build_auth_command(pin: str) -> str` (`"316875"` → `"/auth 316875"`)
- `format_bot_event_line(ts: str, tag: str, message: str) -> str` (`"11:18:04 [ONLINE] Polling запущен"`)

## 3. Используемые ключи `QSettings` (без изменений схемы)
- `tg_bot_token` (`str`)
- `tg_admin_chat_id` (`str`)
- `tg_auth_pin` (`str`)
- `tg_interactive_quality` (`bool`, default `True`)
- `tg_live_progress` (`bool`, default `True`)
- `tg_silent_mode` (`bool`, default `False`)
