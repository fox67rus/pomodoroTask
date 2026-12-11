# MCP-сервер PomodoroTask

MCP-сервер даёт AI-ассистенту (Claude, ChatGPT, Grok, Cursor и другим клиентам с поддержкой MCP) доступ к задачам пользователя: посмотреть, создать, изменить, перенести между колонками и удалить с подтверждением.

## Подключение

- URL: `https://todo.flowofai.ru/mcp` (локально `http://127.0.0.1:8000/mcp`)
- Транспорт: Streamable HTTP, без сессий (заголовок `Mcp-Session-Id` не нужен)
- Заголовок: `Authorization: Bearer ptk_...`

Токен выпускается через CLI (см. «API-токены» в [README](../README.md)). Права:

- `tasks:read` — `list_tasks`, `get_task`, `list_tags`;
- `tasks:write` — `create_task`, `update_task`, `move_task`, `delete_task`.

Для ассистента «только смотреть» достаточно `tasks:read`. Токен храните в настройках клиента или менеджере паролей, не в чатах и не в репозитории.

Пример для клиентов с конфигом `mcpServers` (например, Cursor):

```json
{
  "mcpServers": {
    "pomodoro": {
      "url": "https://todo.flowofai.ru/mcp",
      "headers": { "Authorization": "Bearer ptk_..." }
    }
  }
}
```

## Инструменты

| Инструмент | Право | Что делает |
|---|---|---|
| `list_tasks` | read | Список задач с фильтрами: `status` (несколько), `tag`, `priority`, `deadline_before`/`deadline_after`, `overdue`, `has_deadline`, поиск `q`, `limit`/`offset`. Возвращает задачи и `total`. |
| `get_task` | read | Одна задача; `include_pomodoro=true` добавляет число завершённых рабочих сессий и минуты. |
| `list_tags` | read | Теги пользователя с числом задач. |
| `create_task` | write | Новая задача: `title`, `description`, `status`, `priority`, `deadline`, `tags`. |
| `update_task` | write | Изменить поля, кроме статуса. `tags` заменяет список, `add_tags`/`remove_tags` правят его. `deadline: null` снимает дедлайн. |
| `move_task` | write | Перенести в колонку `todo`, `in_progress` или `done`; `position` от 1, без неё — в конец. |
| `delete_task` | write | Без `confirm=true` ничего не удаляет и просит подтверждения. |

Правила:

- Каждый токен видит только задачи своего владельца.
- Даты — ISO 8601 с временем. Время без пояса считается московским (`Europe/Moscow`), в ответах даты со смещением `+03:00`.
- Ограничение частоты: `MCP_RATE_LIMIT_PER_MINUTE` запросов в минуту на токен (по умолчанию 60), сверх — `429` и `Retry-After`. Много неудачных попыток с неверным токеном с одного IP тоже ограничиваются.

## Сценарии

- **Список дел одним сообщением или голосом.** Ассистент разбирает сырой текст на задачи, сверяется с существующими тегами (`list_tags`) и создаёт каждую через `create_task` в `todo`.
- **«Что успею за 30 минут / за пару часов?»** Ассистент берёт открытые задачи (`list_tasks(status=["todo", "in_progress"])`), учитывает дедлайны и приоритеты, оценивает время по названию и описанию и предлагает план; по согласию переносит выбранное через `move_task(..., status="in_progress")`.
- **Разбор доски.** «Что у меня в работе? Отчёт перенеси в готовое» — `list_tasks(status=["in_progress"])`, затем `move_task(task_id=42, status="done")`.

Примеры диалогов — в [README](../README.md#как-это-выглядит-с-ассистентом).

## Проверка через curl

```bash
export TOKEN='ptk_...'
MCP=https://todo.flowofai.ru/mcp

# Без токена — 401 и WWW-Authenticate: Bearer
curl -si -X POST $MCP -H "Content-Type: application/json" -d '{}' | head -n 1

# Инициализация
curl -s -X POST $MCP \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'

# Список инструментов
curl -s -X POST $MCP \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

# Задачи в работе
curl -s -X POST $MCP \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_tasks","arguments":{"status":["in_progress"]}}}'
```

## Проверка через MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

Транспорт **Streamable HTTP**, URL `https://todo.flowofai.ru/mcp`, заголовок `Authorization: Bearer <токен>`. На вкладке Tools можно вызвать каждый инструмент.

## Настройки сервера

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `MCP_ENABLED` | `true` | `false` отключает `/mcp` |
| `MCP_ALLOWED_HOSTS` | `todo.flowofai.ru,localhost,127.0.0.1` | разрешённые `Host` (защита от DNS rebinding) |
| `MCP_RATE_LIMIT_PER_MINUTE` | `60` | запросов в минуту на токен |
| `APP_TIMEZONE` | `Europe/Moscow` | пояс для времени без смещения |
