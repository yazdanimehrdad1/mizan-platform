"""The single doorway to Postgres for the running app (D-013, D-015).

Every query runs inside `Database.user_scope(user_id)`, which opens a transaction
and tells Postgres who the current user is. Row-level security then limits the
whole transaction to that user's rows, even if a query forgets `WHERE user_id = ...`.

asyncpg ships without type information, so it is used ONLY in this module and
wrapped in small typed classes. The file-level pyright settings below relax the
"unknown type" checks for this one file; everything outside sees clean types.
"""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from typing import Self
from uuid import UUID

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from app.errors import DatabaseError

# One result row, as column name -> value.
Row = Mapping[str, object]


class UserScope:
    """A connection inside one user's transaction. Get it from `Database.user_scope`."""

    def __init__(self, connection: PoolConnectionProxy, user_id: UUID) -> None:
        self._connection = connection
        self.user_id = user_id

    async def fetch_one(self, sql: str, *args: object) -> Row | None:
        """Run a query and return its first row (or None)."""
        record = await self._connection.fetchrow(sql, *args)
        return dict(record) if record is not None else None

    async def fetch_all(self, sql: str, *args: object) -> list[Row]:
        """Run a query and return all rows."""
        records = await self._connection.fetch(sql, *args)
        return [dict(record) for record in records]

    async def execute(self, sql: str, *args: object) -> int:
        """Run a statement; return how many rows it changed."""
        status: str = await self._connection.execute(sql, *args)
        # asyncpg returns e.g. "UPDATE 1" or "INSERT 0 1": the count is the last word.
        last_word = status.rsplit(" ", 1)[-1]
        return int(last_word) if last_word.isdigit() else 0


class Database:
    """A pool of connections as the limited `mizan_app` role."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @classmethod
    async def connect(cls, dsn: str, *, min_size: int = 1, max_size: int = 5) -> Self:
        """Open the connection pool. Call once at startup.

        On Supabase use the **Session pooler** URL (port 5432). The Transaction
        pooler (port 6543) breaks asyncpg's prepared statements and isn't supported.
        """
        pool = await asyncpg.create_pool(dsn, min_size=min_size, max_size=max_size)
        return cls(pool)

    async def close(self) -> None:
        """Close all connections. Call once at shutdown."""
        await self._pool.close()

    @asynccontextmanager
    async def user_scope(self, user_id: UUID) -> AsyncGenerator[UserScope]:
        """Run the enclosed queries as one transaction limited to `user_id`'s rows.

        `set_config(..., true)` means "for this transaction only", so the setting can
        never leak to the next user of the same pooled connection.
        """
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute("select set_config('app.user_id', $1, true)", str(user_id))
            yield UserScope(connection, user_id)

    async def find_user_id(self, telegram_id: int) -> UUID | None:
        """Telegram id -> our user id, or None if this person isn't registered."""
        user_id: UUID | None = await self._pool.fetchval(
            "select app_private.find_user_id($1)", telegram_id
        )
        return user_id

    async def register_user(self, telegram_id: int, *, is_admin: bool) -> UUID:
        """Create the user row (or return the existing one's id)."""
        user_id: UUID | None = await self._pool.fetchval(
            "select app_private.register_user($1, $2)", telegram_id, is_admin
        )
        if user_id is None:
            raise DatabaseError("register_user returned no id")
        return user_id

    async def scheduled_user_ids(self) -> list[UUID]:
        """Every active user who has finished onboarding (for the scheduler)."""
        records = await self._pool.fetch("select app_private.scheduled_user_ids() as id")
        return [record["id"] for record in records]

    async def find_user_by_health_token(self, token_hash: str) -> UUID | None:
        """Health webhook: the user whose token hashes to `token_hash`, or None."""
        user_id: UUID | None = await self._pool.fetchval(
            "select app_private.find_user_by_health_token($1)", token_hash
        )
        return user_id
