"""FastAPI entry point.

Routes: `GET /health` always; `POST /telegram/webhook` when TELEGRAM_MODE=webhook
(on Railway). Locally the bot runs separately by polling (`make bot`). The Apple
Health webhook arrives in Phase 6.

Run locally with `make dev`. Uvicorn calls `create_app()` itself (the `--factory`
flag), so there is no module-level app object to share state through.
"""

import re
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Annotated, Literal

import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app import __version__
from app.config import Settings, get_settings
from app.db.database import Database
from app.errors import ConfigError
from app.log import configure_logging, get_logger
from app.telegram.runtime import ALLOWED_UPDATES, build_application
from app.telegram.types import BotApplication
from app.telegram.webhook import build_webhook_router
from app.web import charts_page
from app.web import health as health_ingest
from app.web.deps import settings_dependency

log = get_logger(__name__)

# A caller-supplied request id is reused only if it looks like an id; anything
# else (too long, odd characters) is replaced so it can't pollute logs.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class HealthResponse(BaseModel):
    """Body of `GET /health`; used by Railway and uptime checks."""

    status: Literal["ok"]
    version: str
    env: str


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
        # /charts/<token> paths carry a 24 h credential: log the route, not the token.
        path = request.url.path
        if path.startswith("/charts/"):
            path = "/charts/<token>"
        log.exception("unhandled_error", method=request.method, path=path)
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

    telegram_application = _webhook_application(app_settings)
    app = FastAPI(
        title="Mizan",
        version=__version__,
        lifespan=_lifespan(app_settings, telegram_application),
    )
    app.state.settings = app_settings
    app.middleware("http")(bind_request_id)
    app.add_api_route(
        "/health", health, methods=["GET"], response_model=HealthResponse, tags=["ops"]
    )

    app.include_router(health_ingest.router)
    app.include_router(charts_page.router)
    if telegram_application is not None and app_settings.telegram_webhook_secret is not None:
        app.include_router(
            build_webhook_router(telegram_application, app_settings.telegram_webhook_secret)
        )

    log.info("app_created", env=app_settings.app_env, telegram_mode=app_settings.telegram_mode)
    return app


def _webhook_application(settings: Settings) -> BotApplication | None:
    """The Telegram application when running in webhook mode, else None."""
    if settings.telegram_mode != "webhook":
        return None
    if settings.telegram_webhook_secret is None:
        raise ConfigError("TELEGRAM_WEBHOOK_SECRET is required in webhook mode")
    return build_application(settings, use_updater=False)


def _lifespan(
    settings: Settings, telegram_application: BotApplication | None
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Open the web routes' database pool and start the Telegram application.

    In webhook mode nothing calls the library's own `post_init` hook (that's only
    done by its polling runner), so we call the hooks here ourselves: they open
    and close the bot's database pool, API clients and the scheduler. Then the
    webhook is registered with Telegram (with our secret and the update types we
    handle), when PUBLIC_BASE_URL is set.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        database: Database | None = None
        if settings.app_database_url is not None:
            # Small pool: the web routes (Apple Health, /charts pages) are light.
            database = await Database.connect(
                settings.app_database_url.get_secret_value(), min_size=1, max_size=3
            )
            app.state.database = database
        started = False
        try:
            if telegram_application is not None:
                await telegram_application.initialize()
                if telegram_application.post_init is not None:
                    await telegram_application.post_init(telegram_application)
                await telegram_application.start()
                started = True
                await _register_webhook(settings, telegram_application)
            yield
        finally:
            # Runs on normal shutdown AND if startup failed half-way, so the
            # database pools and the bot's connections are never left open.
            if telegram_application is not None:
                if started:
                    await telegram_application.stop()
                await telegram_application.shutdown()
                if telegram_application.post_shutdown is not None:
                    await telegram_application.post_shutdown(telegram_application)
            if database is not None:
                await database.close()

    return lifespan


async def _register_webhook(settings: Settings, application: BotApplication) -> None:
    """Tell Telegram where to deliver updates (idempotent; safe on every start)."""
    secret = settings.telegram_webhook_secret
    if settings.public_base_url is None or secret is None:
        log.warning("webhook_not_registered", reason="PUBLIC_BASE_URL not set")
        return
    await application.bot.set_webhook(
        url=f"{settings.public_base_url.rstrip('/')}/telegram/webhook",
        secret_token=secret.get_secret_value(),
        allowed_updates=ALLOWED_UPDATES,
    )
    log.info("telegram_webhook_ready", allowed_updates=ALLOWED_UPDATES)
