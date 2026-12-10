# ТЗ: MCP-сервер для Pomodoro Task Tracker (todo.flowofai.ru)

| | |
|---|---|
| Проект | https://github.com/fox67rus/pomodoroTask (ветка `main`, коммит `8d04b39` от 10.12.2026) |
| Прод | https://todo.flowofai.ru |
| Версия ТЗ | 0.1, черновик от 10.12.2026 |
| Статус | на обсуждение |

Все ссылки на файлы ниже взяты из этого коммита. Репозиторий при подготовке ТЗ только читался, в нём ничего не менялось.

---

## 1. Цель и сценарии

**Цель.** Дать AI-ассистенту (например, Главному) возможность читать и менять задачи на канбан-доске напрямую по API, без браузера. Сейчас ассистент заходит на сайт через браузер, входит по логину и паролю и разбирает HTML. Это медленно, и всё ломается при любой правке вёрстки.

**Сценарии:**

1. **Посмотреть актуальные дела.** Ассистент запрашивает задачи с фильтром по колонке (`todo`, `in_progress`, `done`), тегу, приоритету и дедлайну (например, «просроченные» или «до пятницы») и по тексту в названии.
2. **Открыть одну задачу** вместе с описанием и связанными помодоро-сессиями.
3. **Создать задачу** с названием, описанием, колонкой, приоритетом, дедлайном и тегами.
4. **Изменить задачу**: описание, дедлайн, приоритет, теги.
5. **Перенести между колонками** (To Do → In Progress → Done) и при необходимости поменять позицию в колонке.
6. **Отметить выполненной**: частный случай переноса в `done`.
7. **Удалить задачу**, но только после явного подтверждения.
8. **Получить список тегов** с количеством задач, чтобы подсказывать существующие теги и не плодить дубли.
9. **Посмотреть статистику помодоро**: сколько сессий и минут за период, какие задачи сколько времени заняли.

**Что не входит в эту версию:** запуск и остановка помодоро-таймера через API, создание пользователей, совместные доски, OAuth-вход для сторонних клиентов (см. открытые вопросы).

---

## 2. Текущее состояние проекта

### 2.1. Стек

По `README.md`, `requirements.txt`, `Dockerfile`:

- **Бэкенд:** FastAPI (Python 3.12 в образе `python:3.12-slim`), SQLAlchemy 2.0, Alembic, Pydantic v2 / pydantic-settings.
- **БД:** PostgreSQL 16 (`postgres:16-alpine` в `docker-compose.yml`), для локальной разработки SQLite (`app/core/config.py`).
- **Фронтенд:** серверный рендеринг на Jinja2 (`app/templates/`) плюс немного JS: SortableJS для перетаскивания карточек (`app/static/js/kanban.js`), таймер (`app/static/js/pomodoro.js`).
- **Аутентификация:** логин и пароль через HTML-форму (`app/routers/auth.py`). Пароль хранится как bcrypt-хэш (passlib), после входа выдаётся JWT (PyJWT, HS256), который кладётся в cookie `access_token` с флагами `httponly`, `samesite=lax`, срок 7 дней (`ACCESS_TOKEN_EXPIRE_MINUTES=10080`). Cookie читается в `app/core/deps.py` (`get_current_user_optional` / `get_current_user`).
- **Деплой:** Docker Compose, два сервиса: `web` и `db`. Образ собирается в GitHub Actions и публикуется в GHCR, потом на сервере по SSH выполняется `docker compose pull web && up -d web` (`.github/workflows/deploy.yml`, `DEPLOYMENT.md`). Папка на сервере: `/opt/apps/projects/pomodoro-task`.
- **Обратный прокси — Caddy, а не nginx.** В `docker-compose.yml` у сервиса `web` стоят метки `caddy: todo.flowofai.ru` и `caddy.reverse_proxy: "{{upstreams 8000}}"`, а ответ прод-сервера содержит заголовок `via: 1.1 Caddy`. Порт `web` опубликован только на `127.0.0.1:8000`.

### 2.2. Модель данных

**`users`** (`app/models/user.py`): `id`, `email` (уникальный), `username` (уникальный), `hashed_password`, `is_active`, `created_at`.
Признака «демо-аккаунт» в модели нет. Демо и личный аккаунт отличаются только тем, кто ими пользуется.

**`tasks`** (`app/models/task.py`):

