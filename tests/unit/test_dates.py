"""Birth dates typed in any common way, incl. the Persian solar calendar."""

from datetime import date

import pytest

from app.services.dates import jalali_to_gregorian, parse_birth_date


@pytest.mark.parametrize(
    ("jalali", "gregorian"),
    [
        ((1369, 11, 14), (1991, 2, 3)),
        ((1370, 1, 1), (1991, 3, 21)),  # Nowruz 1370
        ((1399, 12, 30), (2021, 3, 20)),  # last day of a Jalali leap year
        ((1403, 1, 1), (2024, 3, 20)),
        ((1404, 1, 1), (2025, 3, 21)),
    ],
)
def test_jalali_to_gregorian_known_dates(
    jalali: tuple[int, int, int], gregorian: tuple[int, int, int]
) -> None:
    assert jalali_to_gregorian(*jalali) == gregorian


# The owner's real first attempts during onboarding, plus other common forms.
@pytest.mark.parametrize(
    "typed",
    [
        "Feb 03 1991",
        "Feb 3, 1991",
        "3 February 1991",
        "3rd Feb 1991",
        "1991-02-03",
        "1991/02/03",
        "1369/11/14",
        "۱۴ بهمن ۱۳۶۹",
        "۳ فوریه ۱۹۹۱",
    ],
)
def test_unambiguous_forms(typed: str) -> None:
    for month_first in (True, False):
        assert parse_birth_date(typed, month_first=month_first) == date(1991, 2, 3)


def test_all_number_dates_follow_the_users_convention() -> None:
    assert parse_birth_date("02-03-1991", month_first=True) == date(1991, 2, 3)  # US
    assert parse_birth_date("02-03-1991", month_first=False) == date(1991, 3, 2)
    # A part over 12 can only be the day, whatever the convention.
    assert parse_birth_date("13-02-1991", month_first=True) == date(1991, 2, 13)


@pytest.mark.parametrize("typed", ["31-02-1991", "1991-13-01", "hello", "Feb 1991", "1369/12/31"])
def test_impossible_or_incomplete_dates_are_rejected(typed: str) -> None:
    assert parse_birth_date(typed, month_first=True) is None
