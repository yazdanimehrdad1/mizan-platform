"""Glue between the database and the pure core: targets and the Coach's day context.

The core (`app/core`) does the math on plain numbers; this module reads what it
needs from the database, calls the core, and stores the results.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from app.contracts.coach import DayContext, DayTotals, TargetsView
from app.contracts.user import Profile, User
from app.core import signals, targets, tdee
from app.core.trend_weight import trend_on
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.coaching import StoredTargets
from app.db.database import Database
from app.db.logs import DaySummary
from app.services.units import format_volume, format_weight


def week_start(day: date) -> date:
    """Targets run Monday-Sunday; the new week's targets are set on Sunday night."""
    return day - timedelta(days=day.weekday())


async def formula_targets(
    db: Database, user: User, profile: Profile, today: date
) -> StoredTargets | None:
    """Day-one targets from the Mifflin-St Jeor formula; None if the profile is incomplete."""
    weight_kg = await logs_repo.latest_trend_kg(db, user.id) or await users_repo.latest_weight_kg(
        db, user.id
    )
    if (
        weight_kg is None
        or profile.sex is None
        or profile.height_cm is None
        or profile.birth_date is None
        or profile.activity_level is None
    ):
        return None
    expenditure = tdee.formula_tdee(
        sex=profile.sex,
        weight_kg=weight_kg,
        height_cm=profile.height_cm,
        age_years=tdee.age_on(profile.birth_date, today),
        activity=profile.activity_level,
    )
    return _stored(
        targets.daily_targets(
            tdee_kcal=expenditure,
            weight_kg=weight_kg,
            goal_weight_kg=profile.goal_weight_kg,
            sex=profile.sex,
            average_steps=None,
        ),
        week=week_start(today),
        method="formula",
        tdee_kcal=expenditure,
    )


async def current_targets(db: Database, user: User, today: date) -> StoredTargets | None:
    """Targets in force today; computed from the formula (and saved) the first time."""
    stored = await coaching_repo.targets_for(db, user.id, today)
    if stored is not None:
        return stored
    profile = await users_repo.get_profile(db, user.id)
    fresh = await formula_targets(db, user, profile, today)
    if fresh is not None:
        await coaching_repo.save_targets(db, user.id, fresh)
    return fresh


@dataclass(frozen=True)
class Retarget:
    targets: StoredTargets
    plateau: bool
    previous: StoredTargets | None


async def next_week_targets(db: Database, user: User, today: date) -> Retarget | None:
    """Sunday night: next week's targets from the last 21 days (adaptive when possible)."""
    profile = await users_repo.get_profile(db, user.id)
    previous = await coaching_repo.targets_for(db, user.id, today)
    days = await logs_repo.day_summaries(
        db, user.id, today - timedelta(days=tdee.MAX_ADAPTIVE_DAYS - 1), today, user.timezone
    )
    weight_kg = await logs_repo.latest_trend_kg(db, user.id) or await users_repo.latest_weight_kg(
        db, user.id
    )
    if weight_kg is None or profile.sex is None:
        return None
    trend_days = {day.day: day.trend_kg for day in days if day.trend_kg is not None}
    energy_days = [
        tdee.DayEnergy(
            day.day,
            day.kcal if day.meal_count >= signals.MIN_FOOD_LOGS_PER_DAY else None,
            trend_on(day.day, trend_days),
        )
        for day in days
    ]
    previous_tdee = previous.tdee_kcal if previous else None
    adaptive = tdee.adaptive_tdee(energy_days, previous_tdee)
    method = "adaptive" if adaptive is not None else "formula"
    expenditure = adaptive
    if expenditure is None:
        formula = await formula_targets(db, user, profile, today)
        if formula is None or formula.tdee_kcal is None:
            return None
        expenditure = float(formula.tdee_kcal)

    consistency = signals.consistency(_logging(days), today).overall
    trend_now = trend_on(today, trend_days)
    trend_before = trend_on(today - timedelta(days=signals.PLATEAU_DAYS), trend_days)
    plateau = signals.is_plateau(trend_before, trend_now, consistency)
    steps = [day.steps for day in days[-7:] if day.steps is not None]
    result = targets.daily_targets(
        tdee_kcal=expenditure,
        weight_kg=weight_kg,
        goal_weight_kg=profile.goal_weight_kg,
        sex=profile.sex,
        average_steps=sum(steps) / len(steps) if len(steps) >= 4 else None,
    )
    stored = _stored(
        result, week=week_start(today) + timedelta(days=7), method=method, tdee_kcal=expenditure
    )
    await coaching_repo.save_targets(db, user.id, stored)
    return Retarget(stored, plateau, previous)