| Поле | Тип | Примечание |
|---|---|---|
| `id` | int PK | |
| `title` | String(200) | обязательное |
| `description` | Text, nullable | |
| `status` | Enum `TaskStatus`: `todo`, `in_progress`, `done` | колонка канбана; `native_enum=False`, то есть строка |
| `priority` | Enum `TaskPriority`: `low`, `medium`, `high` | по умолчанию `medium`, а не `low` |
| `deadline` | DateTime(timezone=True), nullable | форма ввода — `datetime-local` (`app/templates/tasks/form.html`), `parse_datetime` (`app/utils/forms.py`) вызывает `datetime.fromisoformat` и **не добавляет часовой пояс** |
| `tags` | JSON, список строк | в форме вводятся через запятую, `parse_tags` делит строку по `,` |
| `position` | int | порядок в колонке |
| `user_id` | FK → users.id, CASCADE | владелец |
| `created_at`, `updated_at` | DateTime(timezone=True) | |

**`pomodoro_sessions`** (`app/models/pomodoro.py`): `id`, `user_id`, `task_id` (nullable, SET NULL), `session_type` (`work`, `short_break`, `long_break`), `duration_minutes` (1–180), `started_at`, `ended_at`, `completed`.

Миграции Alembic: пока одна, `migrations/versions/0001_initial.py`. При старте приложение само создаёт таблицы через `Base.metadata.create_all` (`main.py`, `lifespan`), **Alembic в деплое не запускается**.

### 2.3. Существующие маршруты

| Маршрут | Что делает | Файл |
|---|---|---|
| `GET /auth/login`, `POST /auth/login`, `GET/POST /auth/register`, `POST /auth/logout` | вход, регистрация, выход (HTML) | `app/routers/auth.py` |
| `GET /dashboard`, `GET /kanban` | страницы | `app/routers/dashboard.py` |
| `GET /tasks/new`, `POST /tasks`, `GET/POST /tasks/{id}/edit`, `POST /tasks/{id}/delete` | формы задач (HTML) | `app/routers/tasks.py` |
| `POST /tasks/{id}/status` | перенос карточки (форма: `status`, `position`), ответ 204 | `app/routers/tasks.py` |
| **`GET /api/tasks`** | все задачи пользователя, без фильтров | `app/routers/tasks.py:159` |
| **`POST /api/tasks`** | создать, 201 | `app/routers/tasks.py:167` |
| **`GET /api/tasks/{id}`** | одна задача, 404 для чужой | `app/routers/tasks.py:176` |
| **`PATCH /api/tasks/{id}`** | частичное изменение | `app/routers/tasks.py:188` |
| **`DELETE /api/tasks/{id}`** | удалить, 204 | `app/routers/tasks.py:201` |
| `POST /pomodoro/sessions` | записать завершённую сессию (форма) | `app/routers/pomodoro.py` |
| **`GET /pomodoro/api/sessions`** | последние 50 сессий | `app/routers/pomodoro.py:95` |

**Вывод: REST API уже есть.** Все операции с задачами (CRUD) доступны по JSON. Но у него три ограничения:

1. **Авторизация только через cookie** `access_token`. Заголовка `Authorization: Bearer` код не читает. Проверка на проде: `GET https://todo.flowofai.ru/api/tasks` без cookie возвращает `{"detail":"Not authenticated"}`.
2. **Нет фильтров** у `GET /api/tasks`: ни по статусу, ни по тегу, ни по дедлайну.
3. **Нет отдельного JSON-эндпоинта для переноса** между колонками (перенос есть только как форма `POST /tasks/{id}/status`), нет списка тегов и статистики помодоро.

### 2.4. Чего нет

- Токенов доступа для программ (personal access tokens).
- MCP-сервера: `GET /mcp` на проде возвращает 404.
- Ограничения частоты запросов (rate limiting).
- Запуска миграций Alembic при деплое.

---

## 3. REST API (доработка существующего)

Новый REST API писать не нужно, достаточно расширить существующий `/api/tasks` и добавить Bearer-авторизацию. MCP-сервер будет вызывать те же функции `app/crud/tasks.py` напрямую, без HTTP, так что REST и MCP всегда будут вести себя одинаково.

### 3.1. Общие правила

