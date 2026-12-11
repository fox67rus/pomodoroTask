# Pomodoro Task Tracker

[![Tests](https://github.com/fox67rus/pomodoroTask/actions/workflows/tests.yml/badge.svg)](https://github.com/fox67rus/pomodoroTask/actions/workflows/tests.yml)

Личный трекер задач: Kanban-доска, Pomodoro-таймер и дашборд в одном месте.

Главное — работа через AI-ассистента. Сервис подключается к нему по протоколу MCP, и с задачами можно разговаривать обычным языком:

- **Выгрузить всё из головы.** Надиктуйте голосовым или напишите одним сообщением сырой список дел — ассистент разберёт его на отдельные задачи с тегами, приоритетами и дедлайнами и сам добавит их в To Do.
- **Спланировать свободное время.** «У меня есть полчаса — что успею?» или «Есть пара часов вечером, предложи план» — ассистент посмотрит задачи, учтёт дедлайны и приоритеты и предложит, что взять.
- **Навести порядок.** Спросить, что горит на неделе, перенести сделанное в Done, поменять сроки — не открывая браузер.

Доступ ассистента ограничен персональным токеном с правами только на чтение или на чтение и запись, удаление — только с подтверждением.

Сайт: https://todo.flowofai.ru · [English](README.en.md)

<!-- Скриншоты: канбан, таймер, диалог с ассистентом через MCP — добавить после редизайна (docs/screenshots/). -->

## Попробовать

Откройте https://todo.flowofai.ru и зарегистрируйтесь — у каждого пользователя свои задачи. Чтобы подключить ассистента, нужен персональный токен (см. [API-токены](#api-токены)) и инструкция из [docs/mcp.md](docs/mcp.md).

## Возможности

- Kanban-доска (To Do / In Progress / Done) с перетаскиванием, приоритетами, тегами и дедлайнами.
- Pomodoro-таймер с привязкой к задаче; завершённые сессии сохраняются.
- Dashboard: выполненные и просроченные задачи, помодоро за сегодня, ближайшие задачи.
- REST API `/api` с фильтрами (статус, тег, приоритет, дедлайн, поиск).
- MCP-сервер `/mcp` для AI-ассистентов: 7 инструментов работы с задачами.
- Персональные токены с правами `tasks:read` / `tasks:write`, в БД хранится только хэш.

## Как это выглядит с ассистентом

> **Вы** *(голосовым)*: Так, на неделе надо: продлить страховку на машину до пятницы, записаться к стоматологу, дочитать главу про асинхронность, купить подарок маме на день рождения в субботу и разобрать почту.
>
> **Ассистент:** *вызывает `list_tags()`, затем `create_task(...)` пять раз*
> Добавил в To Do 5 задач:
> - «Продлить страховку на машину» — высокий приоритет, дедлайн пт 18:00, тег «Дом»
> - «Купить подарок маме» — высокий приоритет, дедлайн пт 20:00, тег «Дом»
> - «Записаться к стоматологу» — тег «Здоровье»
> - «Дочитать главу про асинхронность» — тег «Учёба»
> - «Разобрать почту» — низкий приоритет

> **Вы:** У меня есть минут 30 до созвона. Что успею?
>
> **Ассистент:** *вызывает `list_tasks(status=["todo", "in_progress"])`*
> За полчаса реально закрыть две короткие: записаться к стоматологу (5 минут) и разобрать почту (один помодоро). Страховку лучше взять следующей — у неё дедлайн в пятницу, а это скорее час. Перенести «Разобрать почту» в In Progress?

> **Вы:** Что у меня сейчас в работе? Отчёт по проекту перенеси в готовое.
>
> **Ассистент:** *вызывает `list_tasks(status=["in_progress"])`, затем `move_task(task_id=42, status="done")`*
> В работе 3 задачи: «Подготовить демо», «Ревью API», «Купить билеты» (дедлайн завтра в 18:00). «Отчёт по проекту» перенёс в «Готово».

> **Вы:** Удали задачу «Купить билеты».
>
> **Ассистент:** *вызывает `delete_task(task_id=17)` — сервер просит подтверждение*
> Удалить «Купить билеты» (дедлайн завтра в 18:00)? Подтвердите.

Отдельного поля «сколько займёт» у задачи нет: время ассистент оценивает сам по названию и описанию. Чтобы оценка была точнее, пишите её в описании («~1 час», «2 помодоро»).

## Стек

- Python, FastAPI, SQLAlchemy 2.0, Alembic
- PostgreSQL 16 (production), SQLite (локальная разработка)
- Jinja2, Tailwind CSS, Alpine.js, SortableJS
- MCP Python SDK, Streamable HTTP (`/mcp`)
- pytest, Docker Compose, GitHub Actions, Caddy

## Быстрый запуск

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

Приложение будет доступно на `http://127.0.0.1:8000`.

Схема БД создаётся только через Alembic. При старте приложение ждёт готовую БД, но таблицы само не создаёт.

## API-токены

Персональные токены (`ptk_...`) авторизуют REST `/api/*` и MCP `/mcp`. В БД хранится только SHA-256. Выпуск через CLI:

```bash
python -m app.cli tokens create --user <username> --name "Assistant" --scope tasks:read --scope tasks:write --expires-days 90
python -m app.cli tokens list --user <username>
python -m app.cli tokens revoke --id <token_id>
```

Токен печатается один раз при создании. Не пишите его в чат, логи и репозиторий. Без `--expires-days` токен бессрочный.

Scopes: `tasks:read`, `tasks:write`. Cookie браузера даёт оба scope. Bearer приоритетнее cookie.

## REST API

Базовый URL: `/api`. Авторизация: cookie JWT или `Authorization: Bearer ptk_...`.

```bash
export TOKEN='ptk_...'

curl -s http://127.0.0.1:8000/api/tasks \
  -H "Authorization: Bearer $TOKEN"

curl -s "http://127.0.0.1:8000/api/tasks?status=todo&status=in_progress" \
  -H "Authorization: Bearer $TOKEN"

curl -s -X POST http://127.0.0.1:8000/api/tasks \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"Тест из curl","tags":["тест"]}'
```

Также: `GET/PATCH/DELETE /api/tasks/{id}` (`DELETE` только с `?confirm=true`), `POST /api/tasks/{id}/move`, `GET /api/tags`. Интерактивная документация — `/docs`.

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

## Docker и деплой

```bash
docker compose up --build
```

Перед production-запуском замените `SECRET_KEY` и пароли PostgreSQL. Пример переменных: `.env.production.example`. Деплой (GitHub Actions → GHCR → сервер, миграции до перезапуска) — [DEPLOYMENT.md](DEPLOYMENT.md).

## Лицензия

[MIT](LICENSE)
