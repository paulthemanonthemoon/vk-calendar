# VK Calendar Notifier

Учебный сервис для напоминаний о событиях календаря во ВКонтакте. Умеет шифровать токен, учитывать тихие часы, находить пересечения встреч, группировать близкие события и понимать команды переноса (`+10`, `+1ч`, `завтра`, `отмена`).

## Архитектура
- `app/models.py` — таблицы SQLite (пользователи, настройки, события, уведомления, ошибки).
- `app/logic.py` — логика правил (тихий час, конфликты, группировка, команды, сводка).
- `app/clients.py` — отправка в VK API с повторами.
- `app/main.py` — REST API на FastAPI и фоновая еженедельная сводка.

Поток данных: запрос в API -> сохранение в `app.db` -> пересчёт уведомлений -> отправка в VK / обработка ответа через callback.

## Локальный запуск
```powershell
python -m pip install -r requirements.txt
copy .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Вставьте сгенерированный ключ в `ENCRYPTION_KEY` в файле `.env`, затем:
```powershell
python init_db.py
python -m pytest -v
python -m uvicorn app.main:app --reload
```
Swagger UI: `http://127.0.0.1:8000/docs`

## Переменные окружения (`.env`)
| Переменная | Описание |
| :--- | :--- |
| `API_KEY` | ключ для защиты пользовательских маршрутов (`X-API-Key`) |
| `DATABASE_URL` | путь к БД (`sqlite:///./app.db`) |
| `ENCRYPTION_KEY` | ключ Fernet для шифрования токена |
| `VK_TOKEN` | токен сообщества VK (если пусто — ошибки пишутся в лог) |
| `VK_CONFIRMATION_CODE` | код подтверждения VK Callback |
| `VK_API_VERSION` | версия VK API (`5.199`) |

## Основные эндпоинты
- `POST /api/v1/users` — создать пользователя
- `POST /api/v1/users/{user_id}/oauth/exchange` — обмен OAuth-кода и сохранение зашифрованного токена
- `PUT /api/v1/users/{user_id}/settings` — обновить настройки
- `POST /api/v1/users/{user_id}/events/sync` — синхронизировать события и пересчитать уведомления
- `GET /api/v1/users/{user_id}/history/events` — история событий
- `GET /api/v1/users/{user_id}/history/notifications` — история уведомлений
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
- `requests.sh` — примеры `curl`-запросов.
- `tests/test_api.py` — интеграционные тесты API, авторизации и сохранения переносов/отмен.
- `artifacts/test_report.md` — отчёт по тестам.
- `artifacts/sample_logs.log` — пример структурированных логов.

## Что реализовано

- Авторизация пользовательских маршрутов через `X-API-Key`.
- Хранение чувствительных ключей с шифрованием (Fernet) и очищенный `.gitignore` без `.env` и `app.db`.
- Группировка напоминаний в `app/logic.py` без схлопывания нескольких интервалов одного события.
- Обработка команд переноса и отмены через VK callback с защитой от перезаписи при синхронизации событий.
- Еженедельный дайджест через планировщик с учётом состояния задач.

## Запуск тестов

```powershell
.\.venv\Scripts\python.exe -m pytest

Последний прогон: `7 passed`.