- **Авторизация:** `Authorization: Bearer <PAT>` (см. раздел 5). Cookie-авторизация для браузера остаётся как есть. Если в запросе есть и заголовок, и cookie, приоритет у заголовка.
- **Формат времени:** ISO 8601 с часовым поясом, например `2026-12-11T18:00:00+03:00`. Если пояс не указан, считать время московским (`Europe/Moscow`) и сохранять с поясом. В ответе всегда отдавать время с поясом.
- **Теги:** в JSON — массив строк `["работа", "ai"]`. Тег обрезается по краям, приводится к нижнему регистру для сравнения, дубли убираются.
- **Ошибки:** формат FastAPI `{"detail": "..."}`. Коды: 401 (нет или неверный токен), 403 (у токена нет нужного scope), 404 (задача не найдена или чужая), 422 (ошибка валидации), 429 (превышен лимит запросов).

### 3.2. `GET /api/tasks` — список с фильтрами

Новые необязательные query-параметры:

| Параметр | Тип | Описание |
|---|---|---|
| `status` | `todo` \| `in_progress` \| `done`, можно несколько | фильтр по колонке |
| `tag` | строка | задачи, у которых есть этот тег |
| `priority` | `low` \| `medium` \| `high` | |
| `deadline_before` / `deadline_after` | datetime | диапазон дедлайнов |
| `overdue` | bool | `deadline < now` и статус не `done` |
| `has_deadline` | bool | есть / нет дедлайна |
| `q` | строка | поиск по названию и описанию (без учёта регистра) |
| `limit` | int, 1–200, по умолчанию 100 | |
| `offset` | int | |

Пример:

```http
GET /api/tasks?status=todo&status=in_progress&tag=работа&overdue=false
Authorization: Bearer ptk_...
```

```json
[
  {
    "id": 42,
    "title": "Записаться к стоматологу",
    "description": "Позвонить в клинику, выбрать время",
    "status": "in_progress",
    "priority": "medium",
    "deadline": "2026-12-11T18:00:00+03:00",
    "tags": ["дом", "здоровье"],
    "position": 1,
    "user_id": 3,
    "created_at": "2026-12-10T09:00:00+03:00",
    "updated_at": "2026-12-10T09:05:00+03:00"
  }
]
```

Без параметров эндпоинт ведёт себя как сейчас и возвращает все задачи.

### 3.3. `POST /api/tasks` — создать (без изменений формата)

```json
{
  "title": "Обдумать рабочий проект для портфолио",
  "description": "Выбрать идею из рабочих задач и описать её для портфолио",
  "status": "todo",
  "priority": "medium",
  "deadline": null,
  "tags": ["портфолио"]
}
```

Ответ 201 — объект задачи в формате выше.

### 3.4. `GET /api/tasks/{id}`, `PATCH /api/tasks/{id}`, `DELETE /api/tasks/{id}`

Без изменений, только добавляется Bearer. Для `PATCH` передаются только изменяемые поля:

```json
{ "description": "Новое описание", "deadline": "2026-12-14T10:00:00+03:00" }
```

Чтобы **снять** дедлайн, нужно отличать «поле не передали» от «передали null». Сейчас `update_task` использует `exclude_unset=True` (`app/crud/tasks.py`), так что `{"deadline": null}` уже работает как «очистить». Это надо закрепить тестом.

### 3.5. Новый `POST /api/tasks/{id}/move` — перенос между колонками

```json
{ "status": "done", "position": null }
```

Ответ 200 — обновлённая задача. Использует существующую `update_task_status` (`app/crud/tasks.py`). Если `position` не указан, ставить задачу в конец целевой колонки.

### 3.6. Новый `GET /api/tags` — список тегов

```json
[
  { "tag": "работа", "count": 5 },
  { "tag": "figma", "count": 2 }
]
```

### 3.7. Новый `GET /api/pomodoro/stats` — статистика помодоро

Параметры: `from`, `to` (даты), `task_id` (необязательно).

```json
{
  "from": "2026-12-01",
  "to": "2026-12-10",
  "work_sessions": 14,
  "work_minutes": 350,
  "by_task": [
    { "task_id": 42, "title": "Записаться к стоматологу", "sessions": 1, "minutes": 25 }
  ],
  "by_day": [
    { "date": "2026-12-09", "sessions": 3, "minutes": 75 }
  ]
}
```

Учитываются только сессии `session_type = work` и `completed = true`.

---

## 4. MCP-сервер

### 4.1. SDK и размещение

