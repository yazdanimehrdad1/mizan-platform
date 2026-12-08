"""/export: every row the user owns, as plain JSON-ready data (FEATURE_SPEC privacy)."""

import json
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from app.db.database import Database

# Every user-owned table. Table names are fixed here in code, never from input.
EXPORT_TABLES = (
    "users",
    "profiles",
    "targets",
    "meals",
    "meal_items",
    "weights",
    "body_measures",
    "water",
    "activity_daily",
    "workouts",
    "workout_sets",
    "sleep",
    "checkins",
    "supplements",
    "day_tags",
    "messages",
    "insights",
    "schedule_state",
)
# Never exported: secrets (the health token hash).
_HIDDEN_COLUMNS = {"token_hash"}


def _plain(value: object) -> object:
    if isinstance(value, UUID | date | datetime | time):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    return value


async def export_user_data(db: Database, user_id: UUID) -> bytes:
    """All the user's rows as an indented UTF-8 JSON document."""
    data: dict[str, list[dict[str, object]]] = {}
    async with db.user_scope(user_id) as scope:
        for table in EXPORT_TABLES:
            key = "id" if table == "users" else "user_id"
            rows = await scope.fetch_all(f"select * from {table} where {key} = $1", user_id)
            data[table] = [
                {
                    column: _plain(value)
                    for column, value in dict(row).items()
                    if column not in _HIDDEN_COLUMNS
                }
                for row in rows
            ]
    return json.dumps(data, ensure_ascii=False, indent=1, default=str).encode()
