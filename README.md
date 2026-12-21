git add README.md# VK Calendar Notifier

Учебный сервис напоминаний о событиях календаря во ВКонтакте (FastAPI, SQLite, APScheduler). Умеет шифровать токены (Fernet), учитывать тихие часы, находить пересечения встреч, группировать близкие события без схлопывания интервалов, понимать команды переноса и отмены (`+10`, `+1ч`, `завтра`, `отмена`), формировать еженедельный дайджест с восстановлением после сбоев/рестарта и разграничивать доступ (`X-API-Key` и `X-User-ID`).

## Архитектура

- `app/models.py` — таблицы SQLite (`User`, `UserSettings`, `CalendarConnection`, `Event`, `Notification`, `JobState`, ошибки).  
- `app/logic.py` — логика правил (тихий час, конфликты, группировка без схлопывания интервалов, команды, сводка).  
- `app/clients.py` — OAuth-обмен, выборка событий внешнего календаря, отправка в VK API с повторами.  
- `app/main.py` — REST API на FastAPI, авторизация/изоляция (`401`/`403`) и фоновые задачи (периодическая синхронизация, отправка уведомлений, еженедельная сводка).

Поток данных: запрос в API / планировщик \-\> сохранение в `app.db` \-\> пересчёт уведомлений \-\> отправка в VK / обработка ответа через callback.

## Локальный запуск

```
python -m pip install -r requirements.txt
copy .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Вставьте сгенерированный ключ в `ENCRYPTION_KEY` в файле `.env`, затем:

```
python init_db.py
.\.venv\Scripts\python.exe -m pytest -v
python -m uvicorn app.main:app --reload
```

Swagger UI: `http://127.0.0.1:8000/docs`

## Переменные окружения (`.env`)

| Переменная | Описание |
| :---- | :---- |
| `API_KEY` | ключ для защиты пользовательских маршрутов (`X-API-Key`, `401` при неверном ключе) |
| `DATABASE_URL` | путь к БД (`sqlite:///./app.db`) |
| `ENCRYPTION_KEY` | ключ Fernet для шифрования токенов |
| `VK_TOKEN` | токен сообщества VK (если пусто — ошибки пишутся в лог) |
| `VK_CONFIRMATION_CODE` | код подтверждения VK Callback |
| `VK_API_VERSION` | версия VK API (`5.199`) |

## Основные эндпоинты

- `POST /api/v1/users` — создать пользователя  
- `POST /api/v1/users/{user_id}/oauth/exchange` — обмен OAuth-кода и сохранение зашифрованного токена (`X-API-Key`, `X-User-ID`)  
- `PUT /api/v1/users/{user_id}/settings` — обновить настройки (`X-API-Key`, `X-User-ID`)  
- `POST /api/v1/users/{user_id}/events/sync` — синхронизировать события и пересчитать уведомления (`X-API-Key`, `X-User-ID`)  
- `GET /api/v1/users/{user_id}/history/events` — история событий (`X-API-Key`, `X-User-ID`)  
- `GET /api/v1/users/{user_id}/history/notifications` — история уведомлений (`X-API-Key`, `X-User-ID`)  
- `POST /api/v1/vk/callback` — входящие команды из VK

Пример создания пользователя (`POST /api/v1/users`):

```json
{"external_id": "user_001", "vk_user_id": 123456789, "timezone": "Europe/Moscow", "access_token": "demo_token"}
```

Ответ (`201`):

```json
{"id": 1, "external_id": "user_001", "vk_user_id": 123456789, "timezone": "Europe/Moscow"}
```

## Файлы для проверки

- `requests.sh` — примеры `curl`\-запросов.  
- `tests/test_api.py` — интеграционные тесты API, авторизации, изоляции доступа (`403`) и сохранения переносов/отмен.  
- `tests/test_logic.py` — модульные тесты правил группировки, конфликтов, тихих часов и команд.  
- `artifacts/test_report.md` — отчёт по тестам.  
- `artifacts/sample_logs.log` — пример структурированных логов.

## Что реализовано

- Авторизация пользовательских маршрутов через `X-API-Key` (`401`) и разграничение доступа по `X-User-ID` (`403`).  
- Хранение чувствительных ключей с шифрованием (Fernet) и очищенный `.gitignore` без `.env` и `app.db`.  
- Базовый каркас подключения к внешнему календарю (OAuth-обмен токенов и периодическая синхронизация).  
- Автоматическая отправка запланированных уведомлений и предупреждений о конфликтах в VK.  
- Группировка напоминаний в `app/logic.py` без схлопывания нескольких интервалов одного события.  
- Обработка команд переноса и отмены через VK callback с привязкой к конкретному уведомлению и защитой от перезаписи при синхронизации событий.  
- Еженедельный дайджест через планировщик с учётом состояния задач (`JobState`) после сбоев и перезапуска.

## Запуск тестов

```
.\.venv\Scripts\python.exe -m pytest -v
```

Последний прогон: `7 passed` (включая `test_forbidden_cross_user_access`).