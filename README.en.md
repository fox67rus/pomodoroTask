# Pomodoro Task Tracker

[![Tests](https://github.com/fox67rus/pomodoroTask/actions/workflows/tests.yml/badge.svg)](https://github.com/fox67rus/pomodoroTask/actions/workflows/tests.yml)

A personal task tracker: Kanban board, Pomodoro timer and dashboard in one place.

The main feature is working through an AI assistant. The service connects to it over MCP (Model Context Protocol), so you can manage tasks in plain language:

- **Brain dump.** Send a raw list of things to do as one message or a voice note — the assistant splits it into separate tasks with tags, priorities and deadlines and adds them to To Do.
- **Plan your free time.** "I have 30 minutes — what can I get done?" or "I've got a couple of hours tonight, suggest a plan" — the assistant looks at your tasks, takes deadlines and priorities into account and suggests what to pick.
- **Keep the board tidy.** Ask what's urgent this week, move finished work to Done, change deadlines — without opening the browser.

The assistant's access is limited by a personal token with read-only or read-write rights; deletion always requires confirmation.

Live: https://todo.flowofai.ru · [Русская версия](README.md)

The UI is in Russian.

## Try it

Open https://todo.flowofai.ru and sign up — every user has their own tasks. To connect an assistant you need a personal token (see [API tokens](#api-tokens)) and the guide in [docs/mcp.md](docs/mcp.md) (in Russian; the config and curl examples are language-neutral).

## Features

- Kanban board (To Do / In Progress / Done) with drag and drop, priorities, tags and deadlines.
- Pomodoro timer linked to a task; completed sessions are saved.
- Dashboard: done and overdue tasks, today's pomodoros, upcoming tasks.
- REST API `/api` with filters (status, tag, priority, deadline, search).
- MCP server `/mcp` for AI assistants: 7 task tools.
- Personal tokens with `tasks:read` / `tasks:write` scopes; only a SHA-256 hash is stored.

## What it looks like with an assistant

> **You** *(voice note)*: This week I need to renew the car insurance by Friday, book a dentist, finish the chapter on async, buy a birthday present for mom for Saturday and clean up my inbox.
>
> **Assistant:** *calls `list_tags()`, then `create_task(...)` five times*
> Added 5 tasks to To Do: car insurance and mom's present with high priority and Friday deadlines, the dentist, the async chapter and the inbox (low priority).

> **You:** I have about 30 minutes before a call. What can I finish?
>
> **Assistant:** *calls `list_tasks(status=["todo", "in_progress"])`*
> Two short ones fit: book the dentist (5 minutes) and clean up the inbox (one pomodoro). Take the insurance next — it's due Friday and will take about an hour. Move "Clean up inbox" to In Progress?

There is no separate "estimate" field: the assistant estimates time from the title and description. For better estimates, put them in the description ("~1 hour", "2 pomodoros").

## MCP

- URL: `https://todo.flowofai.ru/mcp` (locally `http://127.0.0.1:8000/mcp`)
- Transport: Streamable HTTP
- Header: `Authorization: Bearer <token>`
- Tools: `list_tasks`, `get_task`, `create_task`, `update_task`, `move_task`, `delete_task`, `list_tags`

## Tech stack

- Python, FastAPI, SQLAlchemy 2.0, Alembic
- PostgreSQL 16 (production), SQLite (local development)
- Jinja2, Tailwind CSS, Alpine.js, SortableJS
- MCP Python SDK, Streamable HTTP
- pytest, Docker Compose, GitHub Actions, Caddy

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

The app runs at `http://127.0.0.1:8000`. The database schema is managed only by Alembic.

## API tokens

```bash
python -m app.cli tokens create --user <username> --name "Assistant" --scope tasks:read --scope tasks:write --expires-days 90
python -m app.cli tokens list --user <username>
python -m app.cli tokens revoke --id <token_id>
```

The token is printed once. Don't paste it into chats, logs or the repository.

## REST API

Base URL `/api`, auth via the session cookie or `Authorization: Bearer ptk_...`. Endpoints: `GET/POST /api/tasks`, `GET/PATCH/DELETE /api/tasks/{id}` (`DELETE` requires `?confirm=true`), `POST /api/tasks/{id}/move`, `GET /api/tags`. Interactive docs: `/docs`. Times without an offset are treated as `Europe/Moscow`; responses include `+03:00`.

## Tests and deployment

```bash
python -m pytest -q
docker compose up --build
```

Deployment (GitHub Actions → GHCR → server, migrations before restart): [DEPLOYMENT.md](DEPLOYMENT.md).

## License

[MIT](LICENSE)
