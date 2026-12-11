# Pomodoro Task Tracker

Личные задачи, Kanban-доска и Pomodoro-таймер. REST API и MCP-сервер для ассистентов.

Сайт: https://todo.flowofai.ru

## Стек

- FastAPI, SQLAlchemy 2.0, Alembic
- SQLite для локальной разработки, PostgreSQL через Docker Compose
- Jinja2, HTMX, Tailwind CSS, Alpine.js, SortableJS
- MCP Streamable HTTP (`/mcp`)
- pytest + FastAPI TestClient

## Быстрый запуск

```bash
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

Приложение будет доступно на `http://127.0.0.1:8000`.

Схема БД создаётся только через Alembic. При старте приложение ждёт готовую БД, но таблицы само не создаёт.

## Миграции

```bash
python -m alembic upgrade head
```

## API-токены

Персональные токены (`ptk_...`) авторизуют REST `/api/*` и MCP `/mcp`. В БД хранится только SHA-256. Выпуск через CLI:

```bash
python -m app.cli tokens create --user <username> --name "Assistant" --scope tasks:read --scope tasks:write --expires-days 90
python -m app.cli tokens list --user <username>
python -m app.cli tokens revoke --id <token_id>
```

Токен печатается один раз при создании. Не пишите его в чат, логи и репозиторий.

Scopes: `tasks:read`, `tasks:write`. Cookie браузера даёт оба scope. Bearer приоритетнее cookie.

## REST API

Базовый URL: `/api`. Авторизация: cookie JWT или `Authorization: Bearer ptk_...`.

Примеры:

```bash
export TOKEN='ptk_...'

curl -s http://127.0.0.1:8000/api/tasks \
  -H "Authorization: Bearer $TOKEN"

curl -s "http://127.0.0.1:8000/api/tasks?status=todo&status=in_progress" \
  -H "Authorization: Bearer $TOKEN"

curl -s -X POST http://127.0.0.1:8000/api/tasks \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"title\":\"Тест из curl\",\"tags\":[\"тест\"]}"
```

Также: `GET/PATCH/DELETE /api/tasks/{id}` (`DELETE` только с `?confirm=true`), `POST /api/tasks/{id}/move`, `GET /api/tags`.

Даты без пояса считаются `Europe/Moscow` и в ответах отдаются со смещением `+03:00`.

## MCP

- URL: `https://todo.flowofai.ru/mcp` (локально `http://127.0.0.1:8000/mcp`)
- Транспорт: Streamable HTTP
- Заголовок: `Authorization: Bearer <PAT>`
- Инструменты: `list_tasks`, `get_task`, `create_task`, `update_task`, `move_task`, `delete_task`, `list_tags`

Подробности, проверка через curl и MCP Inspector — в [docs/mcp.md](docs/mcp.md). Отключить: `MCP_ENABLED=false`.

## Тесты

```bash
python -m pytest -q
```

## Docker

```bash
docker compose up --build
```

Перед production-запуском замените `SECRET_KEY` и пароли PostgreSQL. Пример переменных: `.env.production.example`. Деплой: `DEPLOYMENT.md`.

## Основные сценарии

1. Зарегистрироваться или войти.
2. Создать задачу на странице `Новая задача`.
3. Открыть Kanban и перетащить карточку между колонками.
4. Запустить Pomodoro для выбранной задачи.
5. Проверить статистику на Dashboard.
6. Выпустить API-токен и подключить ассистента к `/mcp`.
