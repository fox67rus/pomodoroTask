import os
from datetime import datetime, timezone

os.environ["DATABASE_URL"] = "sqlite:///./test_task_tracker.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-bytes"

from fastapi.testclient import TestClient

from app.core.db import SessionLocal, engine
from app.core.timeutils import assume_utc
from app.core.tokens import create_api_token
from app.crud.tasks import dashboard_stats
from app.crud.users import get_user_by_username
from app.models import Base
from app.models.task import Task
from main import app


def setup_function() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_module() -> None:
    Base.metadata.drop_all(bind=engine)


def register_and_login(client: TestClient, email: str = "fox@example.com", username: str = "fox") -> None:
    response = client.post(
        "/auth/register",
        data={"email": email, "username": username, "password": "secret123"},
        follow_redirects=False,
    )
    assert response.status_code == 303


def create_task(client: TestClient, **overrides: object) -> dict:
    payload: dict[str, object] = {
        "title": "Task",
        "description": None,
        "status": "todo",
        "priority": "medium",
        "deadline": None,
        "tags": [],
    }
    payload.update(overrides)
    response = client.post("/api/tasks", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def issue_token(username: str, scopes: list[str]) -> str:
    db = SessionLocal()
    try:
        user = get_user_by_username(db, username)
        assert user is not None
        _row, plaintext = create_api_token(db, user, "agent", scopes)
        return plaintext
    finally:
        db.close()


def test_filters_pagination_and_overdue_rule() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        create_task(
            client,
            title="Купить молоко",
            description="магазин",
            status="todo",
            priority="low",
            deadline="2020-01-01T12:00:00",
            tags=["Работа"],
        )
        create_task(
            client,
            title="Отчёт",
            status="in_progress",
            priority="medium",
            deadline="2027-06-01T12:00:00",
            tags=["работа"],
        )
        create_task(
            client,
            title="Готово",
            description="молоко в архиве",
            status="done",
            priority="high",
            deadline="2020-01-02T12:00:00",
            tags=["ai"],
        )
        create_task(client, title="Без срока", status="todo", priority="medium")

        def titles(url: str) -> list[str]:
            response = client.get(url)
            assert response.status_code == 200, response.text
            return [item["title"] for item in response.json()]

        assert set(titles("/api/tasks?status=todo")) == {"Купить молоко", "Без срока"}
        assert set(titles("/api/tasks?status=todo&status=in_progress")) == {"Купить молоко", "Отчёт", "Без срока"}
        assert set(titles("/api/tasks?tag=РАБОТА")) == {"Купить молоко", "Отчёт"}
        assert titles("/api/tasks?priority=high") == ["Готово"]
        assert set(titles("/api/tasks?deadline_before=2020-06-01T00:00:00")) == {"Купить молоко", "Готово"}
        assert titles("/api/tasks?deadline_after=2027-01-01T00:00:00") == ["Отчёт"]
        assert titles("/api/tasks?overdue=true") == ["Купить молоко"]
        assert set(titles("/api/tasks?overdue=false")) == {"Отчёт", "Готово", "Без срока"}
        assert titles("/api/tasks?has_deadline=false") == ["Без срока"]
        assert set(titles("/api/tasks?has_deadline=true")) == {"Купить молоко", "Отчёт", "Готово"}
        assert set(titles("/api/tasks?q=МОЛОКО")) == {"Купить молоко", "Готово"}
        assert titles("/api/tasks?q=отчёт") == ["Отчёт"]

        page = client.get("/api/tasks?status=todo&limit=1&offset=1")
        assert page.status_code == 200
        assert page.headers["X-Total-Count"] == "2"
        assert len(page.json()) == 1
        assert client.get("/api/tasks?limit=0").status_code == 422
        assert client.get("/api/tasks?limit=201").status_code == 422

        db = SessionLocal()
        try:
            user = get_user_by_username(db, "fox")
            assert user is not None
            assert dashboard_stats(db, user.id) == {"done": 1, "overdue": 1}
        finally:
            db.close()

        client.cookies.clear()
        register_and_login(client, email="other@example.com", username="other")
        assert client.get("/api/tasks").json() == []
        assert client.get("/api/tags").json() == []


def test_deadline_bounds_are_inclusive() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        create_task(client, title="Ровно", deadline="2026-05-01T15:00:00")
        assert [item["title"] for item in client.get("/api/tasks?deadline_before=2026-05-01T15:00:00").json()] == [
            "Ровно"
        ]
        assert [item["title"] for item in client.get("/api/tasks?deadline_after=2026-05-01T15:00:00").json()] == [
            "Ровно"
        ]
        assert client.get("/api/tasks?deadline_before=2026-05-01T14:59:00").json() == []
        assert client.get("/api/tasks?deadline_after=2026-05-01T15:01:00").json() == []


def test_move_with_and_without_position() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        anchor = create_task(client, title="Уже в done", status="done")
        mover = create_task(client, title="Перенос")
        moved = client.post(f"/api/tasks/{mover['id']}/move", json={"status": "done", "position": None})
        assert moved.status_code == 200, moved.text
        assert moved.json()["status"] == "done"
        assert moved.json()["position"] == anchor["position"] + 1

        placed = client.post(f"/api/tasks/{mover['id']}/move", json={"status": "done", "position": 1})
        assert placed.status_code == 200
        assert placed.json()["position"] == 1

        omitted = client.post(f"/api/tasks/{anchor['id']}/move", json={"status": "todo"})
        assert omitted.status_code == 200
        assert omitted.json()["status"] == "todo"
        assert omitted.json()["position"] == 1

        rejected = client.post(f"/api/tasks/{mover['id']}/move", json={"status": "done", "position": 0})
        assert rejected.status_code == 422


def test_patch_moves_to_end_only_when_column_changes() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        first = create_task(client, title="Первая", status="in_progress")
        second = create_task(client, title="Вторая", status="todo")
        same = client.patch(f"/api/tasks/{second['id']}", json={"status": "todo", "title": "Вторая"})
        assert same.status_code == 200
        assert same.json()["position"] == second["position"]

        changed = client.patch(f"/api/tasks/{second['id']}", json={"status": "in_progress"})
        assert changed.status_code == 200
        assert changed.json()["status"] == "in_progress"
        assert changed.json()["position"] == first["position"] + 1


def test_tags_keep_spelling_and_merge_case() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        created = create_task(client, title="Одна", tags=[" Работа ", "работа", "AI", ""])
        assert created["tags"] == ["Работа", "AI"]
        create_task(client, title="Другая", tags=["работа", "ai"])

        listed = client.get("/api/tags")
        assert listed.status_code == 200
        assert listed.json() == [
            {"tag": "AI", "count": 2},
            {"tag": "Работа", "count": 2},
        ]

        client.cookies.clear()
        register_and_login(client, email="ann@example.com", username="ann")
        create_task(client, title="Чужая", tags=["секрет"])
        assert client.get("/api/tags").json() == [{"tag": "секрет", "count": 1}]


def test_patch_null_rules_and_delete_requires_confirm() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        task = create_task(client, title="Живая", description="текст", deadline="2026-12-11T18:00:00", tags=["дом"])

        cleared = client.patch(f"/api/tasks/{task['id']}", json={"deadline": None, "description": None})
        assert cleared.status_code == 200
        assert cleared.json()["deadline"] is None
        assert cleared.json()["description"] is None
        assert cleared.json()["title"] == "Живая"

        for field in ("title", "priority", "status", "tags"):
            rejected = client.patch(f"/api/tasks/{task['id']}", json={field: None})
            assert rejected.status_code == 422, field
        assert client.get(f"/api/tasks/{task['id']}").json()["title"] == "Живая"

        denied = client.delete(f"/api/tasks/{task['id']}")
        assert denied.status_code == 422
        assert client.get(f"/api/tasks/{task['id']}").status_code == 200

        deleted = client.delete(f"/api/tasks/{task['id']}?confirm=true")
        assert deleted.status_code == 204
        assert client.get(f"/api/tasks/{task['id']}").status_code == 404


def test_naive_deadline_is_moscow_and_rendered_in_moscow() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        created = create_task(client, title="К врачу", deadline="2026-12-11T18:00:00")
        assert created["deadline"] == "2026-12-11T18:00:00+03:00"
        assert created["created_at"].endswith("+03:00")
        assert created["updated_at"].endswith("+03:00")

        aware = create_task(client, title="UTC", deadline="2026-12-11T15:00:00Z")
        assert aware["deadline"] == "2026-12-11T18:00:00+03:00"

        db = SessionLocal()
        try:
            stored = db.get(Task, created["id"])
            assert stored is not None
            assert assume_utc(stored.deadline) == datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
        finally:
            db.close()

        edit = client.get(f"/tasks/{created['id']}/edit")
        assert edit.status_code == 200
        assert 'value="2026-12-11T18:00"' in edit.text
        kanban = client.get("/kanban")
        assert kanban.status_code == 200
        assert "до 11.12.2026 18:00" in kanban.text


def test_read_token_can_list_but_not_move_or_delete() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        task = create_task(client, title="Только чтение", tags=["дом"])
        token = issue_token("fox", ["tasks:read"])
        headers = {"Authorization": f"Bearer {token}"}
        client.cookies.clear()

        assert client.get("/api/tasks?tag=дом", headers=headers).status_code == 200
        assert client.get("/api/tags", headers=headers).status_code == 200
        assert client.post(f"/api/tasks/{task['id']}/move", json={"status": "done"}, headers=headers).status_code == 403
        assert client.delete(f"/api/tasks/{task['id']}?confirm=true", headers=headers).status_code == 403
        assert client.get(f"/api/tasks/{task['id']}", headers=headers).json()["title"] == "Только чтение"
