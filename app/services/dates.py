"""Understand a birth date however it's typed. Pure functions: no I/O.

Accepted, among others:
  1991-02-03 · 1991/02/03 · Feb 3 1991 · 3 February, 1991 · 02-03-1991 · 03.02.1991
  ۳ فوریه ۱۹۹۱ (Persian names of Gregorian months)
  1369/11/14 · ۱۴ بهمن ۱۳۶۹ (Persian solar / Jalali calendar, converted to Gregorian)

For an all-numbers date like 02-03-1991 where either part could be the month,
`month_first` decides (True for US users: Feb 3; False otherwise: 2 March). The
onboarding summary shows the date back, so a wrong guess is easy to spot and fix.
"""

import re
from datetime import date

from app.services.units import normalize

# Years below this are treated as Persian solar (Jalali) years: 1369 -> 1990/91.
_JALALI_YEAR_LIMIT = 1500

_GREGORIAN_MONTHS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
    # Persian names of the Gregorian months
    "ژانویه": 1,
    "فوریه": 2,
    "مارس": 3,
    "آوریل": 4,
    "مه": 5,
    "می": 5,
    "ژوئن": 6,
    "ژوئیه": 7,
    "جولای": 7,
    "اوت": 8,
    "اگوست": 8,
    "سپتامبر": 9,
    "اکتبر": 10,
    "نوامبر": 11,
    "دسامبر": 12,
}
_JALALI_MONTHS = {
    "فروردین": 1,
    "اردیبهشت": 2,
    "خرداد": 3,
    "تیر": 4,
    "مرداد": 5,
    "شهریور": 6,
    "مهر": 7,
    "آبان": 8,
    "آذر": 9,
    "دی": 10,
    "بهمن": 11,
    "اسفند": 12,
    "farvardin": 1,
    "ordibehesht": 2,
    "khordad": 3,
    "tir": 4,
    "mordad": 5,
    "shahrivar": 6,
    "mehr": 7,
    "aban": 8,
    "azar": 9,
    "dey": 10,
    "bahman": 11,
    "esfand": 12,
}


def parse_birth_date(text: str, *, month_first: bool) -> date | None:
    """A date from free text, or None if it can't be read as a real calendar date."""
    cleaned = normalize(text).replace(",", " ")
    cleaned = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", cleaned)  # "3rd" -> "3"
    tokens = [token for token in re.split(r"[\s/.\-]+", cleaned) if token]
    if len(tokens) != 3:
        return None

    named = [token for token in tokens if not token.isdigit()]
    if len(named) == 1:
        return _from_month_name(tokens, named[0])
    if named:
        return None
    first, second, third = (int(token) for token in tokens)
    if len(tokens[0]) == 4:  # year first: Y-M-D
        return _build(first, second, third)
    if len(tokens[2]) == 4:  # year last: D-M-Y or M-D-Y
        if first > 12:
            month, day = second, first
        elif second > 12:
            month, day = first, second
        else:
            month, day = (first, second) if month_first else (second, first)
        return _build(third, month, day)
    return None


def _from_month_name(tokens: list[str], month_name: str) -> date | None:
    numbers = [int(token) for token in tokens if token.isdigit()]
    if len(numbers) != 2:
        return None
    year = max(numbers)  # the year is the big number, wherever it was typed
    day = min(numbers)
    if month_name in _JALALI_MONTHS:
        return _build(year, _JALALI_MONTHS[month_name], day) if year < _JALALI_YEAR_LIMIT else None
    month = _GREGORIAN_MONTHS.get(month_name)
    return _build(year, month, day) if month is not None else None


def _build(year: int, month: int, day: int) -> date | None:
    if year < _JALALI_YEAR_LIMIT:
        if not (1 <= month <= 12 and 1 <= day <= (31 if month <= 6 else 30)):
            return None
        year, month, day = jalali_to_gregorian(year, month, day)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def jalali_to_gregorian(
    jalali_year: int, jalali_month: int, jalali_day: int
) -> tuple[int, int, int]:
    """Convert a Persian solar (Jalali) date to Gregorian (year, month, day).

    The standard arithmetic conversion (as used by the widely used `jdf` / jalaali
    algorithms): count days since a fixed epoch, then walk Gregorian 400/100/4-year cycles.
    """
    shifted_year = jalali_year + 1595
    days = (
        -355668
        + 365 * shifted_year
        + (shifted_year // 33) * 8
        + ((shifted_year % 33) + 3) // 4
        + jalali_day
        + ((jalali_month - 1) * 31 if jalali_month < 7 else (jalali_month - 7) * 30 + 186)
    )
    year = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        year += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    year += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        year += (days - 1) // 365
        days = (days - 1) % 365
    day = days + 1
    is_leap = (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
    month_lengths = [31, 29 if is_leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    month = 1
    for length in month_lengths:
        if day <= length:
            break
        day -= length
        month += 1
    return year, month, day
