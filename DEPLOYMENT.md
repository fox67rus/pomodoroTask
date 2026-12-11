# Deployment

Инструкция описывает деплой через GitHub Actions на сервер по SSH. Workflow собирает Docker-образ, публикует его в GitHub Container Registry, на сервере применяет миграции Alembic и перезапускает сервис `web`.

## Что делает workflow

Файл `.github/workflows/deploy.yml` запускается при push в ветку `main` и состоит из двух job:

- `build`: собирает Docker-образ и публикует теги `latest` и `${{ github.sha }}` в GHCR.
- `deploy`: подключается к серверу по SSH, подтягивает `main`, скачивает собранный SHA-образ, выполняет `alembic upgrade head`, перезапускает `web`.

Папка проекта на сервере по умолчанию:

```bash
/opt/apps/projects/pomodoro-task
```

Другой путь задаётся репозиторной переменной `DEPLOY_PROJECT_DIR` (GitHub → Settings → Variables).

## GitHub Secrets

Открой GitHub repository → `Settings` → `Secrets and variables` → `Actions` → `New repository secret` и добавь:

- `SSH_HOST`: IP или домен сервера.
- `SSH_USER`: пользователь на сервере, например `deploy` или `root`.
- `SSH_KEY`: приватный SSH-ключ без passphrase, у которого есть доступ к серверу.
- `SSH_PORT`: SSH-порт. Можно не добавлять, тогда используется `22`.

`GITHUB_TOKEN` создавать вручную не нужно. GitHub Actions предоставляет его автоматически.

## Подготовка сервера

На сервере должны быть установлены:

```bash
docker --version
docker compose version
git --version
```

Создай папку проекта и склонируй репозиторий:

```bash
sudo mkdir -p /opt/apps/projects/pomodoro-task
sudo chown -R $USER:$USER /opt/apps/projects/pomodoro-task
git clone https://github.com/fox67rus/pomodoroTask.git /opt/apps/projects/pomodoro-task
cd /opt/apps/projects/pomodoro-task
```

Проверь, что сервер может читать GitHub Container Registry:

```bash
docker login ghcr.io
```

Если пакет GHCR приватный, пользователю нужен доступ к репозиторию или token с правом `read:packages`.

## Переменные приложения

Production-секреты не хранятся в Git. `docker-compose.yml` читает их из `.env` на сервере.

Создай `.env` из примера:

```bash
cd /opt/apps/projects/pomodoro-task
cp .env.production.example .env
nano .env
```

Заполни реальные значения (см. `.env.production.example`):

```env
APP_ENV=production
SECRET_KEY=replace-with-a-long-random-secret-key
ACCESS_TOKEN_EXPIRE_MINUTES=10080
APP_TIMEZONE=Europe/Moscow
DEMO_USERNAMES=
MCP_ENABLED=true
MCP_ALLOWED_HOSTS=todo.flowofai.ru,localhost,127.0.0.1
MCP_RATE_LIMIT_PER_MINUTE=60

POSTGRES_DB=task_tracker
POSTGRES_USER=task_tracker_user
POSTGRES_PASSWORD=replace-with-a-strong-database-password
```

`SECRET_KEY` и `POSTGRES_PASSWORD` должны быть уникальными сильными значениями. Файл `.env` уже добавлен в `.gitignore`, его нельзя коммитить.

## Первый запуск вручную

После подготовки сервера:

```bash
cd /opt/apps/projects/pomodoro-task
docker compose pull web
docker compose run --rm web alembic upgrade head
docker compose up -d
docker compose ps
docker compose logs --tail=50 web
```

Если `web` падает с ошибкой `connection refused` к PostgreSQL сразу после первого запуска, проверь состояние healthcheck БД:

```bash
docker compose ps
docker compose logs --tail=50 db
docker compose up -d web
```

`web` должен стартовать только после того, как `db` перейдёт в состояние `healthy`. Приложение несколько раз подождёт готовую БД при старте (см. `main.py`), но схему само не создаёт — только Alembic.

Если после входа в форме снова ошибка, открой логи в момент отправки формы:

```bash
docker compose logs -f web
```

и повтори вход; в логе будет traceback от POST `/auth/login` или `/auth/register`.

## Первый выкат с миграциями (существующая БД)

На проде до этого плана таблица `alembic_version` отсутствует, схема создавалась через `create_all`. Перед слиянием в `main` и деплоем:

1. Бэкап PostgreSQL.
2. Сверка схемы с `0001_initial` на **копии** базы (не на живом проде).
3. Только если схема совпадает: `docker compose exec -T web alembic stamp 0001_initial`.
4. Stamp только `0001_initial` — никогда `head`, `0002` или `0003`.
5. Слияние в `main` → Actions сам выполнит `alembic upgrade head` (создаст `api_tokens`, сдвинет дедлайны в UTC) **до** перезапуска нового `web`.

Миграция `0003_deadlines_to_utc` сдвигает непустые `deadline` на −3 часа и не идемпотентна. Если новый код успеет записать настоящий UTC до `upgrade`, эти строки тоже сдвинутся — поэтому миграции идут до старта нового образа.

После выката проверьте пару задач с дедлайнами на канбане: отображаемое время должно совпасть с тем, что было до выката.

## Автоматический деплой

После настройки secrets каждый push в `main` (с изменениями в путях workflow) запустит:

1. Сборку и публикацию Docker-образа в GHCR.
2. SSH-деплой на сервер.
3. `docker compose pull web`.
4. `docker compose run --rm web alembic upgrade head`.
5. `docker compose up -d web`.

Проверить результат можно во вкладке GitHub `Actions`.

## API-токены и MCP на проде

Выпуск токена (на сервере, токен не копировать в чаты):

```bash
docker compose exec web python -m app.cli tokens create \
  --user <username> --name "Assistant" \
  --scope tasks:read --scope tasks:write --expires-days 90
```

Проверки без токена:

- `GET /api/tasks` → 401
- `POST /mcp` без Bearer → 401 и `WWW-Authenticate: Bearer`

Подключение ассистента: URL `https://todo.flowofai.ru/mcp`, Streamable HTTP, заголовок `Authorization: Bearer <PAT>`. Подробности — `docs/mcp-tz.md` и `README.md`.
