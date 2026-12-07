"""Apply SQL migrations, and give the app role its password. Run with `make migrate`.

Uses the ADMIN connection (`DATABASE_URL`). Each `NNNN_name.sql` file in
`app/db/migrations/` runs once, in order, inside its own transaction; applied file
names are recorded in `schema_migrations`, so running it again is safe.

After migrating, the limited `mizan_app` role gets LOGIN plus the password found in
`APP_DATABASE_URL`, so the password lives only in your environment, never in git.
"""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

import asyncio
from pathlib import Path
from urllib.parse import unquote, urlsplit

import asyncpg

from app.config import get_settings
from app.errors import ConfigError
from app.log import configure_logging, get_logger

log = get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
APP_ROLE = "mizan_app"
# Any fixed number works; it just stops two `make migrate` runs from overlapping.
_MIGRATION_LOCK_ID = 7_041_215


def load_migrations(migrations_dir: Path = MIGRATIONS_DIR) -> list[tuple[str, str]]:
    """(file name, SQL text) for every migration file, in order."""
    return [
        (sql_file.name, sql_file.read_text(encoding="utf-8"))
        for sql_file in sorted(migrations_dir.glob("*.sql"))
    ]


async def apply_migrations(admin_dsn: str, migrations: list[tuple[str, str]]) -> list[str]:
    """Apply every migration not yet applied. Returns the file names applied now."""
    connection = await asyncpg.connect(admin_dsn)
    try:
        await connection.execute("select pg_advisory_lock($1)", _MIGRATION_LOCK_ID)
        await connection.execute(
            "create table if not exists schema_migrations ("
            " filename text primary key, applied_at timestamptz not null default now())"
        )
        already_applied = {
            record["filename"]
            for record in await connection.fetch("select filename from schema_migrations")
        }
        newly_applied: list[str] = []
        for filename, sql in migrations:
            if filename in already_applied:
                continue
            async with connection.transaction():
                await connection.execute(sql)
                await connection.execute(
                    "insert into schema_migrations (filename) values ($1)", filename
                )
            log.info("migration_applied", filename=filename)
            newly_applied.append(filename)
        return newly_applied
    finally:
        await connection.execute("select pg_advisory_unlock($1)", _MIGRATION_LOCK_ID)
        await connection.close()


def app_role_password(app_dsn: str) -> str:
    """Pull the password out of APP_DATABASE_URL (postgresql://user:PASSWORD@host/db)."""
    password = urlsplit(app_dsn).password
    if not password:
        raise ConfigError("APP_DATABASE_URL must include a password for the mizan_app role")
    return unquote(password)


async def set_app_role_password(admin_dsn: str, app_dsn: str) -> None:
    """Let `mizan_app` log in, with the password from APP_DATABASE_URL."""
    connection = await asyncpg.connect(admin_dsn)
    try:
        # ALTER ROLE can't take a $1 parameter, so let Postgres quote the value
        # safely with format(%L) and run the resulting statement.
        statement: str = await connection.fetchval(
            "select format('alter role %I with login password %L', $1::text, $2::text)",
            APP_ROLE,
            app_role_password(app_dsn),
        )
        await connection.execute(statement)
    finally:
        await connection.close()


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    if settings.database_url is None or settings.app_database_url is None:
        raise ConfigError("Set DATABASE_URL and APP_DATABASE_URL before running migrations")
    admin_dsn = settings.database_url.get_secret_value()
    applied = await apply_migrations(admin_dsn, load_migrations())
    await set_app_role_password(admin_dsn, settings.app_database_url.get_secret_value())
    log.info("migrations_done", applied=applied or "none (already up to date)")


if __name__ == "__main__":
    asyncio.run(main())