- **SDK:** официальный MCP Python SDK, пакет `mcp` (на PyPI последняя версия 2.3.0). **Важно:** в 2.x класс `FastMCP` переименован в `MCPServer` (`from mcp.server.mcpserver import MCPServer`). Старые примеры из интернета с `from mcp.server.fastmcp import FastMCP` на 2.x не заработают. Вариант: закрепить `mcp>=2.3,<3` и писать на `MCPServer`, или закрепить `mcp<2` и писать на `FastMCP`. Рекомендую 2.x.
- **Размещение: внутри существующего приложения**, отдельный сервис не нужен. Причины: тот же стек, та же БД и те же CRUD-функции, один контейнер и один деплой, не нужен внутренний HTTP между сервисами.
- **Транспорт:** Streamable HTTP, путь **`/mcp`**. Режим `stateless_http=True` и `json_response=True`: сервер не хранит сессии, каждый запрос самостоятельный. Это упрощает перезапуск контейнера при деплое и работу за прокси.

Схема подключения (псевдокод):

```python
# app/mcp_server/server.py
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("pomodoro-task")
# ... регистрация инструментов из tools.py

# main.py
mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True)

@asynccontextmanager
async def lifespan(app):
    ...  # существующая проверка БД
    async with mcp.session_manager.run():   # MCP требует запущенный session manager
        yield

app.mount("/", mcp_app)  # маршрут /mcp уже внутри mcp_app; монтировать так, чтобы не перекрыть остальные маршруты
```

Точная схема монтирования и lifespan проверяется на этапе реализации: `session_manager` доступен только после вызова `streamable_http_app()`. Вариант с `app.mount("/mcp", ...)` даёт путь `/mcp/`, и клиенты могут получать редирект. Нужно проверить оба варианта и выбрать тот, где `POST /mcp` отвечает без редиректа.

### 4.2. Общие правила инструментов

- Каждый инструмент работает **только с задачами владельца токена**. `user_id` берётся из проверенного токена, а не из аргументов.
- Инструменты, которые меняют данные (`create_task`, `update_task`, `move_task`, `delete_task`), требуют scope `tasks:write`. Инструменты чтения работают и со scope `tasks:read`.
- В описаниях инструментов (поле `description`) прямо указать формат дат, значения статусов и правило «дедлайн только для срочного», чтобы ассистент не ставил дедлайны сам.
- Аннотации MCP (`ToolAnnotations`): `readOnlyHint=true` для чтения, `destructiveHint=true` для `delete_task`, `idempotentHint=true` для `move_task`.
- Ответ инструмента — структурированный JSON (Pydantic-модель задачи, та же `TaskRead`).
- Ошибки возвращаются как ошибка инструмента с понятным текстом на русском или английском, например «Задача 999 не найдена».

### 4.3. Список инструментов

| Инструмент | Назначение | Scope | Аннотации |
|---|---|---|---|
| `list_tasks` | список задач с фильтрами | read | readOnly |
| `get_task` | одна задача подробно | read | readOnly |
| `create_task` | создать задачу | write | |
| `update_task` | изменить поля задачи | write | idempotent |
| `move_task` | перенести в другую колонку / изменить позицию | write | idempotent |
| `delete_task` | удалить с подтверждением | write | destructive |
| `list_tags` | теги и количество задач | read | readOnly |
| `get_pomodoro_stats` | статистика помодоро (необязательно, этап 2) | read | readOnly |

#### `list_tasks`

```json
{
  "type": "object",
  "properties": {
    "status": {
      "type": "array",
      "items": { "enum": ["todo", "in_progress", "done"] },
      "description": "Колонки канбана. Пусто — все."
    },
    "tag": { "type": "string" },
    "priority": { "enum": ["low", "medium", "high"] },
    "deadline_before": { "type": "string", "format": "date-time", "description": "ISO 8601 с часовым поясом, без пояса — Europe/Moscow" },
    "deadline_after": { "type": "string", "format": "date-time" },
    "overdue": { "type": "boolean", "description": "Только просроченные и не выполненные" },
    "has_deadline": { "type": "boolean" },
    "q": { "type": "string", "description": "Поиск по названию и описанию" },
    "limit": { "type": "integer", "minimum": 1, "maximum": 200, "default": 100 },
    "offset": { "type": "integer", "minimum": 0, "default": 0 }
  },
  "additionalProperties": false
}
```

Ответ: `{ "tasks": [Task], "total": 17 }`.

#### `get_task`

```json
{
  "type": "object",
  "properties": {
    "task_id": { "type": "integer" },
    "include_pomodoro": { "type": "boolean", "default": false }
  },
  "required": ["task_id"],
  "additionalProperties": false
}
```

