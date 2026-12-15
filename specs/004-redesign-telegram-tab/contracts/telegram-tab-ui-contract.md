# UI & Integration Contract: Вкладка «Telegram-бот» (`004-redesign-telegram-tab`)

## 1. Публичный контракт `TelegramTab` (`app/telegram_tab.py`)

### Публичные атрибуты и виджеты
- `token_input`: `PasswordLineEdit` (встроенная кнопка `viewButton` для показа/скрытия токена по удержанию мыши)
- `btn_save` (`PushButton`), `btn_stop` (`PushButton`), `btn_test` (`PushButton`), `btn_clear` (`PushButton#TelegramDangerBtn`)
- `btn_copy_auth` (`PrimaryPushButton`), `btn_new_pin` (`ToolButton`), `btn_unbind` (`PushButton#TelegramDangerBtn`), `btn_clear_log` (`PushButton`)
- `pin_display` (`QLabel#TelegramPinCode`), `admin_display` (`QLabel#TelegramChatIdPill` / `#TelegramChatIdUnbound`), `pairing_state_label` (`QLabel#TelegramMuted`)
- `status_pill` (`QFrame#TelegramStatusOnline` / `#TelegramStatusOffline`), `status_icon` (`IconWidget`), `status_label` (`QLabel`)
- `step_labels`: `list[QLabel]` (3 шага в `FlowLayout` внутри `#TelegramStepsStrip`)
- `cb_interactive_quality`, `cb_live_progress`, `cb_silent_mode`: `SwitchButton` (`setOnText("")`, `setOffText("")`)
- `event_log_view`: `QPlainTextEdit#TelegramLogView` (read-only, `minHeight: 88px`), `log_badge` (`QLabel#TelegramBadgeMuted`)
- `access_panel`: `QFrame#TelegramInspectorCard` (`minWidth: 295px`, `maxWidth: 340px в двухколоночном режиме, в вертикальном режиме занимает ширину панели`)
- `command_buttons`: `dict[str, QPushButton]` (`#TelegramCmdChip`, копируют команду в `QApplication.clipboard()` по клику)

### Публичные методы
- `load_settings()`, `update_translations()`, `update_theme_icons(is_dark: bool | None = None)`, `start_bot()`, `stop_bot()`, `clear_token()`, `test_bot()`

---

## 2. QSS Object Names (`app/theme_manager.py`, `_telegram_style(dark)`)

| ObjectName | Назначение | Dark / Light |
| :--- | :--- | :--- |
| `#TelegramCard`, `#TelegramInspectorCard` | Карточки левой колонки и правого инспектора | `#272727` / `#ffffff`, 1px микро-бордер, `radius: 8px` |
| `#TelegramInsetBox`, `#TelegramStepsStrip` | Внутренние блоки PIN / Chat ID / шаги | `rgba(ink,0.03)` / `rgba(ink,0.025)`, `radius: 6px` |
| `#TelegramLogView` | Моноширинный журнал событий | `#1b1b1b` / `#f6f6f6`, `12px`, `radius: 6px` |
| `#TelegramIconBadge`, `#TelegramSwitchIcon` | Иконки-бейджи в заголовках и строках | `rgba(ink,0.05)`, 1px бордер, `radius: 6px` |
| `#TelegramStatusOnline` / `#TelegramStatusOffline` | Статус-пил в шапке | Emerald `#10b981` / `#107c41` vs Danger `#ef4444` / `#dc2626` |
| `#TelegramPinCode` | Крупный моноширинный PIN | `#64adff` / `#005fb8`, `19px bold` |
| `#TelegramChatIdPill` / `#TelegramChatIdUnbound` | Бейдж Chat ID | Emerald pill / muted text |
| `#TelegramCardTitle`, `#TelegramSwitchTitle`, `#TelegramMuted` | Типографика карточек и описаний | `14px`/`13px`/`12px` |
| `#TelegramBadgeHint`, `#TelegramBadgeMuted`, `#TelegramStepNum` | Бейджи `@BotFather`, лога и номеров шагов | Accent / muted `radius: 6px` / `9px` |
| `#TelegramCmdChip` | Кликабельный чип команды | Fluent Blue tinted `5px` |
| `#TelegramDangerBtn` | Кнопки сброса/отвязки | Crimson-tinted `6px` |
| `#TelegramDivider`, `#TelegramSplitter`, `#TelegramScroll` | Разделители, сплиттер и прозрачный скролл | 1px divider / transparent handle & scroll |

---

## 3. Локализация (`assets/ru.json`, `assets/en.json`, `assets/uk.json`)

Ключи первоначального редизайна (100% паритет по 3 языкам):
`tg_console_subtitle`, `tg_card_token_title`, `tg_card_settings_title`, `tg_card_log_title`, `tg_card_access_title`, `tg_btn_start_short`, `tg_btn_clear_short`, `tg_btn_clear_log`, `tg_btn_copy_auth`, `tg_btn_unbind_short`, `tg_step_1`, `tg_step_2`, `tg_step_3`, `tg_quality_title`, `tg_quality_desc`, `tg_progress_title`, `tg_progress_desc`, `tg_silent_title`, `tg_silent_desc`, `tg_log_badge`, `tg_log_empty`, `tg_log_cleared`, `tg_chat_connected`, `tg_chat_unbound`, `tg_chat_unbound_hint`, `tg_commands_title`, `tg_commands_footer`, `tg_cmd_status_desc`, `tg_cmd_list_desc`, `tg_cmd_pause_desc`, `tg_cmd_resume_desc`, `tg_cmd_speed_desc`, `tg_cmd_help_desc`, `tg_copied_title`, `tg_copied_auth_msg`, `tg_copied_cmd_msg`, `tg_pin_updated_title`, `tg_pin_updated_msg`, `tg_unbind_done_title`, `tg_unbind_done_msg`, `tg_paired_title`, `tg_paired_msg`, `tg_toggle_token_tooltip`.

Журнал ограничен 50 блоками, как и буфер менеджера. Для системных записей добавлены ключи `tg_evt_*`. В каждом словаре 76 ключей `tg_*`. Вызов `test_bot()` не блокирует UI, во время запроса кнопка проверки отключена.
