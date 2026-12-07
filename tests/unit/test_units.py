"""Parsing what people type into metric values, in any unit or digit style."""

from datetime import time

import pytest

from app.contracts.user import DisplayUnits
from app.services.units import (
    format_height,
    format_weight,
    parse_clock_time,
    parse_height_cm,
    parse_weight_kg,
)


@pytest.mark.parametrize(
    ("typed", "units", "expected_cm"),
    [
        ("5'7\"", "us", 170.2),
        ("5'7", "us", 170.2),
        ("5 ft 7 in", "us", 170.2),
        ("5’7″", "us", 170.2),  # curly quotes from a phone keyboard
        ("6'", "us", 182.9),
        ("67 in", "metric", 170.2),
        ("67", "us", 170.2),  # bare number in US units = inches
        ("170 cm", "us", 170.0),
        ("170", "us", 170.0),  # too big for inches -> centimetres
        ("170", "metric", 170.0),
        ("1.70 m", "us", 170.0),
        ("1.7", "metric", 170.0),
        ("۱۷۰", "metric", 170.0),  # Persian digits
    ],
)
def test_parse_height(typed: str, units: DisplayUnits, expected_cm: float) -> None:
    assert parse_height_cm(typed, units) == expected_cm


@pytest.mark.parametrize("typed", ["tall", "", "5.7", "300 cm", "2'"])
def test_parse_height_rejects_nonsense(typed: str) -> None:
    assert parse_height_cm(typed, "us") is None


@pytest.mark.parametrize(
    ("typed", "units", "expected_kg"),
    [
        ("165 lb", "metric", 74.84),
        ("165lbs", "us", 74.84),
        ("165 pounds", "us", 74.84),
        ("165", "us", 74.84),  # bare number in US units = pounds
        ("75 kg", "us", 75.0),
        ("75 kilos", "us", 75.0),
        ("75", "metric", 75.0),
        ("74.5", "metric", 74.5),
        ("۷۵", "metric", 75.0),
        ("۷۴٫۵ kg", "us", 74.5),  # Persian decimal mark
    ],
)
def test_parse_weight(typed: str, units: DisplayUnits, expected_kg: float) -> None:
    assert parse_weight_kg(typed, units) == expected_kg


@pytest.mark.parametrize("typed", ["heavy", "5 kg", "900 lb", ""])
def test_parse_weight_rejects_nonsense(typed: str) -> None:
    assert parse_weight_kg(typed, "us") is None


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("7", time(7, 0)),
        ("7am", time(7, 0)),
        ("7 am", time(7, 0)),
        ("7:30", time(7, 30)),
        ("7.30 pm", time(19, 30)),
        ("11 p.m.", time(23, 0)),
        ("12am", time(0, 0)),
        ("12pm", time(12, 0)),
        ("23:00", time(23, 0)),
        ("۲۳", time(23, 0)),
    ],
)
def test_parse_clock_time(typed: str, expected: time) -> None:
    assert parse_clock_time(typed) == expected


@pytest.mark.parametrize("typed", ["25", "7:75", "13pm", "noon-ish", ""])
def test_parse_clock_time_rejects_nonsense(typed: str) -> None:
    assert parse_clock_time(typed) is None


def test_display_formats() -> None:
    assert format_height(170.2, "us") == "5'7\""
    assert format_height(170.2, "metric") == "170 cm"
    assert format_weight(74.84, "us") == "165 lb"
    assert format_weight(74.84, "metric") == "74.8 kg"


@pytest.mark.parametrize(
    ("typed", "window_start_hour", "expected"),
    [
        ("11", 18, time(23, 0)),  # bedtime: a bare 11 means 11 pm
        ("10:30", 18, time(22, 30)),
        ("12", 18, time(0, 0)),  # bedtime "12" = midnight
        ("1", 18, time(1, 0)),  # 1 am is still bedtime
        ("7", 3, time(7, 0)),  # wake-up: a bare 7 means 7 am
        ("4:30", 12, time(16, 30)),  # afternoon check-in
        ("1", 10, time(13, 0)),  # midday check-in
        ("9", 17, time(21, 0)),  # night check-in
        ("07:00", 18, time(7, 0)),  # a leading zero is explicit 24-hour time
        ("11 am", 18, time(11, 0)),  # am/pm always wins
    ],
)
def test_bare_hours_are_read_in_the_questions_context(
    typed: str, window_start_hour: int, expected: time
) -> None:
    assert parse_clock_time(typed, window_start_hour) == expected


def test_bare_small_number_in_us_units_asks_for_a_unit() -> None:
    # "75" from someone on US units is probably kg typed by habit, not 75 lb.
    assert parse_weight_kg("75", "us") is None
    assert parse_weight_kg("75 kg", "us") == 75.0


@pytest.mark.parametrize(
    ("typed", "units", "expected_kg"),
    [("75,5", "metric", 75.5), ("75 kg.", "us", 75.0), ("۷۵ کیلو", "us", 75.0)],
)
def test_weight_accepts_commas_trailing_dots_and_persian_units(
    typed: str, units: DisplayUnits, expected_kg: float
) -> None:
    assert parse_weight_kg(typed, units) == expected_kg


def test_height_rejects_impossible_inches_and_accepts_comma_metres() -> None:
    assert parse_height_cm("5'13", "us") is None
    assert parse_height_cm("1,70", "metric") == 170.0
    assert parse_height_cm("۱۷۰ سانت", "us") == 170.0