Ответ: задача плюс, если запрошено, `pomodoro: { "sessions": 3, "minutes": 75 }`.

#### `create_task`

```json
{
  "type": "object",
  "properties": {
    "title": { "type": "string", "minLength": 1, "maxLength": 200 },
    "description": { "type": ["string", "null"] },
    "status": { "enum": ["todo", "in_progress", "done"], "default": "todo" },
    "priority": { "enum": ["low", "medium", "high"], "default": "medium" },
    "deadline": { "type": ["string", "null"], "format": "date-time", "description": "Ставить только для срочного. ISO 8601, время обязательно, без пояса — Europe/Moscow" },
    "tags": { "type": "array", "items": { "type": "string" }, "default": [] }
  },
  "required": ["title"],
  "additionalProperties": false
}
```

Ответ: созданная задача.

#### `update_task`

```json
{
  "type": "object",
  "properties": {
    "task_id": { "type": "integer" },
    "title": { "type": "string", "minLength": 1, "maxLength": 200 },
    "description": { "type": ["string", "null"] },
    "priority": { "enum": ["low", "medium", "high"] },
    "deadline": { "type": ["string", "null"], "format": "date-time", "description": "null — снять дедлайн" },
    "tags": { "type": "array", "items": { "type": "string" }, "description": "Полностью заменяет список тегов" },
    "add_tags": { "type": "array", "items": { "type": "string" } },
    "remove_tags": { "type": "array", "items": { "type": "string" } }
  },
  "required": ["task_id"],
  "additionalProperties": false
}
```

Передаются только изменяемые поля. Для статуса есть отдельный `move_task`, чтобы перенос был явным действием. `tags` и `add_tags`/`remove_tags` одновременно не передаются (ошибка валидации).

#### `move_task`

```json
{
  "type": "object",
  "properties": {
    "task_id": { "type": "integer" },
    "status": { "enum": ["todo", "in_progress", "done"] },
    "position": { "type": ["integer", "null"], "minimum": 1, "description": "Позиция в колонке, пусто — в конец" }
  },
  "required": ["task_id", "status"],
  "additionalProperties": false
}
```

Отметить выполненной = `move_task(task_id, status="done")`.

#### `delete_task` — удаление с подтверждением

```json
{
  "type": "object",
  "properties": {
    "task_id": { "type": "integer" },
    "confirm": { "type": "boolean", "default": false }
  },
  "required": ["task_id"],
  "additionalProperties": false
}
```

Логика:

1. `confirm=false` (по умолчанию): **ничего не удалять**, вернуть `{ "deleted": false, "task": {...}, "message": "Подтвердите удаление: вызовите delete_task с confirm=true" }`.
2. `confirm=true`: удалить, вернуть `{ "deleted": true, "task_id": 42, "title": "..." }`.

Так ассистент сначала показывает пользователю, что именно будет удалено, и удаляет только после «да». Альтернатива — механизм MCP elicitation (сервер сам спрашивает клиента), но он поддерживается не всеми клиентами, поэтому базовый вариант — флаг `confirm`.

#### `list_tags`

Вход: `{}`. Ответ: `{ "tags": [ { "tag": "работа", "count": 5 } ] }`.

#### `get_pomodoro_stats` (этап 2)

```json
{
  "type": "object",
  "properties": {
    "date_from": { "type": "string", "format": "date" },
    "date_to": { "type": "string", "format": "date" },
    "task_id": { "type": "integer" }
  },
  "additionalProperties": false
}
```

Ответ — как в 3.7.

### 4.4. Предлагаемая структура файлов

```
app/
  mcp_server/
    __init__.py
    server.py      # MCPServer, регистрация инструментов, streamable_http_app
    tools.py       # функции инструментов
  routers/
    api_tokens.py  # страница «Токены доступа» (создание, отзыв)
    api_v1...      # доработка существующих /api/*
  models/
    api_token.py   # таблица api_tokens
  core/
    tokens.py      # генерация, хэширование, проверка PAT
    deps.py        # get_current_user + поддержка Bearer
  cli.py           # python -m app.cli tokens create ...
migrations/versions/0002_api_tokens.py
```

---

## 5. Авторизация

### 5.1. Personal Access Tokens (PAT)

