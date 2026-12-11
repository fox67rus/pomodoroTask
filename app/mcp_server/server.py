from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.mcp_server.auth import McpAuthMiddleware, send_json
from app.mcp_server.tools import register_tools

mcp = MCPServer(
    "pomodoro-task",
    instructions=(
        "Доступ только к задачам владельца токена. "
        "Статусы: todo, in_progress, done. Приоритеты: low, medium, high. "
        "Даты — ISO 8601, время обязательно; без пояса это Europe/Moscow. "
        "Дедлайн ставить только для срочного."
    ),
)
register_tools(mcp)


class McpProxy:
    """Forwards to the MCP ASGI app created for the current process lifespan."""

    def __init__(self) -> None:
        self.app: ASGIApp | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        app = self.app
        if scope.get("type") != "http":
            if app is not None:
                await app(scope, receive, send)
            return
        if app is None:
            await send_json(send, 503, "MCP is not ready")
            return
        await app(scope, receive, send)


mcp_proxy = McpProxy()


def mount_mcp(app: FastAPI) -> None:
    # A single route keeps the path /mcp inside the MCP app. app.mount("/mcp")
    # would redirect POST /mcp to /mcp/, and app.mount("/") would take over
    # every unknown path and answer 404 as plain text instead of JSON.
    app.router.add_route("/mcp", mcp_proxy, include_in_schema=False)


def _transport_security() -> TransportSecuritySettings:
    hosts: list[str] = []
    origins: list[str] = []
    for raw in settings.mcp_allowed_hosts.split(","):
        host = raw.strip()
        if not host:
            continue
        hosts.append(host)
        if not host.endswith(":*"):
            hosts.append(f"{host}:*")
        bare = host[:-2] if host.endswith(":*") else host
        for scheme in ("http", "https"):
            origins.append(f"{scheme}://{bare}")
            origins.append(f"{scheme}://{bare}:*")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )


@asynccontextmanager
async def _noop_lifespan(_app: object) -> AsyncIterator[None]:
    yield


def _build_secured_app() -> McpAuthMiddleware:
    starlette_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=_transport_security(),
    )
    # The parent lifespan owns session_manager.run(). The mounted app must not
    # start the same manager a second time.
    starlette_app.router.lifespan_context = _noop_lifespan
    return McpAuthMiddleware(starlette_app)


@asynccontextmanager
async def mcp_lifespan() -> AsyncIterator[None]:
    # run() can be entered only once. Rebuild the app on every FastAPI lifespan
    # so tests can start the process more than once.
    secured = _build_secured_app()
    mcp_proxy.app = secured
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        mcp_proxy.app = None
