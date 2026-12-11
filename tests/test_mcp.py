import asyncio
import os
from contextlib import asynccontextmanager

os.environ["DATABASE_URL"] = "sqlite:///./test_task_tracker.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-bytes"

import httpx2
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.core.tokens import create_api_token
from app.crud.pomodoro import create_session
from app.crud.tasks import get_task
from app.crud.users import get_user_by_username
from app.mcp_server.auth import FAILED_AUTH_LIMIT_PER_MINUTE, reset_mcp_limits
from app.models import Base
from app.models.pomodoro import PomodoroType
from app.schemas.pomodoro import PomodoroSessionCreate
from main import app

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
INIT_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "1"},
    },
}


def setup_function() -> None:
    reset_mcp_limits()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_module() -> None:
    reset_mcp_limits()
    Base.metadata.drop_all(bind=engine)


def register(client: TestClient, email: str, username: str) -> None:
    response = client.post(
        "/auth/register",
        data={"email": email, "username": username, "password": "secret123"},
        follow_redirects=False,
    )
    assert response.status_code == 303


def issue_token(username: str, scopes: list[str]) -> str:
    db = SessionLocal()
    try:
        user = get_user_by_username(db, username)
        assert user is not None
        _row, plaintext = create_api_token(db, user, "agent", scopes)
        return plaintext
    finally:
        db.close()


def user_id(username: str) -> int:
    db = SessionLocal()
    try:
        user = get_user_by_username(db, username)
        assert user is not None
        return user.id
    finally:
        db.close()


def tool_text(result) -> str:
    return "\n".join(getattr(block, "text", "") for block in (result.content or []))


@asynccontextmanager
async def http_client(token: str | None = None, cookie: str | None = None):
    headers = dict(MCP_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if cookie:
        headers["Cookie"] = f"access_token={cookie}"
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1",
            headers=headers,
        ) as client:
            yield client


