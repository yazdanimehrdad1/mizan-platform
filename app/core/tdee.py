"""How many calories a person burns per day (TDEE = total daily energy expenditure).

Two estimates:
* **Formula** (day one): Mifflin-St Jeor resting burn (BMR) x an activity factor.
* **Adaptive** (after >= 14 days of food logs): what you actually ate, corrected by
  how your trend weight moved. If you ate 2,000 kcal/day and the trend didn't
  move, you burn about 2,000. Each kg of trend change is counted as 7,700 kcal.
  The new estimate is blended 50/50 with the previous one to avoid jumps.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.contracts.user import ActivityLevel, Sex

# Mifflin-St Jeor (1990) activity multipliers, as commonly published.
ACTIVITY_FACTORS: dict[ActivityLevel, float] = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "very_active": 1.725,
}
KCAL_PER_KG = 7700  # energy in 1 kg of body-weight change (common approximation)
MIN_ADAPTIVE_DAYS = 14
MAX_ADAPTIVE_DAYS = 21
BLEND_WEIGHT_NEW = 0.5


def bmr_mifflin_st_jeor(*, sex: Sex, weight_kg: float, height_cm: float, age_years: int) -> float:
    """Resting calories per day (Mifflin et al., 1990)."""
    sex_offset = 5 if sex == "male" else -161
    return 10 * weight_kg + 6.25 * height_cm - 5 * age_years + sex_offset


def formula_tdee(
    *, sex: Sex, weight_kg: float, height_cm: float, age_years: int, activity: ActivityLevel
) -> float:
    bmr = bmr_mifflin_st_jeor(
        sex=sex, weight_kg=weight_kg, height_cm=height_cm, age_years=age_years
    )
    return bmr * ACTIVITY_FACTORS[activity]


@dataclass(frozen=True)
class DayEnergy:
    """One day for the adaptive estimate."""

    day: date
    kcal_in: float | None  # None (or a day without a real food log) is left out
    trend_kg: float | None  # the trend weight on this day (carried forward)


def adaptive_tdee(days: Sequence[DayEnergy], previous_estimate: float | None) -> float | None:
    """Expenditure from the last 14-21 days of logs, or None if there isn't enough data.

    TDEE = average(kcal eaten) - (trend change in kg x 7700) / number of days
    Only days with a food log count toward the average. The trend change is taken
    from the first to the last day of the window that has a trend value.
    """
    window = sorted(days, key=lambda day_energy: day_energy.day)[-MAX_ADAPTIVE_DAYS:]
    logged = [day_energy for day_energy in window if day_energy.kcal_in is not None]
    with_trend = [day_energy for day_energy in window if day_energy.trend_kg is not None]
    if len(logged) < MIN_ADAPTIVE_DAYS or len(with_trend) < 2:
        return None
    first, last = with_trend[0], with_trend[-1]
    span_days = (last.day - first.day).days
    if span_days <= 0 or first.trend_kg is None or last.trend_kg is None:
        return None
    average_intake = sum(day_energy.kcal_in or 0.0 for day_energy in logged) / len(logged)
    trend_change_kg = last.trend_kg - first.trend_kg
    estimate = average_intake - trend_change_kg * KCAL_PER_KG / span_days
    if previous_estimate is None:
        return estimate
    return BLEND_WEIGHT_NEW * estimate + (1 - BLEND_WEIGHT_NEW) * previous_estimate


def age_on(birth_date: date, today: date) -> int:
    """Whole years of age on `today`."""
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (0 if had_birthday else 1)