def _stored(
    result: targets.DailyTargets, *, week: date, method: str, tdee_kcal: float
) -> StoredTargets:
    return StoredTargets(
        week_start=week,
        kcal=result.kcal,
        protein_g=result.protein_g,
        protein_per_meal_g=result.protein_per_meal_g,
        fiber_g=result.fiber_g,
        water_ml=result.water_ml,
        steps=result.steps,
        method="adaptive" if method == "adaptive" else "formula",
        tdee_kcal=round(tdee_kcal),
    )


def _logging(days: list[DaySummary]) -> list[signals.DayLogging]:
    return [signals.DayLogging(day.day, day.meal_count, day.weight_kg is not None) for day in days]


def targets_view(stored: StoredTargets | None) -> TargetsView | None:
    if stored is None:
        return None
    return TargetsView(
        kcal=stored.kcal,
        protein_g=stored.protein_g,
        protein_per_meal_g=stored.protein_per_meal_g,
        fiber_g=stored.fiber_g,
        water_ml=stored.water_ml,
        steps=stored.steps,
    )


def day_totals(day: DaySummary, user: User) -> DayTotals:
    return DayTotals(
        date=day.day.isoformat(),
        kcal=round(day.kcal),
        kcal_low=round(day.kcal_low),
        kcal_high=round(day.kcal_high),
        protein_g=round(day.protein_g),
        fiber_g=round(day.fiber_g),
        water_ml=round(day.water_ml),
        steps=day.steps,
        sleep_hours=day.sleep_hours,
        sleep_quality=day.sleep_quality,
        weight=format_weight(day.weight_kg, user.display_units) if day.weight_kg else None,
        meals_logged=day.meal_types,
        workouts=day.workouts,
        tags=day.tags,
    )


@dataclass(frozen=True)
class DayPicture:
    """Everything the scheduler and coach need about a user's day, read once."""

    context: DayContext
    today: DaySummary
    week: list[DaySummary]  # the last 7 days, today last
    targets: StoredTargets | None
    profile: Profile
    streak: int


async def day_picture(
    db: Database, user: User, now_local: datetime, extra: dict[str, str] | None = None
) -> DayPicture:
    today = now_local.date()
    profile = await users_repo.get_profile(db, user.id)
    stored = await current_targets(db, user, today)
    history = await logs_repo.day_summaries(
        db, user.id, today - timedelta(days=29), today, user.timezone
    )
    week = history[-7:]
    today_summary, yesterday = history[-1], history[-2]
    logged_days = {day.day for day in history if day.meal_count > 0}
    streak = signals.logging_streak(logged_days, today)
    consistency = signals.consistency(_logging(week), today)
    trend_days = {day.day: day.trend_kg for day in history if day.trend_kg is not None}
    trend_now = trend_on(today, trend_days)
    trend_week_ago = trend_on(today - timedelta(days=7), trend_days)
    logged_kcal = [day.kcal for day in week[:-1] if day.meal_count > 0]
    units = user.display_units
    change = None
    if trend_now is not None and trend_week_ago is not None:
        delta = trend_now - trend_week_ago
        sign = "+" if delta >= 0 else "-"
        change = (
            sign + format_weight(abs(delta), units)
            if units == "metric"
            else (f"{sign}{abs(delta) / 0.45359237:.1f} lb")
        )
    context = DayContext(
        language=user.language,
        display_units=units,
        name=user.name or "",
        local_time=now_local.strftime("%H:%M"),
        weekday=now_local.strftime("%A"),
        targets=targets_view(stored),
        today=day_totals(today_summary, user),
        yesterday=day_totals(yesterday, user),
        last_7_days_avg_kcal=round(sum(logged_kcal) / len(logged_kcal)) if logged_kcal else None,
        trend_weight=format_weight(trend_now, units) if trend_now else None,
        trend_change_7d=change,
        goal_weight=format_weight(profile.goal_weight_kg, units)
        if profile.goal_weight_kg
        else None,
        streak_days=streak,
        consistency_pct=round(consistency.overall * 100),
        simplify=consistency.overall < signals.LOW_CONSISTENCY and len(logged_days) >= 3,
        conditions_or_medications=bool(profile.conditions or profile.medications),
        extra={
            "water_so_far": format_volume(today_summary.water_ml, units),
            **(extra or {}),
        },
    )
    return DayPicture(context, today_summary, week, stored, profile, streak)


async def user_ids_for_scheduler(db: Database) -> list[UUID]:
    return await db.scheduled_user_ids()
