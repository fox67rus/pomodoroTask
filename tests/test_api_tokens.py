import logging
import os
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL"] = "sqlite:///./test_task_tracker.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-bytes"

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.cli import main
from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.core.tokens import TOKEN_PREFIX, create_api_token, hash_token, revoke_api_token
from app.crud.users import get_user_by_username
from app.models import Base
from app.models.api_token import ApiToken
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


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def issue_token(
    username: str,
    scopes: list[str],
    *,
    name: str = "agent",
    expires_at: datetime | None = None,
) -> str:
    db = SessionLocal()
    try:
        user = get_user_by_username(db, username)
        assert user is not None
        _row, plaintext = create_api_token(db, user, name, scopes, expires_at=expires_at)
        return plaintext
    finally:
        db.close()


def stored_token(plaintext: str) -> ApiToken:
    db = SessionLocal()
    try:
        row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(plaintext)))
        assert row is not None
        db.expunge(row)
        return row
    finally:
        db.close()


def test_requests_without_credentials_are_rejected() -> None:
    with TestClient(app) as client:
        assert client.get("/api/tasks").status_code == 401
        assert client.get("/api/tasks").json()["detail"] == "Not authenticated"
        assert client.post("/api/tasks", json={"title": "Nope"}).status_code == 401
        assert client.get("/api/tasks/1").status_code == 401
        assert client.patch("/api/tasks/1", json={"title": "Nope"}).status_code == 401
        assert client.delete("/api/tasks/1").status_code == 401
        assert client.get("/pomodoro/api/sessions").status_code == 401


def test_valid_bearer_token_can_read_and_write() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        token = issue_token("fox", ["tasks:read", "tasks:write"])
        client.cookies.clear()
        headers = bearer(token)

        created = client.post("/api/tasks", json={"title": "From token"}, headers=headers)
        assert created.status_code == 201
        task_id = created.json()["id"]

        listing = client.get("/api/tasks", headers=headers)
        assert listing.status_code == 200
        assert [item["title"] for item in listing.json()] == ["From token"]
        assert client.get(f"/api/tasks/{task_id}", headers=headers).status_code == 200

        sessions = client.get("/pomodoro/api/sessions", headers=headers)
        assert sessions.status_code == 200
        assert sessions.json() == []


def test_invalid_bearer_does_not_fall_back_to_cookie() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        task_id = client.post("/api/tasks", json={"title": "Cookie task"}).json()["id"]
        malformed = [
            "Bearer ptk_missing",
            "Bearer not-a-personal-token",
            "Basic ptk_abc",
        ]
        for header in malformed:
            response = client.get(f"/api/tasks/{task_id}", headers={"Authorization": header})
            assert response.status_code == 401
            assert response.json()["detail"] == "Not authenticated"
        assert client.get(f"/api/tasks/{task_id}").status_code == 200


def test_revoked_and_expired_tokens_are_rejected() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        task_id = client.post("/api/tasks", json={"title": "Still here"}).json()["id"]
        expired = issue_token(
            "fox",
            ["tasks:read"],
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        revoked = issue_token("fox", ["tasks:read"])
        db = SessionLocal()
        try:
            row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(revoked)))
            assert row is not None
            revoke_api_token(db, row)
        finally:
            db.close()

        assert client.get("/api/tasks", headers=bearer(expired)).status_code == 401
        assert client.get("/api/tasks", headers=bearer(revoked)).status_code == 401
        assert client.get(f"/api/tasks/{task_id}").status_code == 200


