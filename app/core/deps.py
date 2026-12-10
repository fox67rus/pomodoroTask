from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import decode_access_token
from app.core.tokens import SCOPE_TASKS_READ, SCOPE_TASKS_WRITE, TOKEN_PREFIX, authenticate_bearer
from app.crud.users import get_user
from app.models.user import User


DbSession = Annotated[Session, Depends(get_db)]
BROWSER_SCOPES = frozenset({SCOPE_TASKS_READ, SCOPE_TASKS_WRITE})


@dataclass
class ApiPrincipal:
    user: User
    scopes: frozenset[str]


def _user_from_access_cookie(db: Session, access_token: str | None) -> User | None:
    if not access_token:
        return None
    payload = decode_access_token(access_token)
    if not payload or "sub" not in payload:
        return None
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        return None
    return get_user(db, user_id)


def get_current_user_optional(
    db: DbSession,
    access_token: Annotated[str | None, Cookie()] = None,
) -> User | None:
    return _user_from_access_cookie(db, access_token)


def get_current_user(user: Annotated[User | None, Depends(get_current_user_optional)]) -> User:
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return user


def _bearer_token(authorization: str) -> str | None:
    scheme, _, rest = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = rest.strip()
    if not token or any(char.isspace() for char in token):
        return None
    if not token.startswith(TOKEN_PREFIX):
        return None
    return token


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")


def get_api_user(
    db: DbSession,
    authorization: Annotated[str | None, Header()] = None,
    access_token: Annotated[str | None, Cookie()] = None,
) -> ApiPrincipal:
    if authorization is not None:
        token = _bearer_token(authorization)
        if token is None:
            raise _unauthorized()
        verified = authenticate_bearer(db, token)
        if verified is None:
            raise _unauthorized()
        user, scopes = verified
        return ApiPrincipal(user=user, scopes=scopes)
    user = _user_from_access_cookie(db, access_token)
    if user is None:
        raise _unauthorized()
    return ApiPrincipal(user=user, scopes=BROWSER_SCOPES)


def require_scope(scope: str):
    def dependency(principal: Annotated[ApiPrincipal, Depends(get_api_user)]) -> ApiPrincipal:
        if scope not in principal.scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient scope")
        return principal

    return dependency
