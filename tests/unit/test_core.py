"""Hand-checked fixtures for every formula in app/core (Phase 3 "done when").

Each expected number is worked out in the comment next to it, so a reviewer can
check the arithmetic without running anything.
"""

from datetime import date, timedelta

import pytest

from app.core import signals, targets, tdee, trend_weight
from app.core.signals import DayLogging, SpikeContext
from app.core.tdee import DayEnergy
from app.core.trend_weight import WeighIn

START = date(2026, 11, 2)  # a Monday


def test_trend_moves_ten_percent_toward_each_weigh_in() -> None:
    weigh_ins = [
        WeighIn(START, 80.0),  # first weigh-in starts the trend: 80.0
        WeighIn(START, 79.0),  # same day, later: ignored (morning weight counts)
        WeighIn(START + timedelta(days=1), 81.0),  # 80 + 0.1 * (81 - 80) = 80.1
        WeighIn(START + timedelta(days=3), 79.1),  # 80.1 + 0.1 * (79.1 - 80.1) = 80.0
    ]
    trend = trend_weight.trend_by_day(weigh_ins)
    assert trend == {START: 80.0, START + timedelta(days=1): 80.1, START + timedelta(days=3): 80.0}
    # Day 2 had no weigh-in: the trend carries forward from day 1.
    assert trend_weight.trend_on(START + timedelta(days=2), trend) == 80.1
    assert trend_weight.trend_on(START - timedelta(days=1), trend) is None


def test_mifflin_st_jeor_and_activity() -> None:
    # 35 y, 170.18 cm (5'7"), 74.84 kg (165 lb), male:
    # 10*74.84 + 6.25*170.18 - 5*35 + 5 = 748.4 + 1063.625 - 175 + 5 = 1642.025
    bmr = tdee.bmr_mifflin_st_jeor(sex="male", weight_kg=74.84, height_cm=170.18, age_years=35)
    assert bmr == pytest.approx(1642.025)
    # Female: same minus 166 (the +5 becomes -161).
    female = tdee.bmr_mifflin_st_jeor(sex="female", weight_kg=74.84, height_cm=170.18, age_years=35)
    assert female == pytest.approx(1476.025)
    # Light activity: 1642.025 * 1.375 = 2257.78
    assert tdee.formula_tdee(
        sex="male", weight_kg=74.84, height_cm=170.18, age_years=35, activity="light"
    ) == pytest.approx(2257.784, abs=0.01)


def test_age_counts_whole_years() -> None:
    assert tdee.age_on(date(1991, 2, 3), date(2026, 2, 2)) == 34
    assert tdee.age_on(date(1991, 2, 3), date(2026, 2, 3)) == 35


def _days(kcal: float | None, trend_start: float, trend_end: float, count: int) -> list[DayEnergy]:
    step = (trend_end - trend_start) / (count - 1)
    return [
        DayEnergy(START + timedelta(days=offset), kcal, trend_start + step * offset)
        for offset in range(count)
    ]


def test_adaptive_tdee_from_intake_and_trend() -> None:
    # 14 days at 2000 kcal; trend 80.0 -> 79.5 over 13 days:
    # 2000 - (-0.5 * 7700) / 13 = 2000 + 296.15 = 2296.15
    days = _days(2000, 80.0, 79.5, 14)
    assert tdee.adaptive_tdee(days, None) == pytest.approx(2296.15, abs=0.01)
    # Blended 50/50 with a previous 2200: (2296.15 + 2200) / 2 = 2248.08
    assert tdee.adaptive_tdee(days, 2200) == pytest.approx(2248.08, abs=0.01)


def test_adaptive_tdee_needs_fourteen_logged_days() -> None:
    days = _days(2000, 80.0, 79.5, 14)
    days[3] = DayEnergy(days[3].day, None, days[3].trend_kg)  # one day without a food log
    assert tdee.adaptive_tdee(days, None) is None