@asynccontextmanager
async def mcp_session(token: str):
    async with http_client(token) as http:
        async with streamable_http_client("http://127.0.0.1/mcp", http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def test_tools_round_trip() -> None:
    with TestClient(app) as client:
        register(client, "fox@example.com", "fox")
        token = issue_token("fox", ["tasks:read", "tasks:write"])
        owner = user_id("fox")

    asyncio.run(_tools_round_trip(token, owner))


async def _tools_round_trip(token: str, owner: int) -> None:
    async with mcp_session(token) as session:
        listed_tools = await session.list_tools()
        by_name = {tool.name: tool for tool in listed_tools.tools}
        assert set(by_name) == {
            "list_tasks",
            "get_task",
            "create_task",
            "update_task",
            "move_task",
            "delete_task",
            "list_tags",
        }
        assert by_name["list_tasks"].annotations.read_only_hint is True
        assert by_name["get_task"].annotations.read_only_hint is True
        assert by_name["list_tags"].annotations.read_only_hint is True
        assert by_name["delete_task"].annotations.destructive_hint is True
        assert by_name["move_task"].annotations.idempotent_hint is True
        assert by_name["update_task"].annotations.idempotent_hint is True
        assert by_name["create_task"].input_schema["additionalProperties"] is False
        assert "Дедлайн ставить только для срочного" in (by_name["create_task"].description or "")

        created = await session.call_tool(
            "create_task",
            {
                "title": "Из MCP",
                "description": "описание",
                "priority": "high",
                "deadline": "2026-12-11T18:00:00",
                "tags": ["Работа", "работа"],
            },
        )
        assert created.is_error is False, tool_text(created)
        task = created.structured_content
        assert task["title"] == "Из MCP"
        assert task["tags"] == ["Работа"]
        assert task["user_id"] == owner
        assert "+03:00" in task["deadline"]
        assert "T18:00:00" in task["deadline"]
        task_id = task["id"]

        found = await session.call_tool("list_tasks", {"status": ["todo"], "q": "mcp", "tag": "работа"})
        assert found.is_error is False, tool_text(found)
        assert found.structured_content["total"] == 1
        assert found.structured_content["tasks"][0]["id"] == task_id

        plain = await session.call_tool("get_task", {"task_id": task_id})
        assert plain.is_error is False
        assert "pomodoro" not in plain.structured_content

        db = SessionLocal()
        try:
            create_session(
                db,
                owner,
                PomodoroSessionCreate(task_id=task_id, duration_minutes=25, completed=True),
            )
            create_session(
                db,
                owner,
                PomodoroSessionCreate(
                    task_id=task_id, session_type=PomodoroType.SHORT_BREAK, duration_minutes=5, completed=True
                ),
            )
            create_session(
                db,
                owner,
                PomodoroSessionCreate(task_id=task_id, duration_minutes=10, completed=False),
            )
        finally:
            db.close()

        detailed = await session.call_tool("get_task", {"task_id": task_id, "include_pomodoro": True})
        assert detailed.structured_content["pomodoro"] == {"sessions": 1, "minutes": 25}

        renamed = await session.call_tool(
            "update_task",
            {"task_id": task_id, "title": "Переименована", "add_tags": ["дом"]},
        )
        assert renamed.is_error is False, tool_text(renamed)
        assert renamed.structured_content["title"] == "Переименована"
        assert renamed.structured_content["tags"] == ["Работа", "дом"]
        assert renamed.structured_content["description"] == "описание"

        conflict = await session.call_tool(
            "update_task",
            {"task_id": task_id, "tags": ["только"], "remove_tags": ["дом"]},
        )
        assert conflict.is_error is True
        assert "tags" in tool_text(conflict)

        cleared = await session.call_tool("update_task", {"task_id": task_id, "deadline": None})
        assert cleared.is_error is False, tool_text(cleared)
        assert cleared.structured_content["deadline"] is None
        assert cleared.structured_content["tags"] == ["Работа", "дом"]

        moved = await session.call_tool(
            "move_task",
            {"task_id": task_id, "status": "in_progress", "position": 1},
        )
        assert moved.is_error is False, tool_text(moved)
        assert moved.structured_content["status"] == "in_progress"
        assert moved.structured_content["position"] == 1

        tags = await session.call_tool("list_tags", {})
        assert tags.is_error is False, tool_text(tags)
        assert {"tag": "Работа", "count": 1} in tags.structured_content["tags"]

        preview = await session.call_tool("delete_task", {"task_id": task_id})
        assert preview.is_error is False, tool_text(preview)
        assert preview.structured_content["deleted"] is False
        assert preview.structured_content["message"] == (
            "Подтвердите удаление: вызовите delete_task с confirm=true"
        )
        assert preview.structured_content["task"]["id"] == task_id
        db = SessionLocal()
        try:
            assert get_task(db, owner, task_id) is not None
        finally:
            db.close()

        removed = await session.call_tool("delete_task", {"task_id": task_id, "confirm": True})
        assert removed.structured_content["deleted"] is True
        assert removed.structured_content["task_id"] == task_id
        assert "task" not in removed.structured_content
        db = SessionLocal()
        try:
            assert get_task(db, owner, task_id) is None
        finally:
            db.close()

        missing = await session.call_tool("get_task", {"task_id": task_id})
        assert missing.is_error is True
        assert "не найдена" in tool_text(missing)

        extra = await session.call_tool("list_tasks", {"limit": 1, "unknown": True})
        assert extra.is_error is True


def test_read_token_cannot_write_and_write_token_cannot_read() -> None:
    with TestClient(app) as client:
        register(client, "fox@example.com", "fox")
        created = client.post("/api/tasks", json={"title": "Уже есть"})
        assert created.status_code == 201
        task_id = created.json()["id"]
        read_token = issue_token("fox", ["tasks:read"])
        write_token = issue_token("fox", ["tasks:write"])

    asyncio.run(_scope_checks(read_token, write_token, task_id))


async def _scope_checks(read_token: str, write_token: str, task_id: int) -> None:
    async with mcp_session(read_token) as session:
        listed = await session.call_tool("list_tasks", {})
        assert listed.is_error is False
        assert listed.structured_content["total"] == 1
        for name, arguments in (
            ("create_task", {"title": "нельзя"}),
            ("update_task", {"task_id": task_id, "title": "нельзя"}),
            ("move_task", {"task_id": task_id, "status": "done"}),
            ("delete_task", {"task_id": task_id, "confirm": True}),
        ):
            denied = await session.call_tool(name, arguments)
            assert denied.is_error is True, name
            assert "tasks:write" in tool_text(denied)
        still = await session.call_tool("get_task", {"task_id": task_id})
        assert still.structured_content["title"] == "Уже есть"

    async with mcp_session(write_token) as session:
        denied = await session.call_tool("list_tasks", {})
        assert denied.is_error is True
        assert "tasks:read" in tool_text(denied)


def test_token_cannot_see_another_users_task() -> None:
    with TestClient(app) as client:
        register(client, "fox@example.com", "fox")
        created = client.post("/api/tasks", json={"title": "Секрет"})
        task_id = created.json()["id"]
        register(client, "other@example.com", "other")
        token = issue_token("other", ["tasks:read", "tasks:write"])

    asyncio.run(_isolation(token, task_id))


async def _isolation(token: str, task_id: int) -> None:
    async with mcp_session(token) as session:
        listed = await session.call_tool("list_tasks", {})
        assert listed.structured_content["total"] == 0
        missing = await session.call_tool("get_task", {"task_id": task_id})
        assert missing.is_error is True
        assert "не найдена" in tool_text(missing)
        removed = await session.call_tool("delete_task", {"task_id": task_id, "confirm": True})
        assert removed.is_error is True


def test_mcp_rejects_missing_token_and_cookie() -> None:
    with TestClient(app) as client:
        register(client, "fox@example.com", "fox")
        cookie = client.cookies.get("access_token")
        token = issue_token("fox", ["tasks:read"])

    asyncio.run(_auth_http(cookie, token))


async def _auth_http(cookie: str, token: str) -> None:
    async with http_client() as http:
        missing = await http.post("/mcp", json=INIT_BODY)
        assert missing.status_code == 401
        assert missing.headers["www-authenticate"] == "Bearer"
        assert missing.json()["detail"] == "Not authenticated"

    async with http_client(cookie=cookie) as http:
        cookie_only = await http.post("/mcp", json=INIT_BODY)
        assert cookie_only.status_code == 401

    async with http_client(token) as http:
        accepted = await http.post("/mcp", json=INIT_BODY)
        assert accepted.status_code == 200
        assert accepted.is_redirect is False
        assert accepted.json()["result"]["serverInfo"]["name"] == "pomodoro-task"


def test_mcp_route_does_not_capture_other_paths() -> None:
    with TestClient(app) as client:
        for path in ("/api/nonexistent", "/nonexistent"):
            response = client.get(path)
            assert response.status_code == 404
            assert response.json() == {"detail": "Not Found"}


def test_rate_limit_and_failed_auth(monkeypatch) -> None:
    monkeypatch.setattr(settings, "mcp_rate_limit_per_minute", 2)
    with TestClient(app) as client:
        register(client, "fox@example.com", "fox")
        token = issue_token("fox", ["tasks:read"])

    asyncio.run(_limits(token))


async def _limits(token: str) -> None:
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    async with http_client(token) as http:
        statuses = [(await http.post("/mcp", json=body)).status_code for _ in range(3)]
        assert statuses[:2] == [200, 200]
        blocked = await http.post("/mcp", json=body)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        assert blocked.json()["detail"] == "Rate limit exceeded"

    reset_mcp_limits()
    async with http_client(token="ptk_not-a-real-token") as http:
        for _ in range(FAILED_AUTH_LIMIT_PER_MINUTE):
            failed = await http.post("/mcp", json=body)
            assert failed.status_code == 401
        locked = await http.post("/mcp", json=body)
        assert locked.status_code == 429
        assert locked.headers["retry-after"]
        assert locked.json()["detail"] == "Too many failed authentication attempts"
