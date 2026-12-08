"""Repository for users, profiles and the first weigh-in.

Every function takes `user_id` (or finds it from the Telegram id first) and runs
inside `db.user_scope(user_id)`, so RLS limits it to that user's rows.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.contracts.user import Profile, ProfileUpdate, User, UserUpdate
from app.db.database import Database, UserScope
from app.errors import DatabaseError

_USER_COLUMNS = (
    "id, telegram_id, name, timezone, language, display_units, status, is_admin, pending_step"
)
_PROFILE_COLUMNS = ", ".join(Profile.model_fields)


async def find_user(db: Database, telegram_id: int) -> User | None:
    """The user with this Telegram id, or None if they aren't registered."""
    user_id = await db.find_user_id(telegram_id)
    if user_id is None:
        return None
    async with db.user_scope(user_id) as scope:
        return await _load_user(scope)


async def get_user(db: Database, user_id: UUID) -> User:
    """The user with this id (the scheduler works from ids)."""
    async with db.user_scope(user_id) as scope:
        return await _load_user(scope)


async def register_user(db: Database, telegram_id: int, *, is_admin: bool, first_step: str) -> User:
    """Create a user + empty profile and set the first onboarding step."""
    user_id = await db.register_user(telegram_id, is_admin=is_admin)
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into profiles (user_id) values ($1) on conflict (user_id) do nothing", user_id
        )
        await scope.execute("update users set pending_step = $1 where id = $2", first_step, user_id)
        return await _load_user(scope)


async def update_user(
    db: Database, user_id: UUID, changes: UserUpdate, *, pending_step: str | None
) -> User:
    """Apply `changes` and set what the bot waits for next (None = nothing)."""
    async with db.user_scope(user_id) as scope:
        assignments, values = _set_clause(changes, first_param=3)
        await scope.execute(
            f"update users set pending_step = $2{assignments} where id = $1",
            user_id,
            pending_step,
            *values,
        )
        return await _load_user(scope)


async def get_profile(db: Database, user_id: UUID) -> Profile:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            f"select {_PROFILE_COLUMNS} from profiles where user_id = $1", user_id
        )
    if row is None:
        raise DatabaseError("profile row missing for user")
    return Profile.model_validate(row)


async def update_profile(db: Database, user_id: UUID, changes: ProfileUpdate) -> None:
    assignments, values = _set_clause(changes, first_param=2)
    if not values:
        return
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            f"update profiles set updated_at = now(){assignments} where user_id = $1",
            user_id,
            *values,
        )


async def add_weight(
    db: Database, user_id: UUID, *, weight_kg: float, measured_at: datetime, raw_input: str
) -> None:
    """Record a weigh-in (canonical kg; the user's own words kept in raw_input)."""
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into weights (user_id, measured_at, weight_kg, raw_input, source)"
            " values ($1, $2, $3, $4, 'telegram_text')",
            user_id,
            measured_at,
            weight_kg,
            raw_input,
        )


async def latest_weight_kg(db: Database, user_id: UUID) -> float | None:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select weight_kg from weights where user_id = $1 order by measured_at desc limit 1",
            user_id,
        )
    return float(str(row["weight_kg"])) if row is not None else None


async def _load_user(scope: UserScope) -> User:
    row = await scope.fetch_one(f"select {_USER_COLUMNS} from users where id = $1", scope.user_id)
    if row is None:
        raise DatabaseError("user row not visible in its own scope")
    return User.model_validate(row)


def _set_clause(changes: BaseModel, *, first_param: int) -> tuple[str, list[object]]:
    """Build ", col = $n, ..." for the fields that were actually provided.

    Column names come from the pydantic model's field names (fixed in code),
    and every value is a bound parameter, so this is safe from SQL injection.
    """
    provided = changes.model_dump(exclude_none=True)
    assignments = "".join(
        f", {column} = ${first_param + index}" for index, column in enumerate(provided)
    )
    return assignments, list(provided.values())


async def delete_user(db: Database, user_id: UUID) -> None:
    """/delete_my_data: remove the user row; every other table cascades from it."""
    async with db.user_scope(user_id) as scope:
        await scope.execute("delete from users where id = $1", user_id)
