# 005 — Аудит авторизации · 15.12.2026

## Что было до 005

- В [настройках](../../app/settings_tab.py) доступны файл cookies и выбор браузера. Тест источника сообщает количество записей. Это не подтверждает доступ к конкретному сайту.
- [Модуль браузеров](../../app/browser_cookies.py) использует локальный кэш на 300 секунд. [Рабочие потоки](../../app/threads.py) выбирают источник при запросе метаданных или загрузке. Время кэширования не определяет срок входа на сайт.
- [Интерактивный просмотр](../../app/universal_sniffer.py) и [Telegram](../../app/telegram_bot.py) имеют отдельный контекст. Автоматического продления пользовательского OAuth для сайтов в коде приложения до 005 не обнаружено.
- Первоначальный вариант 005 с Google OAuth снят по решению пользователя. Оставлена индикация метаданных локального файла. Матрица ниже справочная.

## Что поддерживают поставщики

| Сервис и источник | Условие продления | Статус в 005 |
| --- | --- | --- |
| [Google / YouTube](https://developers.google.com/identity/protocols/oauth2/native-app) | Согласие и выдача права продления для настольного клиента. [Свой канал](https://developers.google.com/youtube/data/reference/rest/v3/channels/list) проверяется с правами чтения. | Интеграция снята |
| [Twitch](https://dev.twitch.tv/docs/authentication/refresh-tokens/) | Подходящий пользовательский поток, для desktop доступен [PKCE](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/). Нужна [проверка при запуске и каждый час](https://dev.twitch.tv/docs/authentication/validate-tokens/). | Обзор |
| [TikTok](https://developers.tiktok.com/docs/en/oauth-user-access-token-management/) | Login Kit, учёт требований [desktop](https://developers.tiktok.com/docs/en/login-kit-desktop) к защите секрета и серверному обмену | Обзор |
| [X](https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code) | OAuth 2.0 с offline.access | Обзор |
| [Kick](https://docs.kick.com/getting-started/generating-tokens-oauth2-flow) | Пользовательский OAuth с продлением и заменой полученных данных доступа | Обзор |
| [Pinterest](https://developers.pinterest.com/docs/getting-started/set-up-authentication-and-authorization/) | Поддерживает continuous refresh, условия зависят от регистрации приложения | Обзор |
| VK Видео, RuTube, Facebook, Instagram | Условия фонового доступа для конкретного настольного сценария не подтверждены в рамках 005 | Не подключены |
| AnimeGO, KinoPub, HDRezka, vi3000, Lampa, Kodik, Aniboom, Alloha, Voidboost и прочие сайты | Для универсального загрузчика единый способ не подтверждён | Не подключены |
| HLS, DASH, прямые ссылки | Механизм доступа зависит от владельца ресурса | Без общего входа |

Неподтверждённое состояние не означает отсутствия API. Для каждого нового сервиса потребуется свой зарегистрированный клиент, цель использования данных и отдельные проверки правил поставщика.