- **Формат токена:** `ptk_` + 32 случайных байта в base64url (`secrets.token_urlsafe(32)`). Префикс помогает отличать токены от JWT и находить их в логах.
- **Хранение:** в БД только **хэш** токена. Токен случайный и длинный, поэтому достаточно быстрого SHA-256 (bcrypt тут не нужен и замедлит каждый запрос). Для отображения в списке хранится первые 8 символов после префикса (`token_prefix`).
- **Передача:** заголовок `Authorization: Bearer ptk_...`. Только по HTTPS.
- **Привязка к пользователю:** у каждого токена свой `user_id`. Все запросы через него видят только задачи этого пользователя. В аргументах инструментов поля «пользователь» нет.
- **Scopes:** `tasks:read` и `tasks:write`. Токен для ассистента «только посмотреть» получает `tasks:read`.
- **Срок действия:** необязательный `expires_at`. Рекомендуется ставить срок, например 90 дней.
- **Отзыв:** `revoked_at`. Отозванный токен сразу перестаёт работать.
- **Последнее использование:** `last_used_at`, обновлять не чаще раза в минуту, чтобы не писать в БД на каждый запрос.

### 5.2. Где проверяется токен

1. **REST `/api/*`:** новая зависимость в `app/core/deps.py`, например `get_api_user`. Сначала смотрит `Authorization: Bearer`, если его нет — cookie `access_token`, как сейчас. Существующие HTML-страницы не меняются.
2. **MCP `/mcp`:** либо собственный ASGI-middleware перед MCP-приложением, который проверяет Bearer и кладёт пользователя и scopes в `contextvar`, либо штатный механизм SDK (`TokenVerifier` + `AuthSettings`, пользователь доступен через `get_access_token()`). У штатного механизма есть минус: `AuthSettings` требует `issuer_url` и `resource_server_url` и рассчитан на OAuth. Поэтому для PAT проще свой middleware: если токена нет или он неверный, отвечать `401` с `WWW-Authenticate: Bearer`.

### 5.3. Выпуск токенов

Два способа, достаточно одного, лучше оба:

- **Страница в интерфейсе** «Настройки → Токены доступа» (за логином): название токена, scopes (галочки), срок. После создания токен показывается **один раз** с кнопкой «Скопировать». Ниже список токенов: название, префикс, scopes, создан, последний раз использован, кнопка «Отозвать».
- **CLI** на сервере, удобно для автоматизации:

```bash
docker compose exec web python -m app.cli tokens create --user <username> --name "Главный" --scope tasks:read --scope tasks:write --expires-days 90
docker compose exec web python -m app.cli tokens list --user <username>
docker compose exec web python -m app.cli tokens revoke --id 5
```

### 5.4. Демо-аккаунт

- В коде нет признака демо-аккаунта. Изоляция обеспечивается привязкой токена к `user_id`: токен личного аккаунта не видит демо-доску и наоборот.
- Если демо-аккаунт открыт всем и его пароль известен, любой вошедший в него через сайт может создать токен для демо. Это нормально, пока через токен доступны только демо-данные. Если нужно, можно запретить выпуск токенов для демо по списку в настройке `DEMO_USERNAMES`.

### 5.5. Ограничение частоты запросов

- Простой лимит на токен: например, 60 запросов в минуту. При превышении — `429` с заголовком `Retry-After`.
- Реализация: в памяти процесса (один контейнер `web`, этого достаточно) или библиотека `slowapi`. Redis не нужен.
- Отдельно ограничить неудачные попытки авторизации с одного IP, например 10 в минуту.

### 5.6. HTTPS и CORS

- HTTPS уже обеспечивает Caddy (сертификат выпускается автоматически). Для `/mcp` отдельная настройка не нужна, трафик идёт через тот же домен.
- **CORS для MCP не нужен:** ассистент ходит с сервера, а не из браузерной страницы. CORSMiddleware в проекте сейчас не подключён, добавлять его не надо.
- Защита от DNS rebinding в SDK: проверять заголовок `Host`. Добавить `todo.flowofai.ru` в `allowed_hosts` (`TransportSecuritySettings`), иначе запросы с прода могут получать 421.

---

## 6. Изменения в БД

Одна новая таблица `api_tokens`. Таблицы `tasks`, `users`, `pomodoro_sessions` не меняются.

```python
# migrations/versions/0002_api_tokens.py
def upgrade():
    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),  # sha256 hex
        sa.Column("scopes", sa.JSON(), nullable=False),                       # ["tasks:read", "tasks:write"]
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )

def downgrade():
    op.drop_table("api_tokens")
```

