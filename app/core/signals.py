"""Signals the coach reacts to: logging consistency, plateaus, weight spikes, patterns.

All pure: the orchestrator reads the logs, passes plain numbers in, and stores
what comes out in `insights`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean

# --- Consistency ---------------------------------------------------------------
MIN_FOOD_LOGS_PER_DAY = 2
LOW_CONSISTENCY = 0.5  # below this the coach simplifies its asks (photos only)


@dataclass(frozen=True)
class DayLogging:
    day: date
    food_logs: int
    weighed_in: bool


@dataclass(frozen=True)
class Consistency:
    overall: float  # 0..1 over the last 7 days
    weekdays: float | None  # None when the window has no such days
    weekend: float | None


def consistency(days: Sequence[DayLogging], today: date) -> Consistency:
    """Share of the last 7 days (incl. today) with >= 2 food logs AND a weigh-in."""
    window_start = today - timedelta(days=6)
    by_day = {day_log.day: day_log for day_log in days}
    good_weekdays: list[bool] = []
    good_weekend: list[bool] = []
    for offset in range(7):
        day = window_start + timedelta(days=offset)
        day_log = by_day.get(day)
        good = (
            day_log is not None
            and day_log.food_logs >= MIN_FOOD_LOGS_PER_DAY
            and day_log.weighed_in
        )
        (good_weekend if day.weekday() >= 5 else good_weekdays).append(good)

    def share(flags: list[bool]) -> float | None:
        return sum(flags) / len(flags) if flags else None

    return Consistency(
        overall=(sum(good_weekdays) + sum(good_weekend)) / 7,
        weekdays=share(good_weekdays),
        weekend=share(good_weekend),
    )


# --- Plateau ---------------------------------------------------------------------
PLATEAU_DAYS = 14
PLATEAU_MAX_CHANGE_SHARE = 0.001  # trend moved less than 0.1% of body weight
PLATEAU_MIN_CONSISTENCY = 0.8


def is_plateau(
    trend_two_weeks_ago: float | None, trend_today: float | None, logging_consistency: float
) -> bool:
    """Flat trend for 14 days while logging well (so it's real, not missing data)."""
    if trend_two_weeks_ago is None or trend_today is None:
        return False
    change = abs(trend_today - trend_two_weeks_ago)
    return (
        change < trend_today * PLATEAU_MAX_CHANGE_SHARE
        and logging_consistency >= PLATEAU_MIN_CONSISTENCY
    )


# --- Weight spike ------------------------------------------------------------------
SPIKE_SHARE = 0.01  # scale more than 1% above trend


@dataclass(frozen=True)
class SpikeContext:
    """What happened yesterday that could explain extra water weight."""

    tags: frozenset[str]  # day_tags of yesterday/today: high_salt, alcohol, period...
    hard_training: bool
    late_meal: bool  # a meal logged after 21:00 yesterday
    high_carb: bool


def spike_causes(
    scale_kg: float, trend_kg: float | None, context: SpikeContext
) -> list[str] | None:
    """None if this weigh-in isn't a spike; otherwise the likely causes (maybe empty).

    Causes are fixed keys the coach turns into one line: "high_salt", "alcohol",
    "period", "hard_training", "late_meal", "high_carb".
    """
    if trend_kg is None or scale_kg <= trend_kg * (1 + SPIKE_SHARE):
        return None
    causes = [tag for tag in ("high_salt", "alcohol", "period") if tag in context.tags]
    if context.hard_training:
        causes.append("hard_training")
    if context.late_meal:
        causes.append("late_meal")
    if context.high_carb:
        causes.append("high_carb")
    return causes


# --- Patterns ------------------------------------------------------------------------
SHORT_SLEEP_HOURS = 6.0
MIN_SAMPLES = 3
MIN_DIFFERENCE_SHARE = 0.10


@dataclass(frozen=True)
class SleepEatingPattern:
    short_sleep_nights: int
    kcal_after_short_sleep: int
    kcal_after_normal_sleep: int


def sleep_eating_pattern(
    sleep_hours: Mapping[date, float], kcal_by_day: Mapping[date, float]
) -> SleepEatingPattern | None:
    """ "On nights you slept under 6 h, you ate more the next day" - if the data shows it.

    `sleep_hours[d]` is the night ending on the morning of `d`, so it is compared
    with what was eaten on `d`. Needs >= 3 days on each side and >= 10% difference.
    """
    after_short: list[float] = []
    after_normal: list[float] = []
    for day, hours in sleep_hours.items():
        eaten = kcal_by_day.get(day)
        if eaten is None:
            continue
        (after_short if hours < SHORT_SLEEP_HOURS else after_normal).append(eaten)
    if len(after_short) < MIN_SAMPLES or len(after_normal) < MIN_SAMPLES:
        return None
    short_mean, normal_mean = mean(after_short), mean(after_normal)
    if short_mean < normal_mean * (1 + MIN_DIFFERENCE_SHARE):
        return None
    return SleepEatingPattern(
        short_sleep_nights=len(after_short),
        kcal_after_short_sleep=round(short_mean),
        kcal_after_normal_sleep=round(normal_mean),
    )


# --- Streaks and records ------------------------------------------------------------------


def logging_streak(logged_days: set[date], today: date) -> int:
    """Consecutive days up to today (or yesterday, if today has nothing yet) with a log."""
    day = today if today in logged_days else today - timedelta(days=1)
    streak = 0
    while day in logged_days:
        streak += 1
        day -= timedelta(days=1)
    return streak


STREAK_MILESTONES = (7, 14, 30, 60, 100, 200, 365)


def streak_milestone(streak: int) -> int | None:
    """The milestone reached exactly today, if any (celebrate once, not every day)."""
    return streak if streak in STREAK_MILESTONES else None