def test_read_scope_cannot_modify_and_write_scope_cannot_read() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        task_id = client.post("/api/tasks", json={"title": "Original"}).json()["id"]
        read_token = issue_token("fox", ["tasks:read"], name="read")
        write_token = issue_token("fox", ["tasks:write"], name="write")
        client.cookies.clear()

        read_headers = bearer(read_token)
        assert client.get("/api/tasks", headers=read_headers).status_code == 200
        assert client.get(f"/api/tasks/{task_id}", headers=read_headers).status_code == 200
        assert client.get("/pomodoro/api/sessions", headers=read_headers).status_code == 200
        assert client.post("/api/tasks", json={"title": "Blocked"}, headers=read_headers).status_code == 403
        patched = client.patch(f"/api/tasks/{task_id}", json={"title": "Changed"}, headers=read_headers)
        assert patched.status_code == 403
        assert patched.json()["detail"] == "Insufficient scope"
        assert client.delete(f"/api/tasks/{task_id}", headers=read_headers).status_code == 403
        assert client.get(f"/api/tasks/{task_id}", headers=read_headers).json()["title"] == "Original"

        write_headers = bearer(write_token)
        assert client.get("/api/tasks", headers=write_headers).status_code == 403
        created = client.post("/api/tasks", json={"title": "Written"}, headers=write_headers)
        assert created.status_code == 201
        assert client.get("/api/tasks", headers=read_headers).json()[-1]["title"] == "Written"


def test_token_cannot_access_another_users_tasks() -> None:
    with TestClient(app) as client:
        register_and_login(client, email="ann@example.com", username="ann")
        task_id = client.post("/api/tasks", json={"title": "Secret"}).json()["id"]
        client.cookies.clear()
        register_and_login(client, email="bob@example.com", username="bob")
        bob_token = issue_token("bob", ["tasks:read", "tasks:write"])
        client.cookies.clear()
        headers = bearer(bob_token)

        assert client.get(f"/api/tasks/{task_id}", headers=headers).status_code == 404
        assert client.patch(f"/api/tasks/{task_id}", json={"title": "Stolen"}, headers=headers).status_code == 404
        assert client.delete(f"/api/tasks/{task_id}", headers=headers).status_code == 404
        assert client.get("/api/tasks", headers=headers).json() == []

        ann_token = issue_token("ann", ["tasks:read"])
        own = client.get(f"/api/tasks/{task_id}", headers=bearer(ann_token))
        assert own.status_code == 200
        assert own.json()["title"] == "Secret"


def test_bearer_takes_priority_over_cookie() -> None:
    with TestClient(app) as client:
        register_and_login(client, email="ann@example.com", username="ann")
        task_id = client.post("/api/tasks", json={"title": "Ann task"}).json()["id"]
        ann_token = issue_token("ann", ["tasks:read"])
        client.cookies.clear()
        register_and_login(client, email="bob@example.com", username="bob")

        as_ann = client.get(f"/api/tasks/{task_id}", headers=bearer(ann_token))
        assert as_ann.status_code == 200
        assert as_ann.json()["title"] == "Ann task"
        assert client.get(f"/api/tasks/{task_id}").status_code == 404


def test_token_is_stored_only_as_hash() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        plaintext = issue_token("fox", ["tasks:read"], name="stored")
        row = stored_token(plaintext)
        assert row.token_hash == hash_token(plaintext)
        assert len(row.token_hash) == 64
        assert row.token_prefix == plaintext[len(TOKEN_PREFIX) :][:8]
        assert plaintext not in row.token_hash
        assert plaintext not in row.token_prefix
        assert plaintext not in row.name
        assert "ptk_" not in row.token_hash


def test_last_used_at_updates_at_most_once_per_minute() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        token = issue_token("fox", ["tasks:read"])
        client.cookies.clear()
        headers = bearer(token)

        assert client.get("/api/tasks", headers=headers).status_code == 200
        assert stored_token(token).last_used_at is not None

        recent = datetime.now(timezone.utc) - timedelta(seconds=30)
        db = SessionLocal()
        try:
            row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
            assert row is not None
            row.last_used_at = recent
            db.commit()
        finally:
            db.close()

        assert client.get("/api/tasks", headers=headers).status_code == 200
        kept = stored_token(token).last_used_at
        assert kept is not None
        kept_utc = kept if kept.tzinfo else kept.replace(tzinfo=timezone.utc)
        assert abs((kept_utc - recent).total_seconds()) < 2

        stale = datetime.now(timezone.utc) - timedelta(minutes=2)
        db = SessionLocal()
        try:
            row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
            assert row is not None
            row.last_used_at = stale
            db.commit()
        finally:
            db.close()

        assert client.get("/api/tasks", headers=headers).status_code == 200
        refreshed = stored_token(token).last_used_at
        assert refreshed is not None
        refreshed_utc = refreshed if refreshed.tzinfo else refreshed.replace(tzinfo=timezone.utc)
        assert refreshed_utc - stale > timedelta(minutes=1)


