"""FastAPI dependencies for the web routes (no module-level globals: state lives on app.state)."""

from fastapi import HTTPException, Request

from app.config import Settings
from app.db.database import Database
from app.errors import ConfigError


def settings_dependency(request: Request) -> Settings:
    """The `Settings` this app was built with.

    `create_app` stores them on `app.state`, so tests that pass their own
    settings to `create_app` get them everywhere, with no global to patch.
    """
    settings: object = request.app.state.settings
    if not isinstance(settings, Settings):
        raise ConfigError("app.state.settings is missing; build the app with create_app()")
    return settings


def database_dependency(request: Request) -> Database:
    """The app's database pool, opened in the lifespan when APP_DATABASE_URL is set."""
    database: object = getattr(request.app.state, "database", None)
    if not isinstance(database, Database):
        raise HTTPException(status_code=503, detail="database not configured")
    return database
