"""Repository for everything a user logs, plus per-day summaries.

Storage is always metric (g, ml, kg, cm, kcal) and every row keeps `raw_input`,
the user's own words (or a file id). Every function runs in `db.user_scope`, so
row-level security limits it to that user.

"Which day" is always the user's local day: `(time at time zone <their tz>)::date`.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from app.core.trend_weight import WeighIn, trend_by_day
from app.db.database import Database, Row, UserScope
from app.errors import DatabaseError
from app.services.llm import LlmUsage

Source = Literal[
    "telegram_text",
    "telegram_voice",
    "telegram_photo",
    "telegram_button",
    "apple_health",
    "scheduler",
    "ai_estimate",
    "usda",
    "system",
]


def _float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal | int | float):
        return float(value)
    raise DatabaseError(f"expected a number, got {type(value).__name__}")


def _float0(value: object) -> float:
    return _float(value) or 0.0


# --- Bot messages and cost ---------------------------------------------------------


async def log_message(
    db: Database,
    user_id: UUID,
    *,
    direction: Literal["in", "out"],
    kind: str,
    text: str | None,
    usages: Sequence[LlmUsage] = (),
    extra_cost_usd: float = 0.0,
    source: Source = "system",
) -> UUID:
    """One row per message in/out, carrying the tokens and USD it cost (MASTER_PROMPT §9)."""
    tokens_in = sum(
        usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens for usage in usages
    )
    tokens_out = sum(usage.output_tokens for usage in usages)
    cost = sum(usage.cost_usd for usage in usages) + extra_cost_usd
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "insert into messages (user_id, direction, kind, text, tokens_in, tokens_out,"
            " cost_usd, source) values ($1, $2, $3, $4, $5, $6, $7, $8) returning id",
            user_id,
            direction,
            kind,
            text,
            tokens_in or None,
            tokens_out or None,
            round(cost, 6) if cost else None,
            source,
        )
    if row is None:
        raise DatabaseError("message insert returned nothing")
    return _uuid(row["id"])


async def get_message_text(db: Database, user_id: UUID, message_id: UUID) -> str | None:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one("select text from messages where id = $1", message_id)
    return str(row["text"]) if row is not None and row["text"] is not None else None


async def cost_on_day(db: Database, user_id: UUID, day: date, timezone: str) -> float:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select coalesce(sum(cost_usd), 0) as total from messages"
            " where (created_at at time zone $1)::date = $2",
            timezone,
            day,
        )
    return _float0(row["total"]) if row else 0.0


async def has_message_kind_on_day(
    db: Database, user_id: UUID, kind: str, day: date, timezone: str
) -> bool:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select 1 from messages where kind = $1 and (created_at at time zone $2)::date = $3"
            " limit 1",
            kind,
            timezone,
            day,
        )
    return row is not None


# --- Meals ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MealItemRecord:
    food_name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    estimate_low_kcal: float
    estimate_high_kcal: float
    usda_fdc_id: int | None
    raw_input: str
    source: Source  # "usda" or "ai_estimate"


@dataclass(frozen=True)
class MealRecord:
    eaten_at: datetime
    meal_type: str
    confidence: float
    confirmed: bool
    raw_input: str
    source: Source
    items: list[MealItemRecord]
    photo_path: str | None = None
    sodium_mg: float | None = None


@dataclass(frozen=True)
class StoredMeal:
    id: UUID
    eaten_at: datetime
    meal_type: str
    confirmed: bool
    kcal_total: float
    protein_g: float
    items: list[MealItemRecord] = field(default_factory=list[MealItemRecord])

    @property
    def kcal_low(self) -> float:
        return sum(item.estimate_low_kcal for item in self.items)

    @property
    def kcal_high(self) -> float:
        return sum(item.estimate_high_kcal for item in self.items)


async def insert_meal(db: Database, user_id: UUID, meal: MealRecord) -> UUID:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "insert into meals (user_id, eaten_at, meal_type, photo_path, confidence, kcal_total,"
            " protein_g, carbs_g, fat_g, fiber_g, sodium_mg, confirmed, raw_input, source)"
            " values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14) returning id",
            user_id,
            meal.eaten_at,
            meal.meal_type,
            meal.photo_path,
            round(meal.confidence, 2),
            *_meal_totals(meal.items),
            meal.sodium_mg,
            meal.confirmed,
            meal.raw_input,
            meal.source,
        )
        if row is None:
            raise DatabaseError("meal insert returned nothing")
        meal_id = _uuid(row["id"])
        await _insert_items(scope, meal_id, meal.items)
    return meal_id


async def replace_meal_items(
    db: Database, user_id: UUID, meal_id: UUID, items: list[MealItemRecord], *, meal_type: str
) -> None:
    """A correction: the meal keeps its time and photo; its items are replaced."""
    async with db.user_scope(user_id) as scope:
        await scope.execute("delete from meal_items where meal_id = $1", meal_id)
        await _insert_items(scope, meal_id, items)
        await scope.execute(
            "update meals set kcal_total = $2, protein_g = $3, carbs_g = $4, fat_g = $5,"
            " fiber_g = $6, meal_type = $7, confirmed = true where id = $1",
            meal_id,
            *_meal_totals(items),
            meal_type,
        )


def _meal_totals(items: Sequence[MealItemRecord]) -> tuple[float, float, float, float, float]:
    return (
        round(sum(item.kcal for item in items), 1),
        round(sum(item.protein_g for item in items), 1),
        round(sum(item.carbs_g for item in items), 1),
        round(sum(item.fat_g for item in items), 1),
        round(sum(item.fiber_g for item in items), 1),
    )


async def _insert_items(scope: UserScope, meal_id: UUID, items: Sequence[MealItemRecord]) -> None:
    for item in items:
        await scope.execute(
            "insert into meal_items (user_id, meal_id, food_name, grams, kcal, protein_g, carbs_g,"
            " fat_g, fiber_g, usda_fdc_id, estimate_low_kcal, estimate_high_kcal, raw_input,"
            " source) values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)",
            scope.user_id,
            meal_id,
            item.food_name,
            round(item.grams, 1),
            round(item.kcal, 1),
            round(item.protein_g, 1),
            round(item.carbs_g, 1),
            round(item.fat_g, 1),
            round(item.fiber_g, 1),
            item.usda_fdc_id,
            round(item.estimate_low_kcal, 1),
            round(item.estimate_high_kcal, 1),
            item.raw_input,
            item.source,
        )


async def get_meal(db: Database, user_id: UUID, meal_id: UUID) -> StoredMeal | None:
    async with db.user_scope(user_id) as scope:
        return await _load_meal(scope, "where id = $1", meal_id)


async def last_meal_since(db: Database, user_id: UUID, since: datetime) -> StoredMeal | None:
    """The most recent meal logged at or after `since` (for "confirm" / "correct")."""
    async with db.user_scope(user_id) as scope:
        return await _load_meal(
            scope, "where created_at >= $1 order by created_at desc limit 1", since
        )


async def _load_meal(scope: UserScope, where: str, *args: object) -> StoredMeal | None:
    row = await scope.fetch_one(
        f"select id, eaten_at, meal_type, confirmed, kcal_total, protein_g from meals {where}",
        *args,
    )
    if row is None:
        return None
    item_rows = await scope.fetch_all(
        "select food_name, grams, kcal, protein_g, carbs_g, fat_g, fiber_g, estimate_low_kcal,"
        " estimate_high_kcal, usda_fdc_id, raw_input, source from meal_items where meal_id = $1"
        " order by created_at, id",
        row["id"],
    )
    return StoredMeal(
        id=_uuid(row["id"]),
        eaten_at=_datetime(row["eaten_at"]),
        meal_type=str(row["meal_type"]),
        confirmed=bool(row["confirmed"]),
        kcal_total=_float0(row["kcal_total"]),
        protein_g=_float0(row["protein_g"]),
        items=[_item(item_row) for item_row in item_rows],
    )


def _item(row: Row) -> MealItemRecord:
    fdc_id = row["usda_fdc_id"]
    return MealItemRecord(
        food_name=str(row["food_name"]),
        grams=_float0(row["grams"]),
        kcal=_float0(row["kcal"]),
        protein_g=_float0(row["protein_g"]),
        carbs_g=_float0(row["carbs_g"]),
        fat_g=_float0(row["fat_g"]),
        fiber_g=_float0(row["fiber_g"]),
        estimate_low_kcal=_float0(row["estimate_low_kcal"]),
        estimate_high_kcal=_float0(row["estimate_high_kcal"]),
        usda_fdc_id=fdc_id if isinstance(fdc_id, int) else None,
        raw_input=str(row["raw_input"] or ""),
        source="usda" if row["source"] == "usda" else "ai_estimate",
    )


async def confirm_meal(db: Database, user_id: UUID, meal_id: UUID) -> bool:
    async with db.user_scope(user_id) as scope:
        return await scope.execute("update meals set confirmed = true where id = $1", meal_id) > 0


async def delete_meal(db: Database, user_id: UUID, meal_id: UUID) -> bool:
    async with db.user_scope(user_id) as scope:
        return await scope.execute("delete from meals where id = $1", meal_id) > 0


async def meals_on_day(db: Database, user_id: UUID, day: date, timezone: str) -> list[StoredMeal]:
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(
            "select id from meals where (eaten_at at time zone $1)::date = $2 order by eaten_at",
            timezone,
            day,
        )
        meals: list[StoredMeal] = []
        for row in rows:
            meal = await _load_meal(scope, "where id = $1", row["id"])
            if meal is not None:
                meals.append(meal)
    return meals


# --- Weight, body, water, sleep, check-ins, steps, workouts, supplements, tags ---------


async def add_weight(
    db: Database,
    user_id: UUID,
    *,
    weight_kg: float,
    measured_at: datetime,
    raw_input: str,
    timezone: str,
    source: Source = "telegram_text",
    replace_same_day: bool = False,
) -> float | None:
    """Record a weigh-in and refresh the trend weight; return the trend for that day.

    `replace_same_day`: drop this source's earlier weigh-in for the same local day
    first (Apple Health re-sends the same day's weight on every Shortcut run).
    """
    async with db.user_scope(user_id) as scope:
        if replace_same_day:
            await scope.execute(
                "delete from weights where source = $1 and (measured_at at time zone $2)::date"
                " = ($3::timestamptz at time zone $2)::date",
                source,
                timezone,
                measured_at,
            )
        await scope.execute(
            "insert into weights (user_id, measured_at, weight_kg, raw_input, source)"
            " values ($1, $2, $3, $4, $5)",
            user_id,
            measured_at,
            round(weight_kg, 2),
            raw_input,
            source,
        )
        rows = await scope.fetch_all(
            "select id, (measured_at at time zone $1)::date as day, weight_kg, trend_kg"
            " from weights order by measured_at",
            timezone,
        )
        trend = trend_by_day(
            [WeighIn(_date(row["day"]), _float0(row["weight_kg"])) for row in rows]
        )
        for row in rows:  # a back-dated weigh-in (e.g. Apple Health) can shift later trends
            day_trend = trend[_date(row["day"])]
            if _float(row["trend_kg"]) != day_trend:
                await scope.execute(
                    "update weights set trend_kg = $2 where id = $1", row["id"], day_trend
                )
        local_day = await scope.fetch_one(
            "select ($1::timestamptz at time zone $2)::date as day", measured_at, timezone
        )
    return trend.get(_date(local_day["day"])) if local_day else None


async def first_weight_kg(db: Database, user_id: UUID) -> float | None:
    """The very first weigh-in (where the journey started)."""
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one("select weight_kg from weights order by measured_at limit 1")
    return _float(row["weight_kg"]) if row else None


async def latest_trend_kg(db: Database, user_id: UUID) -> float | None:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select trend_kg from weights where trend_kg is not null"
            " order by measured_at desc limit 1"
        )
    return _float(row["trend_kg"]) if row else None


async def add_body_measure(
    db: Database,
    user_id: UUID,
    *,
    measured_at: datetime,
    waist_cm: float | None,
    body_fat_pct: float | None,
    photo_path: str | None,
    raw_input: str,
    source: Source,
) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into body_measures (user_id, measured_at, waist_cm, body_fat_pct, photo_path,"
            " raw_input, source) values ($1, $2, $3, $4, $5, $6, $7)",
            user_id,
            measured_at,
            None if waist_cm is None else round(waist_cm, 1),
            body_fat_pct,
            photo_path,
            raw_input,
            source,
        )


async def add_water(
    db: Database, user_id: UUID, *, ml: float, logged_at: datetime, raw_input: str, source: Source
) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into water (user_id, logged_at, ml, raw_input, source)"
            " values ($1, $2, $3, $4, $5)",
            user_id,
            logged_at,
            max(round(ml), 1),
            raw_input,
            source,
        )


async def upsert_sleep(
    db: Database,
    user_id: UUID,
    *,
    day: date,
    hours: float | None,
    quality: int | None,
    raw_input: str,
    source: Source,
) -> None:
    """Sleep for the night ending on the morning of `day`. A second report fills gaps."""
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into sleep (user_id, date, hours, quality_1_5, raw_input, source)"
            " values ($1, $2, $3, $4, $5, $6) on conflict (user_id, date) do update set"
            " hours = coalesce(excluded.hours, sleep.hours),"
            " quality_1_5 = coalesce(excluded.quality_1_5, sleep.quality_1_5),"
            " raw_input = excluded.raw_input",
            user_id,
            day,
            hours,
            quality,
            raw_input,
            source,
        )


async def add_checkin(
    db: Database,
    user_id: UUID,
    *,
    day: date,
    mood: int | None,
    stress: int | None,
    hunger: int | None,
    cravings: str | None,
    raw_input: str,
    source: Source,
) -> None:
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into checkins (user_id, date, mood_1_5, stress_1_5, hunger_1_5, cravings,"
            " raw_input, source) values ($1, $2, $3, $4, $5, $6, $7, $8)",
            user_id,
            day,
            mood,
            stress,
            hunger,
            cravings,
            raw_input,
            source,
        )


async def upsert_activity(
    db: Database,
    user_id: UUID,
    *,
    day: date,
    steps: int | None,
    active_minutes: int | None = None,
    vigorous_minutes: int | None = None,
    raw_input: str,
    source: Source,
) -> None:
    """Steps etc. for a day. Phone/watch totals replace earlier numbers for that day."""
    async with db.user_scope(user_id) as scope:
        await scope.execute(
            "insert into activity_daily (user_id, date, steps, active_minutes, vigorous_minutes,"
            " raw_input, source) values ($1, $2, $3, $4, $5, $6, $7)"
            " on conflict (user_id, date) do update set"
            " steps = coalesce(excluded.steps, activity_daily.steps),"
            " active_minutes = coalesce(excluded.active_minutes, activity_daily.active_minutes),"
            " vigorous_minutes ="
            " coalesce(excluded.vigorous_minutes, activity_daily.vigorous_minutes),"
            " raw_input = excluded.raw_input, source = excluded.source",
            user_id,
            day,
            steps,
            active_minutes,
            vigorous_minutes,
            raw_input,
            source,
        )


@dataclass(frozen=True)
class SetRecord:
    exercise: str
    set_no: int
    reps: int | None
    load_kg: float | None


async def add_workout(
    db: Database,
    user_id: UUID,
    *,
    started_at: datetime,
    workout_type: Literal["strength", "cardio"],
    duration_min: float | None,
    intensity: str | None,
    notes: str | None,
    sets: Sequence[SetRecord],
    raw_input: str,
    source: Source,
) -> UUID:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "insert into workouts (user_id, started_at, type, duration_min, intensity, notes,"
            " raw_input, source) values ($1, $2, $3, $4, $5, $6, $7, $8) returning id",
            user_id,
            started_at,
            workout_type,
            duration_min,
            intensity,
            notes,
            raw_input,
            source,
        )
        if row is None:
            raise DatabaseError("workout insert returned nothing")
        workout_id = _uuid(row["id"])
        for set_record in sets:
            await scope.execute(
                "insert into workout_sets (user_id, workout_id, exercise, set_no, reps, load_kg,"
                " raw_input, source) values ($1, $2, $3, $4, $5, $6, $7, $8)",
                user_id,
                workout_id,
                set_record.exercise,
                set_record.set_no,
                set_record.reps,
                None if set_record.load_kg is None else round(set_record.load_kg, 2),
                raw_input,
                source,
            )
    return workout_id


@dataclass(frozen=True)
class SupplementRecord:
    name: str
    dose: str | None


async def add_supplements(
    db: Database,
    user_id: UUID,
    supplements: Sequence[SupplementRecord],
    *,
    taken_at: datetime,
    raw_input: str,
    source: Source,
) -> None:
    async with db.user_scope(user_id) as scope:
        for supplement in supplements:
            await scope.execute(
                "insert into supplements (user_id, taken_at, name, dose, raw_input, source)"
                " values ($1, $2, $3, $4, $5, $6)",
                user_id,
                taken_at,
                supplement.name,
                supplement.dose,
                raw_input,
                source,
            )


async def last_supplements(db: Database, user_id: UUID) -> list[SupplementRecord]:
    """The set logged together most recently ("took my usual ones" repeats it)."""
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(
            "select name, dose from supplements"
            " where taken_at = (select max(taken_at) from supplements) order by name"
        )
    return [SupplementRecord(str(row["name"]), _str_or_none(row["dose"])) for row in rows]


async def add_day_tags(
    db: Database, user_id: UUID, tags: Sequence[str], *, day: date, raw_input: str, source: Source
) -> None:
    async with db.user_scope(user_id) as scope:
        for tag in tags:
            await scope.execute(
                "insert into day_tags (user_id, date, tag, raw_input, source)"
                " values ($1, $2, $3, $4, $5) on conflict (user_id, date, tag) do nothing",
                user_id,
                day,
                tag,
                raw_input,
                source,
            )


# --- Per-day summaries (reports, scheduler, coach context) -----------------------------


@dataclass(frozen=True)
class DaySummary:
    day: date
    kcal: float
    kcal_low: float
    kcal_high: float
    protein_g: float
    carbs_g: float
    fat_g: float
    fiber_g: float
    meal_count: int
    meal_types: list[str]
    unconfirmed_meals: int
    late_meal: bool  # a meal at or after 21:00 local
    water_ml: float
    steps: int | None
    active_minutes: int | None
    vigorous_minutes: int | None
    sleep_hours: float | None
    sleep_quality: int | None
    weight_kg: float | None  # first weigh-in of the day
    trend_kg: float | None
    workouts: list[str]  # "strength" / "cardio"
    tags: list[str]
    mood: int | None
    supplements: int
    checkins: int


_SUMMARY_SQL = """
with days as (select generate_series($1::date, $2::date, interval '1 day')::date as day)
select
  d.day,
  coalesce(m.kcal, 0) as kcal, coalesce(i.kcal_low, 0) as kcal_low,
  coalesce(i.kcal_high, 0) as kcal_high, coalesce(m.protein, 0) as protein,
  coalesce(m.carbs, 0) as carbs, coalesce(m.fat, 0) as fat, coalesce(m.fiber, 0) as fiber,
  coalesce(m.meal_count, 0) as meal_count, coalesce(m.meal_types, '{}') as meal_types,
  coalesce(m.unconfirmed, 0) as unconfirmed, coalesce(m.late, false) as late,
  coalesce(w.ml, 0) as water_ml,
  a.steps, a.active_minutes, a.vigorous_minutes,
  s.hours as sleep_hours, s.quality_1_5 as sleep_quality,
  wt.weight_kg, wt.trend_kg,
  coalesce(wo.types, '{}') as workouts, coalesce(t.tags, '{}') as tags,
  c.mood, coalesce(c.checkin_count, 0) as checkins, coalesce(sp.taken, 0) as supplements
from days d
left join lateral (
  select sum(kcal_total) as kcal, sum(protein_g) as protein, sum(carbs_g) as carbs,
         sum(fat_g) as fat, sum(fiber_g) as fiber, count(*) as meal_count,
         array_agg(meal_type order by eaten_at) as meal_types,
         count(*) filter (where not confirmed) as unconfirmed,
         bool_or(extract(hour from eaten_at at time zone $3) >= 21) as late
  from meals where (eaten_at at time zone $3)::date = d.day
) m on true
left join lateral (
  select sum(mi.estimate_low_kcal) as kcal_low, sum(mi.estimate_high_kcal) as kcal_high
  from meal_items mi join meals me on me.id = mi.meal_id
  where (me.eaten_at at time zone $3)::date = d.day
) i on true
left join lateral (
  select sum(ml) as ml from water where (logged_at at time zone $3)::date = d.day
) w on true
left join activity_daily a on a.date = d.day
left join sleep s on s.date = d.day
left join lateral (
  select weight_kg, trend_kg from weights
  where (measured_at at time zone $3)::date = d.day order by measured_at limit 1
) wt on true
left join lateral (
  select array_agg(type order by started_at) as types from workouts
  where (started_at at time zone $3)::date = d.day
) wo on true
left join lateral (
  select array_agg(tag order by tag) as tags from day_tags where date = d.day
) t on true
left join lateral (
  select (array_agg(mood_1_5 order by created_at desc)
            filter (where mood_1_5 is not null))[1] as mood,
         count(*) as checkin_count
  from checkins where date = d.day
) c on true
left join lateral (
  select count(*) as taken from supplements where (taken_at at time zone $3)::date = d.day
) sp on true
order by d.day
"""


async def day_summaries(
    db: Database, user_id: UUID, start: date, end: date, timezone: str
) -> list[DaySummary]:
    """One summary per local day from `start` to `end` (inclusive), empty days included."""
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(_SUMMARY_SQL, start, end, timezone)
    return [
        DaySummary(
            day=_date(row["day"]),
            kcal=_float0(row["kcal"]),
            kcal_low=_float0(row["kcal_low"]),
            kcal_high=_float0(row["kcal_high"]),
            protein_g=_float0(row["protein"]),
            carbs_g=_float0(row["carbs"]),
            fat_g=_float0(row["fat"]),
            fiber_g=_float0(row["fiber"]),
            meal_count=_int0(row["meal_count"]),
            meal_types=_strings(row["meal_types"]),
            unconfirmed_meals=_int0(row["unconfirmed"]),
            late_meal=bool(row["late"]),
            water_ml=_float0(row["water_ml"]),
            steps=_int_or_none(row["steps"]),
            active_minutes=_int_or_none(row["active_minutes"]),
            vigorous_minutes=_int_or_none(row["vigorous_minutes"]),
            sleep_hours=_float(row["sleep_hours"]),
            sleep_quality=_int_or_none(row["sleep_quality"]),
            weight_kg=_float(row["weight_kg"]),
            trend_kg=_float(row["trend_kg"]),
            workouts=_strings(row["workouts"]),
            tags=_strings(row["tags"]),
            mood=_int_or_none(row["mood"]),
            supplements=_int0(row["supplements"]),
            checkins=_int0(row["checkins"]),
        )
        for row in rows
    ]


@dataclass(frozen=True)
class LiftBest:
    exercise: str
    day: date
    best_load_kg: float


async def lift_history(db: Database, user_id: UUID, since: date, timezone: str) -> list[LiftBest]:
    """Heaviest load per exercise per day since `since` (strength progress chart)."""
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(
            "select ws.exercise, (w.started_at at time zone $2)::date as day,"
            " max(ws.load_kg) as best from workout_sets ws join workouts w on w.id = ws.workout_id"
            " where ws.load_kg is not null and (w.started_at at time zone $2)::date >= $1"
            " group by ws.exercise, day order by day",
            since,
            timezone,
        )
    return [LiftBest(str(row["exercise"]), _date(row["day"]), _float0(row["best"])) for row in rows]


async def waist_history(db: Database, user_id: UUID, timezone: str) -> list[tuple[date, float]]:
    async with db.user_scope(user_id) as scope:
        rows = await scope.fetch_all(
            "select (measured_at at time zone $1)::date as day, waist_cm from body_measures"
            " where waist_cm is not null order by measured_at",
            timezone,
        )
    return [(_date(row["day"]), _float0(row["waist_cm"])) for row in rows]


async def first_log_day(db: Database, user_id: UUID, timezone: str) -> date | None:
    async with db.user_scope(user_id) as scope:
        row = await scope.fetch_one(
            "select (min(measured_at) at time zone $1)::date as day from weights", timezone
        )
    return _date(row["day"]) if row is not None and row["day"] is not None else None


# --- Small converters -----------------------------------------------------------------


def _uuid(value: object) -> UUID:
    if isinstance(value, UUID):
        return value
    raise DatabaseError("expected a uuid")


def _date(value: object) -> date:
    if isinstance(value, date):
        return value
    raise DatabaseError("expected a date")


def _datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    raise DatabaseError("expected a timestamp")


def _int0(value: object) -> int:
    return int(_float0(value))


def _int_or_none(value: object) -> int | None:
    number = _float(value)
    return None if number is None else int(number)


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _strings(value: object) -> list[str]:
    if isinstance(value, list):
        items: list[object] = list(value)  # pyright: ignore[reportUnknownArgumentType]
        return [str(item) for item in items if item is not None]
    return []