def test_targets_for_the_master_prompt_fixture() -> None:
    # 35 y, 5'7", 165 lb (~75 kg) -> about 135 g protein/day, ~35 g/meal (MASTER_PROMPT §7).
    result = targets.daily_targets(
        tdee_kcal=2257.78, weight_kg=74.84, goal_weight_kg=68.0, sex="male", average_steps=None
    )
    # protein: 74.84 * 1.8 = 134.7 -> 135; per meal 135 / 4 = 33.75 -> 35
    assert (result.protein_g, result.protein_per_meal_g) == (135, 35)
    # deficit for 0.75%/week: 74.84 * 0.0075 * 7700 / 7 = 617.4, capped at 25% of
    # 2257.78 = 564.4 -> 2257.78 - 564.4 = 1693.3 -> 1690 kcal
    assert result.kcal == 1690
    # fiber 1690 / 1000 * 14 = 23.7 -> 24 g; water 74.84 * 35 = 2619 -> 2600 ml
    assert (result.fiber_g, result.water_ml, result.steps) == (24, 2600, 7000)


def test_calorie_floor_is_never_crossed() -> None:
    result = targets.daily_targets(
        tdee_kcal=1400, weight_kg=55, goal_weight_kg=50, sex="female", average_steps=6200
    )
    assert result.kcal == 1200  # 1400 - 25% = 1050, raised to the 1200 floor
    assert result.steps == 7000  # 6200 + 1000 = 7200 -> nearest 500


def test_no_deficit_at_maintenance_or_goal_reached() -> None:
    at_goal = targets.daily_targets(
        tdee_kcal=2400, weight_kg=70, goal_weight_kg=70, sex="male", average_steps=None
    )
    maintenance = targets.daily_targets(
        tdee_kcal=2400,
        weight_kg=80,
        goal_weight_kg=70,
        sex="male",
        average_steps=None,
        maintenance=True,
    )
    assert at_goal.kcal == maintenance.kcal == 2400
    assert at_goal.deficit_kcal == 0


def test_consistency_counts_two_food_logs_and_a_weigh_in() -> None:
    today = START + timedelta(days=6)  # Sunday; window Mon..Sun
    logs = [DayLogging(START + timedelta(days=offset), 2, True) for offset in range(5)]  # Mon-Fri
    logs.append(DayLogging(START + timedelta(days=5), 3, False))  # Sat: no weigh-in
    logs.append(DayLogging(today, 1, True))  # Sun: only one food log
    result = signals.consistency(logs, today)
    assert result.overall == pytest.approx(5 / 7)
    assert (result.weekdays, result.weekend) == (1.0, 0.0)


def test_plateau_needs_flat_trend_and_good_logging() -> None:
    # 0.1% of 80 kg = 0.08 kg
    assert signals.is_plateau(80.05, 80.0, 0.9)
    assert not signals.is_plateau(80.2, 80.0, 0.9)  # moved 0.2 kg
    assert not signals.is_plateau(80.05, 80.0, 0.5)  # flat, but logging too patchy


def test_spike_lists_likely_causes() -> None:
    context = SpikeContext(
        frozenset({"high_salt"}), hard_training=True, late_meal=False, high_carb=False
    )
    # 80 * 1.01 = 80.8: 81.0 is a spike, 80.5 is not
    assert signals.spike_causes(81.0, 80.0, context) == ["high_salt", "hard_training"]
    assert signals.spike_causes(80.5, 80.0, context) is None


def test_sleep_eating_pattern() -> None:
    sleep = {START + timedelta(days=offset): (5.0 if offset < 3 else 7.5) for offset in range(7)}
    kcal = {START + timedelta(days=offset): (2400 if offset < 3 else 2000) for offset in range(7)}
    pattern = signals.sleep_eating_pattern(sleep, kcal)
    assert pattern == signals.SleepEatingPattern(3, 2400, 2000)
    # Less than 10% apart: no pattern claimed.
    kcal_close = {day: 2100 if day < START + timedelta(days=3) else 2000 for day in kcal}
    assert signals.sleep_eating_pattern(sleep, kcal_close) is None


def test_streaks() -> None:
    logged = {START + timedelta(days=offset) for offset in range(7)}
    assert signals.logging_streak(logged, START + timedelta(days=6)) == 7
    # Nothing logged yet today: yesterday's streak still counts.
    assert signals.logging_streak(logged, START + timedelta(days=7)) == 7
    assert signals.streak_milestone(7) == 7
    assert signals.streak_milestone(8) is None
