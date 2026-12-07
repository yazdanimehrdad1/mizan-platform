"""FastAPI entry point.

Phase 0 only exposes `GET /health`. Later phases add the Telegram webhook
(Phase 1) and the Apple Health webhook (Phase 6) here.

Run locally with `make dev`. Uvicorn calls `create_app()` itself (the `--factory`
flag), so there is no module-level app object to share state through.
"""

import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import __version__
from app.config import Settings, get_settings
from app.errors import ConfigError
from app.log import configure_logging, get_logger

log = get_logger(__name__)

# A caller-supplied request id is reused only if it looks like an id; anything
# else (too long, odd characters) is replaced so it can't pollute logs.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class HealthResponse(BaseModel):
    """Body of `GET /health`; used by Railway and uptime checks."""

    status: Literal["ok"]
    version: str
    env: str


def settings_dependency(request: Request) -> Settings:
    """FastAPI dependency: the `Settings` this app was built with.

    `create_app` stores them on `app.state`, so tests that pass their own
    settings to `create_app` get them everywhere, with no global to patch.
    """
    settings: object = request.app.state.settings
    if not isinstance(settings, Settings):
        raise ConfigError("app.state.settings is missing; build the app with create_app()")
    return settings


async def health(settings: Annotated[Settings, Depends(settings_dependency)]) -> HealthResponse:
    """Liveness check: returns 200 if the app is up. Touches no external service."""
    return HealthResponse(status="ok", version=__version__, env=settings.app_env)


async def bind_request_id(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Give every request an id, attach it to all its log lines, and echo it back.

    If the caller sent a sane `X-Request-ID` header we reuse it; otherwise we make
    one. An unexpected error is logged (with traceback and request id) and turned
    into a plain 500 that still carries the id, so a user-visible error can be
    matched to its log line.
    """
    incoming_id = request.headers.get("X-Request-ID", "")
    request_id = incoming_id if _VALID_REQUEST_ID.fullmatch(incoming_id) else uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    try:
        response = await call_next(request)
    except Exception:
        log.exception("unhandled_error", method=request.method, path=request.url.path)
        response = JSONResponse(
            {"detail": "Internal Server Error", "request_id": request_id}, status_code=500
        )
    response.headers["X-Request-ID"] = request_id
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and return the FastAPI application.

    `settings` defaults to the environment (`get_settings()`); tests pass their own.
    """
    app_settings = settings or get_settings()
    configure_logging(app_settings)

    app = FastAPI(title="Mizan", version=__version__)
    app.state.settings = app_settings
    app.middleware("http")(bind_request_id)
    app.add_api_route(
        "/health", health, methods=["GET"], response_model=HealthResponse, tags=["ops"]
    )

    log.info("app_created", env=app_settings.app_env)
    return app
