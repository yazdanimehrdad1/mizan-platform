"""Pure pieces added in Phases 2-7: unit conversion of LLM amounts, the scheduler's
decisions, the USDA response parser, word limits and chart rendering."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.contracts.coach import CoachMessage
from app.contracts.user import Slot
from app.core.scheduler import (
    Action,
    DayFacts,
    Remind,
    SendSlot,
    Skip,
    SlotRecord,
    decide,
    in_dnd,
    reminders_used,
)
from app.services import charts
from app.services.units import format_weight, length_to_cm, mass_to_kg, volume_to_ml
from app.services.usda import first_usable_food
from app.telegram.intake import enforce_word_limit, word_limit_check

LOCAL = ZoneInfo("America/Los_Angeles")
SLOTS: dict[Slot, time] = {
    "morning": time(8, 0),
    "midday": time(12, 30),
    "afternoon": time(16, 30),
    "night": time(21, 0),
}
NOTHING_LOGGED = DayFacts(
    sleep_logged=False,
    weighed_in=False,
    meal_types=(),
    water_ml=0,
    water_target_ml=2600,
    steps_known=False,
    workout_logged=False,
)


def at(hour: int, minute: int = 0, day: int = 8) -> datetime:  # 2026-12-08 is a Tuesday
    return datetime(2026, 12, day, hour, minute, tzinfo=LOCAL)


def run(
    now: datetime,
    facts: DayFacts = NOTHING_LOGGED,
    records: dict[str, SlotRecord] | None = None,
    daily_reminders: int = 6,  # high, so tests of other rules aren't cut by the budget
) -> Action | None:
    return decide(
        now=now,
        slots=SLOTS,
        dnd_start=time(22, 30),
        dnd_end=time(6, 30),
        facts=facts,
        records=records or {},
        daily_reminders=daily_reminders,
    )


# --- Units the LLM reports, converted by code (D-024) ----------------------------------


@pytest.mark.parametrize(
    ("value", "unit", "expected_ml"),
    [
        (2, "glass", 500),
        (1, "bottle", 500),
        (16, "fl_oz", 473.2),
        (1.5, "l", 1500),
        (1, "cup", 240),
    ],
)
def test_volumes_to_ml(value: float, unit: str, expected_ml: float) -> None:
    assert volume_to_ml(value, unit) == pytest.approx(expected_ml, abs=0.1)  # pyright: ignore[reportArgumentType]


def test_mass_and_length() -> None:
    assert mass_to_kg(135, "lb") == pytest.approx(61.235, abs=0.001)
    assert mass_to_kg(11, "st") == pytest.approx(69.853, abs=0.001)
    assert length_to_cm(34, "in") == pytest.approx(86.36)


def test_pounds_show_one_decimal_only_when_needed() -> None:
    assert format_weight(74.84, "us") == "165 lb"
    assert format_weight(74.62, "us") == "164.5 lb"
    assert format_weight(74.62, "metric") == "74.6 kg"


# --- Scheduler decisions -----------------------------------------------------------------


def test_nothing_before_the_first_slot_or_inside_dnd() -> None:
    assert run(at(7, 59)) is None
    assert run(at(23, 0)) is None
    assert in_dnd(time(2, 0), time(22, 30), time(6, 30))
    assert not in_dnd(time(12, 0), time(22, 30), time(6, 30))


def test_morning_asks_sleep_then_weight_then_nothing() -> None:
    assert run(at(8, 0)) == SendSlot("morning", "sleep", coach_task="morning")
    slept = replace(NOTHING_LOGGED, sleep_logged=True)
    assert run(at(8, 0), slept) == SendSlot("morning", "weight", coach_task="morning")
    both = replace(slept, weighed_in=True)
    assert run(at(8, 0), both) == SendSlot("morning", None, coach_task="morning")


def test_monday_morning_and_sunday_night_add_the_reports() -> None:
    monday = run(at(8, 0, day=7))
    assert isinstance(monday, SendSlot) and monday.weekly_report
    earlier = ("morning", "midday", "afternoon")
    sent_today = {slot: SlotRecord("answered", None, None, None) for slot in earlier}
    sunday = run(at(21, 0, day=13), records=sent_today)
    assert isinstance(sunday, SendSlot) and sunday.weekly_summary


def test_midday_never_asks_to_confirm_a_logged_meal() -> None:
    # Meals are saved without a confirmation step (D-036): a logged lunch moves on to water.
    morning_done = {"morning": SlotRecord("answered", "sleep", at(8), None)}
    facts = replace(NOTHING_LOGGED, meal_types=("lunch",))
    assert run(at(12, 30), facts, morning_done) == SendSlot("midday", "water")


def test_the_daily_budget_counts_check_ins_and_reminders() -> None:
    sent = {
        "morning": SlotRecord("sent", "sleep", at(8), at(9, 30)),  # check-in + its reminder
        "midday": SlotRecord("sent", "water", at(12, 30), None),
    }
    assert reminders_used(sent) == 3
    # Budget 3 is used up: no afternoon check-in, no midday reminder...
    assert run(at(16, 30), records=sent, daily_reminders=3) == Skip("afternoon", "budget")
    skipped = {**sent, "afternoon": SlotRecord("skipped", "budget", None, None)}
    assert run(at(14, 30), records=sent, daily_reminders=3) is None
    # ...but the night wrap-up still goes out.
    night = run(at(21, 0), records=skipped, daily_reminders=3)
    assert isinstance(night, SendSlot) and night.slot == "night"


def test_a_reminder_needs_room_in_the_budget_and_skips_do_not_count() -> None:
    sent = {"morning": SlotRecord("sent", "sleep", at(8), None)}
    assert run(at(9, 30), records=sent, daily_reminders=2) == Remind("morning", "sleep")
    assert run(at(9, 30), records=sent, daily_reminders=1) is None
    skipped = {**sent, "midday": SlotRecord("skipped", "all_logged", None, None)}
    assert reminders_used(skipped) == 1


def test_a_fully_logged_slot_is_skipped_with_a_reason() -> None:
    morning_done = {"morning": SlotRecord("answered", "sleep", at(8), None)}
    facts = replace(NOTHING_LOGGED, meal_types=("lunch",), water_ml=1500)
    assert run(at(12, 30), facts, morning_done) == Skip("midday", "all_logged")


def test_a_slot_missed_by_more_than_three_hours_is_skipped() -> None:
    assert run(at(11, 30)) == Skip("morning", "missed")


def test_one_reminder_after_90_minutes_and_never_twice() -> None:
    sent = {"morning": SlotRecord("sent", "sleep", at(8), None)}
    assert run(at(9, 0), records=sent) is None
    assert run(at(9, 30), records=sent) == Remind("morning", "sleep")
    reminded = {"morning": SlotRecord("sent", "sleep", at(8), at(9, 30))}
    assert run(at(10, 30), records=reminded) is None


def test_no_reminder_when_the_next_slot_is_close() -> None:
    sent = {
        "morning": SlotRecord("answered", "sleep", at(8), None),
        "midday": SlotRecord("sent", "water", at(12, 30), None),
    }
    assert run(at(16, 10), records=sent) is None  # afternoon (16:30) is 20 min away


def test_no_reminder_once_the_answer_was_logged_another_way() -> None:
    # Asked for steps at 16:30; the watch synced them at 17:00 (Apple Health).
    sent = {
        "morning": SlotRecord("answered", "sleep", at(8), None),
        "midday": SlotRecord("skipped", "all_logged", None, None),
        "afternoon": SlotRecord("sent", "steps", at(16, 30), None),
    }
    synced = replace(NOTHING_LOGGED, steps_known=True, workout_logged=True)
    assert run(at(18, 0), NOTHING_LOGGED, sent) == Remind("afternoon", "steps")
    assert run(at(18, 0), synced, sent) is None


def test_slots_go_by_clock_time_not_by_name() -> None:
    # Someone set "morning" to 13:00, after "midday" at 12:00.
    slots: dict[Slot, time] = {**SLOTS, "morning": time(13, 0), "midday": time(12, 0)}
    action = decide(
        now=at(12, 5),
        slots=slots,
        dnd_start=time(22, 30),
        dnd_end=time(6, 30),
        facts=NOTHING_LOGGED,
        records={},
    )
    assert isinstance(action, SendSlot) and action.slot == "midday"


# --- USDA response parsing ------------------------------------------------------------------


def test_usda_parser_takes_the_first_food_with_energy() -> None:
    body = {
        "foods": [
            {
                "fdcId": 1,
                "description": "no energy",
                "foodNutrients": [{"nutrientId": 1003, "value": 5}],
            },
            {
                "fdcId": 2,
                "description": "Egg, scrambled",
                "foodNutrients": [
                    {"nutrientId": 2047, "value": 149},  # Atwater general energy
                    {"nutrientId": 1003, "value": 10},
                    {"nutrientId": 1005, "value": 1.6},
                    {"nutrientId": 1004, "value": 11},
                ],
            },
        ]
    }
    food = first_usable_food(body)
    assert food is not None
    assert (food.fdc_id, food.kcal_per_100g, food.protein_per_100g) == (2, 149, 10)
    assert food.fiber_per_100g == 0  # missing nutrients count as zero


def test_usda_parser_survives_odd_bodies() -> None:
    assert first_usable_food({"foods": []}) is None
    assert first_usable_food({"foods": "nope"}) is None
    assert first_usable_food(None) is None


# --- Message length rules (CLAUDE.md non-negotiable 2) -----------------------------------------


def test_word_limits_are_checked_and_enforced() -> None:
    check = word_limit_check("night_wrapup")
    short = CoachMessage(language="en", text="Nice day.", word_count=2)
    good = CoachMessage(language="en", text=" ".join(["ok"] * 45), word_count=45)
    assert check(short) is not None
    assert check(good) is None
    long_text = "\n".join(["one two three four five six seven eight nine ten"] * 10)
    cut = enforce_word_limit(long_text, "night_wrapup")
    assert len(cut.split()) <= 60 and cut.endswith("ten")  # cut at a line end


# --- Charts -------------------------------------------------------------------------------------


def test_charts_render_png_and_gif() -> None:
    days = [date(2026, 12, 1) + timedelta(days=offset) for offset in range(7)]
    trend = charts.trend_weight_chart(
        [charts.DayPoint(day, 75.0 - offset * 0.1) for offset, day in enumerate(days)],
        [charts.DayPoint(day, 75.0 - offset * 0.05) for offset, day in enumerate(days)],
        "us",
        65.0,
    )
    food = charts.calories_protein_chart(days, [1700.0] * 7, [120.0] * 7, 1690, 135)
    gif = charts.celebration_gif("7 days!")
    assert trend[:4] == food[:4] == b"\x89PNG"
    assert gif[:4] == b"GIF8"
