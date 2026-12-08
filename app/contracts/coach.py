"""Contracts for the Coach, Analyst and Reporter agents (MASTER_PROMPT §4).

`DayContext` / `WeekContext` are what the orchestrator builds from the database
and sends in; `CoachMessage` / `WeeklyAnalysis` are what comes back.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.contracts.logging import Contract
from app.contracts.user import Language

CoachTask = Literal[
    "morning",
    "midday_nudge",
    "afternoon",
    "night_wrapup",
    "weekly_report",
    "plateau_explainer",
    "weight_spike_explainer",
    "question",
    "menu_pick",
]


class CoachMessage(Contract):
    language: Language
    text: str = Field(min_length=1, max_length=2400)
    word_count: int = Field(ge=0)
    attach_chart: Literal["trend_weight", "calories_protein", "steps", "sleep", "water"] | None = (
        None
    )
    voice_ok: bool = False


class WeeklyAnalysis(Contract):
    """The Analyst's read of the week. Numbers come from our code; this adds meaning."""

    headline: str = Field(max_length=160)
    went_well: list[str] = Field(max_length=3)
    fell_short: list[str] = Field(max_length=3)
    patterns: list[str] = Field(default_factory=list[str], max_length=3)
    plateau_note: str | None = Field(default=None, max_length=300)
    target_change_reason: str = Field(max_length=300)
    focus_next_week: str = Field(max_length=200)


# --- Context the orchestrator builds (sent as JSON inside the prompt) -------------------


class TargetsView(BaseModel):
    kcal: int
    protein_g: int
    protein_per_meal_g: int
    fiber_g: int
    water_ml: int
    steps: int


class DayTotals(BaseModel):
    date: str
    kcal: float
    kcal_low: float
    kcal_high: float
    protein_g: float
    fiber_g: float
    water_ml: float
    steps: int | None
    sleep_hours: float | None
    sleep_quality: int | None
    weight: str | None  # already formatted in the user's units
    meals_logged: list[str]  # meal types, in order
    workouts: list[str]
    tags: list[str]


class DayContext(BaseModel):
    """Compact context for one Coach call: today + a 7-day summary, not raw history."""

    language: Language
    display_units: Literal["us", "metric"]
    name: str
    local_time: str
    weekday: str
    targets: TargetsView | None
    today: DayTotals
    yesterday: DayTotals | None
    last_7_days_avg_kcal: float | None
    trend_weight: str | None
    trend_change_7d: str | None
    goal_weight: str | None
    streak_days: int
    consistency_pct: int
    simplify: bool  # consistency is low: ask for photos only, keep it light
    conditions_or_medications: bool
    extra: dict[str, str] = Field(default_factory=dict[str, str])


class WeekContext(BaseModel):
    language: Language
    display_units: Literal["us", "metric"]
    name: str
    days: list[DayTotals]
    targets: TargetsView | None
    next_targets: TargetsView | None
    trend_start: str | None
    trend_end: str | None
    consistency_pct: int
    weekend_consistency_pct: int | None
    tdee_method: Literal["formula", "adaptive"]
    tdee_kcal: int
    plateau: bool
    patterns: list[str]
    goal_weight: str | None
