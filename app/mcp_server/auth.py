import json
import threading
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass

import anyio

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.tokens import authenticate_bearer, hash_token

FAILED_AUTH_LIMIT_PER_MINUTE = 10
_WINDOW_SECONDS = 60.0

Scope = dict
Receive = Callable[[], Awaitable[dict]]
Send = Callable[[dict], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(frozen=True)
class McpActor:
    user_id: int
    scopes: frozenset[str]


_actor: ContextVar[McpActor | None] = ContextVar("mcp_actor", default=None)


def current_actor() -> McpActor | None:
    return _actor.get()


class SlidingWindow:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int) -> int | None:
        """Record one hit. Return Retry-After seconds when the window is full."""
        now = time.monotonic()
        with self._lock:
            self._sweep(now)
            hits = self._live(key, now)
            if len(hits) >= limit:
                return _retry_after(hits, now)
            hits.append(now)
            self._hits[key] = hits
            return None

    def blocked(self, key: str, limit: int) -> int | None:
        """Return Retry-After when the key is already at the limit. Does not record."""
        now = time.monotonic()
        with self._lock:
            hits = self._live(key, now)
            if len(hits) >= limit:
                return _retry_after(hits, now)
            return None

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._live(key, now)
            hits.append(now)
            self._hits[key] = hits

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def _live(self, key: str, now: float) -> list[float]:
        hits = [stamp for stamp in self._hits.get(key, []) if now - stamp < _WINDOW_SECONDS]
        if hits:
            self._hits[key] = hits
        else:
            self._hits.pop(key, None)
        return hits

    def _sweep(self, now: float) -> None:
        if len(self._hits) <= 1024:
            return
        stale: list[str] = []
        for key, stamps in list(self._hits.items()):
            live = [stamp for stamp in stamps if now - stamp < _WINDOW_SECONDS]
            if live:
                self._hits[key] = live
            else:
                stale.append(key)
        for key in stale:
            self._hits.pop(key, None)


def _retry_after(hits: list[float], now: float) -> int:
    return max(1, int(_WINDOW_SECONDS - (now - hits[0])) + 1)


_token_windows = SlidingWindow()
_failure_windows = SlidingWindow()


def reset_mcp_limits() -> None:
    _token_windows.reset()
    _failure_windows.reset()


async def send_json(
    send: Send,
    status_code: int,
    detail: str,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"detail": detail}).encode()
    response_headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        *(headers or []),
    ]
    await send({"type": "http.response.start", "status": status_code, "headers": response_headers})
    await send({"type": "http.response.body", "body": body})


def _bearer_token(scope: Scope) -> str | None:
    for key, value in scope.get("headers") or []:
        if key.lower() == b"authorization":
            header = value.decode("latin-1").strip()
            scheme, _, token = header.partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
            return None
    return None


def _client_ip(scope: Scope) -> str:
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "unknown"


class McpAuthMiddleware:
    """Bearer PAT in front of /mcp. The actor is stored in a context var for tools."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("path") not in {"/mcp", "/mcp/"}:
            await self.app(scope, receive, send)
            return

        ip = _client_ip(scope)
        retry_after = _failure_windows.blocked(ip, FAILED_AUTH_LIMIT_PER_MINUTE)
        if retry_after is not None:
            await _too_many(send, retry_after, "Too many failed authentication attempts")
            return

        token = _bearer_token(scope)
        if token is None:
            await _reject_auth(send, ip)
            return

        actor = await anyio.to_thread.run_sync(_load_actor, token)
        if actor is None:
            await _reject_auth(send, ip)
            return

        retry_after = _token_windows.allow(hash_token(token), settings.mcp_rate_limit_per_minute)
        if retry_after is not None:
            await _too_many(send, retry_after, "Rate limit exceeded")
            return

        context_token = _actor.set(actor)
        try:
            await self.app(scope, receive, send)
        finally:
            _actor.reset(context_token)


def _load_actor(token: str) -> McpActor | None:
    db = SessionLocal()
    try:
        found = authenticate_bearer(db, token)
        return None if found is None else McpActor(user_id=found[0].id, scopes=found[1])
    finally:
        db.close()


async def _reject_auth(send: Send, ip: str) -> None:
    _failure_windows.record(ip)
    await send_json(send, 401, "Not authenticated", [(b"www-authenticate", b"Bearer")])


async def _too_many(send: Send, retry_after: int, detail: str) -> None:
    await send_json(send, 429, detail, [(b"retry-after", str(retry_after).encode())])