**Важно про миграции.** Сейчас при старте работает `Base.metadata.create_all` (`main.py`), оно создаёт недостающие таблицы и создаст `api_tokens` тоже. Но Alembic при деплое не запускается, поэтому таблица `alembic_version` останется на `0001_initial`. Нужно одно из двух:

1. Добавить в деплой шаг `docker compose exec -T web alembic upgrade head` (рекомендуется, это правильный путь на будущее).
2. Вручную выполнить `alembic stamp 0002_api_tokens` после первого запуска.

Перед миграцией сделать бэкап: `docker compose exec db pg_dump -U $POSTGRES_USER $POSTGRES_DB > backup_$(date +%F).sql`.

---

## 7. Деплой и конфигурация

### 7.1. Зависимости

В `requirements.txt` добавить:

```
mcp>=2.3,<3
```

### 7.2. Переменные окружения (новые)

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `MCP_ENABLED` | `true` | включить `/mcp` |
| `APP_TIMEZONE` | `Europe/Moscow` | пояс для дат без смещения |
| `MCP_ALLOWED_HOSTS` | `todo.flowofai.ru,localhost,127.0.0.1` | разрешённые `Host` для защиты от DNS rebinding |
| `MCP_RATE_LIMIT_PER_MINUTE` | `60` | лимит запросов на токен |
| `DEMO_USERNAMES` | пусто | кому запрещён выпуск токенов (необязательно) |

Добавить их в `app/core/config.py` (`Settings`), `.env.example`, `.env.production.example`. Если понадобится прокинуть в контейнер, то и в `environment` сервиса `web` в `docker-compose.yml`.

### 7.3. Прокси (Caddy)

Сейчас Caddy настроен метками и проксирует весь домен на `web:8000` (`docker-compose.yml`). Для `/mcp` отдельный маршрут не нужен, потому что MCP живёт в том же приложении.

Если позже Caddy будет настраиваться через Caddyfile, для Streamable HTTP важно:

```caddyfile
todo.flowofai.ru {
    reverse_proxy /mcp* web:8000 {
        flush_interval -1   # не буферизовать поток, если будет использоваться SSE
    }
    reverse_proxy web:8000
}
```

При `json_response=True` ответы обычные JSON, и буферизация не мешает.

Если перед Caddy когда-нибудь появится nginx, в его `location /mcp` нужно: `proxy_http_version 1.1`, `proxy_buffering off`, `proxy_read_timeout 300s` и передача заголовка `Authorization` (по умолчанию nginx его передаёт).

### 7.4. Порядок выката

1. Бэкап БД.
2. Слить изменения в `main` → GitHub Actions соберёт образ и перезапустит `web`.
3. Применить миграцию (см. раздел 6).
4. Проверить `/mcp` и выпустить токен.

---

## 8. Тестирование

### 8.1. Автотесты (pytest, как в `tests/test_app.py`)

- PAT: создание, проверка верного токена, неверного, отозванного, просроченного.
- Bearer в `/api/tasks`: работает; без токена и cookie — 401.
- Scope: токен `tasks:read` не может создать или изменить задачу (403).
- Изоляция: токен пользователя A не видит и не меняет задачи пользователя B (404), по аналогии с `test_user_cannot_access_other_users_task`.
- Фильтры `GET /api/tasks`: по статусу, тегу, дедлайну, `overdue`.
- Часовые пояса: дата без пояса сохраняется как московская, в ответе есть смещение.
- MCP: через клиент MCP SDK (`streamable_http_client` с заголовком) вызвать каждый инструмент; `delete_task` без `confirm` не удаляет.

### 8.2. Проверка curl (REST)

```bash
export TOKEN='ptk_...'   # не вставлять токен в чаты и репозиторий

curl -s https://todo.flowofai.ru/api/tasks \
  -H "Authorization: Bearer $TOKEN"

curl -s "https://todo.flowofai.ru/api/tasks?status=todo&status=in_progress" \
  -H "Authorization: Bearer $TOKEN"

curl -s -X POST https://todo.flowofai.ru/api/tasks \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"Тест из curl","tags":["тест"]}'
```

### 8.3. Проверка curl (MCP, Streamable HTTP)

```bash
# 1. Инициализация
curl -s -X POST https://todo.flowofai.ru/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'

# 2. Список инструментов
curl -s -X POST https://todo.flowofai.ru/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

# 3. Вызов list_tasks
curl -s -X POST https://todo.flowofai.ru/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_tasks","arguments":{"status":["in_progress"]}}}'
```

