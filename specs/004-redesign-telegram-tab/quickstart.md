# Quickstart & Verification: Вкладка «Telegram-бот» (`004-redesign-telegram-tab`)

## Команды проверки (выполнены 2026-12-15)

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest tests/test_telegram_tab_redesign.py -v   # 13 passed
.\.venv\Scripts\python.exe -m pytest -q                                       # 208 passed
.\.venv\Scripts\python.exe -m compileall -q app tests                         # exit 0
```

## Живые визуальные рендеры (`MainWindow`, Windows QPA)
- Dark: [`./mockups/live_tg_dark.png`](./mockups/live_tg_dark.png)
- Light: [`./mockups/live_tg_light.png`](./mockups/live_tg_light.png)

Повторная проверка от 15.12.2026 включала оконный интерфейс Windows, режим одной колонки при ширине вкладки 600 пикселей и украинский интерфейс в окне 940×520. Для проверки менеджера применялся локальный имитатор клиента, без сетевого подключения, реальных настроек и доставки сообщений.
