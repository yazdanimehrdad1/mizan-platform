"""Shared test setup.

Database tests use the local Docker Postgres (`make db-up`; CI starts its own).
Once per test run we create a brand-new database, apply the migrations, and give
the `mizan_app` role a password; at the end the database is dropped. Each test
gets a fresh connection pool as `mizan_app` (so RLS applies, exactly as in
production) and all rows are wiped after it.
"""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator, Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from app.config import Settings
from app.db.database import Database
from app.db.migrate import apply_migrations, load_migrations, set_app_role_password

# Admin connection to the server that hosts the throwaway test databases.
# The separate test server from docker-compose.yml (never the dev server on 54329).
DEFAULT_TEST_ADMIN_URL = "postgresql://postgres:localdev@127.0.0.1:54330/postgres"
TEST_APP_ROLE_PASSWORD = "test-only-password"


@pytest.fixture(autouse=True)
def isolate_from_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every app setting from the OS environment for each test.

    Without this, a developer who exported e.g. DEFAULT_LANGUAGE would see tests
    fail for reasons unrelated to the code. Tests that need a value set it themselves.
    """
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)


def make_test_settings(**overrides: object) -> Settings:
    """Settings with defaults only: no `.env` file, no OS env (see fixture above)."""
    return Settings(_env_file=None, **overrides)  # pyright: ignore[reportCallIssue]


@dataclass(frozen=True)
class DatabaseUrlsForTests:
    admin: str  # superuser on the test database (for setup and cleanup only)
    app: str  # the limited mizan_app role, as the running app uses


def _with_database(
    url: str, database_name: str, *, user: str | None = None, password: str | None = None
) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    login = user or parts.username or "postgres"
    secret = password if password is not None else (parts.password or "")
    return urlunsplit((parts.scheme, f"{login}:{secret}@{host}{port}", f"/{database_name}", "", ""))


async def _create_test_database(server_admin_url: str, name: str) -> DatabaseUrlsForTests:
    try:
        connection = await asyncpg.connect(server_admin_url)
    except (OSError, asyncpg.PostgresError) as error:
        raise RuntimeError(
            f"Can't reach the test Postgres at {urlsplit(server_admin_url).hostname}:"
            f"{urlsplit(server_admin_url).port}. Start it with `make db-up`."
        ) from error
    try:
        await connection.execute(f'create database "{name}"')
    finally:
        await connection.close()
    await _imitate_supabase_api_roles(_with_database(server_admin_url, name))
    urls = DatabaseUrlsForTests(
        admin=_with_database(server_admin_url, name),
        app=_with_database(
            server_admin_url, name, user="mizan_app", password=TEST_APP_ROLE_PASSWORD
        ),
    )
    await apply_migrations(urls.admin, load_migrations())
    await set_app_role_password(urls.admin, urls.app)
    return urls


# Supabase has these REST API roles and, by default, grants them access to every new
# table and function in `public`. Recreating that here means the tests prove our
# migration really shuts them out (the Phase 1 review's blocker).
SUPABASE_API_ROLES = ("anon", "authenticated")


async def _imitate_supabase_api_roles(database_admin_url: str) -> None:
    connection = await asyncpg.connect(database_admin_url)
    try:
        for role in SUPABASE_API_ROLES:
            exists = await connection.fetchval("select 1 from pg_roles where rolname = $1", role)
            if not exists:
                await connection.execute(f"create role {role} nologin")
            await connection.execute(f"grant usage on schema public to {role}")
            for kind in ("tables", "sequences", "functions"):
                await connection.execute(
                    f"alter default privileges in schema public grant all on {kind} to {role}"
                )
    finally:
        await connection.close()


async def _drop_test_database(server_admin_url: str, name: str) -> None:
    connection = await asyncpg.connect(server_admin_url)
    try:
        await connection.execute(f'drop database if exists "{name}" with (force)')
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def test_database_urls() -> Iterator[DatabaseUrlsForTests]:
    """One fresh, migrated database for the whole test run."""
    server_admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL", DEFAULT_TEST_ADMIN_URL)
    name = f"mizan_test_{uuid.uuid4().hex[:10]}"
    urls = asyncio.run(_create_test_database(server_admin_url, name))
    try:
        yield urls
    finally:
        asyncio.run(_drop_test_database(server_admin_url, name))


@pytest.fixture
async def database(test_database_urls: DatabaseUrlsForTests) -> AsyncGenerator[Database]:
    """A connection pool as `mizan_app`; every table is emptied after the test."""
    database = await Database.connect(test_database_urls.app, min_size=1, max_size=3)
    try:
        yield database
    finally:
        await database.close()
        admin = await asyncpg.connect(test_database_urls.admin)
        try:
            await admin.execute("truncate users cascade")
        finally:
            await admin.close()
