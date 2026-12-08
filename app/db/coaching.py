"""Repository for coaching state: targets, saved repeat meals, schedule state,
insights, and the Apple Health token. Same rules as the other repositories:
every call runs inside `db.user_scope(user_id)`.
"""

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, TypeAdapter

from app.contracts.user import Slot
from app.db.database import Database
from app.db.logs import MealItemRecord

# --- Targets -------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredTargets:
    week_start: date
    kcal: int
    protein_g: int
    protein_per_meal_g: int
    fiber_g: int
    water_ml: int
    steps: int
    method: Literal["formula", "adaptive"]
    tdee_kcal: int | None


async def targets_for(db: Database, user_id: UUID, day: date) -> StoredTargets | None:
    """The targets in force on `day`: the latest week starting on or before it."""
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select week_start, kcal, protein_g, protein_per_meal_g, fiber_g, water_ml, steps,"
            " method, tdee_kcal from targets where week_start <= $1"
            " order by week_start desc limit 1",
            day,
        )
    if row is None:
        return None
    protein = int(float(str(row["protein_g"])))
    per_meal = row["protein_per_meal_g"]
    tdee = row["tdee_kcal"]
    return StoredTargets(
        week_start=row["week_start"],  # pyright: ignore[reportArgumentType]
        kcal=int(str(row["kcal"])),
        protein_g=protein,
        protein_per_meal_g=int(float(str(per_meal)))
        if per_meal is not None
        else round(protein / 4),
        fiber_g=int(float(str(row["fiber_g"]))),
        water_ml=int(str(row["water_ml"])),
        steps=int(str(row["steps"])),
        method="adaptive" if row["method"] == "adaptive" else "formula",
        tdee_kcal=int(str(tdee)) if tdee is not None else None,
    )


async def save_targets(db: Database, user_id: UUID, targets: StoredTargets) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into targets (user_id, week_start, kcal, protein_g, protein_per_meal_g,"
            " fiber_g, water_ml, steps, method, tdee_kcal)"
            " values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)"
            " on conflict (user_id, week_start) do update set kcal = excluded.kcal,"
            " protein_g = excluded.protein_g, protein_per_meal_g = excluded.protein_per_meal_g,"
            " fiber_g = excluded.fiber_g, water_ml = excluded.water_ml, steps = excluded.steps,"
            " method = excluded.method, tdee_kcal = excluded.tdee_kcal",
            user_id,
            targets.week_start,
            targets.kcal,
            targets.protein_g,
            targets.protein_per_meal_g,
            targets.fiber_g,
            targets.water_ml,
            targets.steps,
            targets.method,
            targets.tdee_kcal,
        )


# --- Repeat meals ("usual breakfast") ---------------------------------------------------


class RepeatMeal(BaseModel):
    name: str  # e.g. "usual breakfast"
    meal_type: str
    items: list[dict[str, object]]  # MealItemRecord fields


_REPEAT_MEALS = TypeAdapter(list[RepeatMeal])


async def repeat_meals(db: Database, user_id: UUID) -> list[RepeatMeal]:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one("select repeat_meals from profiles where user_id = $1", user_id)
    if row is None or row["repeat_meals"] is None:
        return []
    raw = row["repeat_meals"]
    return _REPEAT_MEALS.validate_json(raw) if isinstance(raw, str | bytes) else []


async def save_repeat_meal(
    db: Database, user_id: UUID, *, name: str, meal_type: str, items: list[MealItemRecord]
) -> None:
    """Save (or replace) the saved meal called `name`."""
    meals = [meal for meal in await repeat_meals(db, user_id) if meal.name != name]
    meals.append(
        RepeatMeal(
            name=name,
            meal_type=meal_type,
            items=[item.__dict__.copy() for item in items],
        )
    )
    payload = json.dumps([meal.model_dump() for meal in meals[-12:]])  # keep the last 12
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "update profiles set repeat_meals = $2::jsonb, updated_at = now() where user_id = $1",
            user_id,
            payload,
        )


def items_of(meal: RepeatMeal) -> list[MealItemRecord]:
    return [MealItemRecord(**item) for item in meal.items]  # pyright: ignore[reportArgumentType]


# --- Schedule state --------------------------------------------------------------------

SlotStatus = Literal["pending", "sent", "skipped", "answered"]


@dataclass(frozen=True)
class SlotState:
    slot: Slot
    status: SlotStatus
    question: str | None
    sent_at: datetime | None
    reminded_at: datetime | None


async def slot_states(db: Database, user_id: UUID, day: date) -> dict[str, SlotState]:
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(
            "select slot, status, question, sent_at, reminded_at from schedule_state"
            " where date = $1",
            day,
        )
    return {
        str(row["slot"]): SlotState(
            slot=row["slot"],  # pyright: ignore[reportArgumentType]
            status=row["status"],  # pyright: ignore[reportArgumentType]
            question=None if row["question"] is None else str(row["question"]),
            sent_at=row["sent_at"],  # pyright: ignore[reportArgumentType]
            reminded_at=row["reminded_at"],  # pyright: ignore[reportArgumentType]
        )
        for row in rows
    }


async def record_slot(
    db: Database,
    user_id: UUID,
    *,
    day: date,
    slot: str,
    status: SlotStatus,
    question: str | None = None,
    sent_at: datetime | None = None,
) -> None:
    """Write a send or skip (MASTER_PROMPT §7: every send and skip is recorded)."""
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into schedule_state (user_id, date, slot, status, question, sent_at)"
            " values ($1, $2, $3, $4, $5, $6) on conflict (user_id, date, slot) do update set"
            " status = excluded.status,"
            " question = coalesce(excluded.question, schedule_state.question),"
            " sent_at = coalesce(excluded.sent_at, schedule_state.sent_at)",
            user_id,
            day,
            slot,
            status,
            question,
            sent_at,
        )


async def record_reminder(
    db: Database, user_id: UUID, *, day: date, slot: str, at: datetime
) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "update schedule_state set reminded_at = $3 where date = $1 and slot = $2",
            day,
            slot,
            at,
        )


async def mark_answered(db: Database, user_id: UUID, *, day: date) -> None:
    """The user wrote back: today's sent check-ins count as answered (no reminder)."""
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "update schedule_state set status = 'answered' where date = $1 and status = 'sent'", day
        )


# --- Insights ----------------------------------------------------------------------------

InsightKind = Literal["pattern", "plateau", "spike", "consistency", "milestone", "record"]


async def add_insight(
    db: Database, user_id: UUID, *, day: date, kind: InsightKind, text: str, data: dict[str, object]
) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into insights (user_id, date, kind, text, data)"
            " values ($1, $2, $3, $4, $5::jsonb)",
            user_id,
            day,
            kind,
            text,
            json.dumps(data, default=str),
        )


async def has_insight(
    db: Database, user_id: UUID, *, kind: InsightKind, key: str, since: date
) -> bool:
    """Was an insight of this kind with data.key == `key` already stored since `since`?"""
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select 1 from insights where kind = $1 and data->>'key' = $2 and date >= $3 limit 1",
            kind,
            key,
            since,
        )
    return row is not None


# --- Apple Health token ---------------------------------------------------------------------


async def set_health_token_hash(db: Database, user_id: UUID, token_hash: str) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into health_tokens (user_id, token_hash) values ($1, $2)"
            " on conflict (user_id) do update set token_hash = excluded.token_hash,"
            " created_at = now()",
            user_id,
            token_hash,
        )
