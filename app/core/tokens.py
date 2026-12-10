import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import is_demo_username
from app.models.api_token import ApiToken
from app.models.user import User

TOKEN_PREFIX = "ptk_"
PREFIX_LENGTH = 8
SCOPE_TASKS_READ = "tasks:read"
SCOPE_TASKS_WRITE = "tasks:write"
ALLOWED_SCOPES = frozenset({SCOPE_TASKS_READ, SCOPE_TASKS_WRITE})
LAST_USED_MIN_INTERVAL = timedelta(minutes=1)


class TokenIssueError(Exception):
    pass


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_prefix(token: str) -> str:
    body = token[len(TOKEN_PREFIX) :] if token.startswith(TOKEN_PREFIX) else token
    return body[:PREFIX_LENGTH]


def ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def create_api_token(
    db: Session,
    user: User,
    name: str,
    scopes: list[str],
    expires_at: datetime | None = None,
) -> tuple[ApiToken, str]:
    if is_demo_username(user.username):
        raise TokenIssueError("Token issuance is disabled for this user")
    cleaned_name = name.strip()
    if not cleaned_name:
        raise TokenIssueError("Token name is required")
    if len(cleaned_name) > 100:
        raise TokenIssueError("Token name must be at most 100 characters")
    normalized: list[str] = []
    for scope in scopes:
        if scope not in ALLOWED_SCOPES:
            raise TokenIssueError(f"Unknown scope: {scope}")
        if scope not in normalized:
            normalized.append(scope)
    if not normalized:
        raise TokenIssueError("At least one scope is required")

    plaintext = generate_token()
    row = ApiToken(
        user_id=user.id,
        name=cleaned_name,
        token_prefix=token_prefix(plaintext),
        token_hash=hash_token(plaintext),
        scopes=normalized,
        expires_at=ensure_utc(expires_at),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, plaintext


def authenticate_bearer(db: Session, token: str) -> tuple[User, frozenset[str]] | None:
    if not token.startswith(TOKEN_PREFIX):
        return None
    row = db.scalar(
        select(ApiToken)
        .options(joinedload(ApiToken.owner))
        .where(ApiToken.token_hash == hash_token(token))
    )
    if row is None or row.owner is None:
        return None
    if ensure_utc(row.revoked_at) is not None:
        return None
    expires_at = ensure_utc(row.expires_at)
    if expires_at is not None and expires_at <= datetime.now(timezone.utc):
        return None
    raw_scopes = row.scopes if isinstance(row.scopes, list) else []
    scopes = frozenset(scope for scope in raw_scopes if isinstance(scope, str))
    user = row.owner
    _mark_token_used(db, row)
    return user, scopes


def _mark_token_used(db: Session, token: ApiToken) -> None:
    now = datetime.now(timezone.utc)
    last_used = ensure_utc(token.last_used_at)
    if last_used is not None and now - last_used < LAST_USED_MIN_INTERVAL:
        return
    token.last_used_at = now
    db.commit()


def list_user_tokens(db: Session, user: User) -> list[ApiToken]:
    return list(db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id)))


def revoke_api_token(db: Session, token: ApiToken) -> ApiToken:
    if token.revoked_at is None:
        token.revoked_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(token)
    return token