Версию протокола в `initialize` брать ту, которую поддерживает установленная версия SDK. В stateless-режиме заголовок `Mcp-Session-Id` не нужен.

### 8.4. MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

В интерфейсе выбрать транспорт **Streamable HTTP**, URL `https://todo.flowofai.ru/mcp`, в заголовках добавить `Authorization: Bearer <токен>`. Дальше открыть вкладку Tools, выполнить каждый инструмент и проверить ответы и ошибки.

---

## 9. Подключение к ассистенту

- **URL:** `https://todo.flowofai.ru/mcp`
- **Транспорт:** Streamable HTTP
- **Заголовок:** `Authorization: Bearer <PAT>`
- Токен хранить в защищённом хранилище ассистента (Vault), в чат и в репозиторий не писать.
- Для ассистента, которому разрешено менять задачи: scopes `tasks:read`, `tasks:write`. Для режима «только смотреть»: `tasks:read`.

После подключения ассистент сможет, например, отвечать «что у меня сейчас в работе» через `list_tasks(status=["in_progress"])` и переносить выполненное через `move_task(..., status="done")`.

---

## 10. Этапы реализации и критерии готовности

### Этап 1. Токены доступа
- [ ] Модель `ApiToken` и миграция `0002_api_tokens`.
- [ ] Генерация, SHA-256-хэш, проверка, отзыв (`app/core/tokens.py`).
- [ ] Bearer в `/api/*` рядом с cookie.
- [ ] Страница «Токены доступа» и/или CLI.
- [ ] Тесты на токены, scopes, изоляцию пользователей.

### Этап 2. Доработка REST
- [ ] Фильтры в `GET /api/tasks`.
- [ ] `POST /api/tasks/{id}/move`.
- [ ] `GET /api/tags`.
- [ ] Единое правило часовых поясов (`APP_TIMEZONE`).

### Этап 3. MCP
- [ ] `mcp` в зависимостях, `app/mcp_server/`.
- [ ] Монтирование на `/mcp`, lifespan с `session_manager.run()`.
- [ ] Инструменты: `list_tasks`, `get_task`, `create_task`, `update_task`, `move_task`, `delete_task` (с `confirm`), `list_tags`.
- [ ] Авторизация `/mcp` по Bearer, 401 без токена.
- [ ] Rate limiting.
- [ ] Проверка через MCP Inspector и curl.

### Этап 4. Деплой и подключение
- [ ] Бэкап БД, миграции в деплое.
- [ ] Выкат на прод, проверка `/mcp`.
- [ ] Выпуск токена для ассистента, подключение ассистента.
- [ ] Обновить `README.md`: раздел про API и MCP.

### Этап 5 (необязательно)
- [ ] `get_pomodoro_stats` и `GET /api/pomodoro/stats`.
- [ ] Журнал действий через токены (кто, когда, что изменил).

**Готово, если:**
1. Ассистент без браузера получает список задач по статусу, тегу и дедлайну через MCP.
2. Ассистент создаёт, меняет, переносит и (после подтверждения) удаляет задачи, изменения сразу видны на канбан-доске.
3. Без токена или с отозванным токеном `/mcp` и `/api/*` отвечают 401.
4. Токен одного пользователя не даёт доступа к задачам другого, включая демо.
5. Сайт для людей (вход, канбан, помодоро) работает как раньше.

---

## 11. Открытые вопросы

1. **Выпуск токенов:** страница в интерфейсе, CLI или оба?
2. **Часовой пояс дедлайнов.** Сейчас форма `datetime-local` сохраняет время без пояса, а в карточке оно выводится как есть (`task_card.html`). Нужно решить: считать такое время московским или UTC? Есть ли уже задачи с «съехавшим» временем, которые надо поправить?
3. **Миграции при деплое.** Добавляем `alembic upgrade head` в GitHub Actions или пока запускаем вручную?
4. **Удаление.** Достаточно флага `confirm`, или лучше вообще не давать ассистенту удалять задачи (только переносить в `done`)?
5. **Демо-аккаунт.** Разрешать ли ему выпуск токенов?
6. **Статистика помодоро** через MCP нужна в первой версии или позже?
7. **Версия SDK.** Закрепляем `mcp` 2.x (`MCPServer`) или 1.x (`FastMCP`)?
8. **Прокси.** Подтвердить, что перед Caddy нет nginx (по ответу сервера виден только Caddy).
