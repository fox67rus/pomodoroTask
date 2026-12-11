import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.core.db import engine
from app.core.timeutils import to_local
from app.mcp_server.server import mcp_lifespan, mount_mcp
from app.routers import auth, dashboard, pomodoro, tasks

logger = logging.getLogger(__name__)


def _local_datetime(value: datetime | None, fmt: str = "%d.%m.%Y %H:%M") -> str:
    if not value:
        return ""
    return to_local(value).strftime(fmt)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    attempts = 30
    delay_sec = 1.0
    for attempt in range(1, attempts + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            break
        except OperationalError as exc:
            if attempt == attempts:
                logger.exception("Database unavailable after %s attempts", attempts)
                raise
            logger.warning(
                "Database not ready (attempt %s/%s): %s",
                attempt,
                attempts,
                exc,
            )
            await asyncio.sleep(delay_sec)
    if settings.mcp_enabled:
        async with mcp_lifespan():
            yield
    else:
        yield


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    templates = Jinja2Templates(directory="app/templates")
    templates.env.filters["local_datetime"] = _local_datetime
    app.state.templates = templates

    app.mount("/static", StaticFiles(directory="app/static"), name="static")
    app.include_router(dashboard.router)
    app.include_router(auth.router)
    app.include_router(tasks.router)
    app.include_router(pomodoro.router)
    if settings.mcp_enabled:
        mount_mcp(app)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api"):
            from fastapi.exception_handlers import request_validation_exception_handler

            return await request_validation_exception_handler(request, exc)
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    return app


app = create_app()