def test_plaintext_token_is_not_written_to_logs() -> None:
    with TestClient(app) as client:
        register_and_login(client)
        token = issue_token("fox", ["tasks:read"])
        client.cookies.clear()
        records: list[str] = []

        class Collect(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(self.format(record))

        handler = Collect(level=logging.DEBUG)
        watched = (
            logging.getLogger(),
            logging.getLogger("app"),
            logging.getLogger("sqlalchemy.engine"),
        )
        previous_levels = [logger.level for logger in watched]
        for logger in watched:
            logger.setLevel(logging.DEBUG)
            logger.addHandler(handler)
        try:
            response = client.get("/api/tasks", headers=bearer(token))
            assert response.status_code == 200
        finally:
            for logger, level in zip(watched, previous_levels, strict=True):
                logger.removeHandler(handler)
                logger.setLevel(level)

        assert token not in "\n".join(records)


def test_cli_create_list_revoke(capsys) -> None:
    with TestClient(app) as client:
        register_and_login(client)
        code = main(
            [
                "tokens",
                "create",
                "--user",
                "fox",
                "--name",
                "Главный",
                "--scope",
                "tasks:read",
                "--scope",
                "tasks:write",
                "--expires-days",
                "90",
            ]
        )
        created = capsys.readouterr()
        assert code == 0
        token = created.out.strip()
        assert token.startswith(TOKEN_PREFIX)
        assert created.out.count(token) == 1
        assert token not in created.err

        row = stored_token(token)
        assert row.name == "Главный"
        assert row.scopes == ["tasks:read", "tasks:write"]
        assert row.expires_at is not None
        expires_at = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
        assert expires_at > datetime.now(timezone.utc) + timedelta(days=89)

        assert main(["tokens", "list", "--user", "fox"]) == 0
        listed = capsys.readouterr().out
        assert "Главный" in listed
        assert f"prefix={row.token_prefix}" in listed
        assert token not in listed
        assert row.token_hash not in listed

        client.cookies.clear()
        assert client.get("/api/tasks", headers=bearer(token)).status_code == 200

        assert main(["tokens", "revoke", "--id", str(row.id)]) == 0
        assert capsys.readouterr().out.strip() == f"revoked {row.id}"
        assert client.get("/api/tasks", headers=bearer(token)).status_code == 401
        assert main(["tokens", "revoke", "--id", str(row.id)]) == 1
        assert main(["tokens", "revoke", "--id", "999"]) == 1

        missing = main(["tokens", "create", "--user", "missing", "--name", "x", "--scope", "tasks:read"])
        missing_out = capsys.readouterr()
        assert missing == 1
        assert TOKEN_PREFIX not in missing_out.out

        unknown_scope = main(["tokens", "create", "--user", "fox", "--name", "x", "--scope", "admin"])
        unknown_out = capsys.readouterr()
        assert unknown_scope == 1
        assert TOKEN_PREFIX not in unknown_out.out
        assert "Unknown scope" in unknown_out.err


def test_cli_rejects_demo_usernames(monkeypatch, capsys) -> None:
    monkeypatch.setattr(settings, "demo_usernames", "Guest,Fox")
    with TestClient(app) as client:
        register_and_login(client)
        code = main(["tokens", "create", "--user", "fox", "--name", "demo", "--scope", "tasks:read"])
        captured = capsys.readouterr()
        assert code == 1
        assert "Token issuance is disabled for this user" in captured.err
        assert TOKEN_PREFIX not in captured.out

        db = SessionLocal()
        try:
            count = db.scalar(select(func.count()).select_from(ApiToken))
            assert count == 0
        finally:
            db.close()
