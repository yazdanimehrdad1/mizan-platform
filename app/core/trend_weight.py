"""Trend weight: a smoothed weight that ignores day-to-day water swings.

An exponential moving average (EMA) of daily morning weights:

    trend_today = trend_yesterday + ALPHA * (scale_today - trend_yesterday)

With ALPHA = 0.1 each new weigh-in moves the trend 10% of the way toward it, so a
salty dinner that adds 1 kg on the scale moves the trend only 0.1 kg. A day with
no weigh-in leaves the trend where it was ("carry forward").
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

ALPHA = 0.1


@dataclass(frozen=True)
class WeighIn:
    day: date  # the local calendar day of the weigh-in
    weight_kg: float


def trend_by_day(weigh_ins: Sequence[WeighIn], alpha: float = ALPHA) -> dict[date, float]:
    """The trend value on every day that has a weigh-in.

    Several weigh-ins on one day: the first one counts (the morning weight).
    The very first weigh-in starts the trend at its own value.
    """
    first_per_day: dict[date, float] = {}
    for weigh_in in weigh_ins:
        first_per_day.setdefault(weigh_in.day, weigh_in.weight_kg)

    trend: float | None = None
    result: dict[date, float] = {}
    for day in sorted(first_per_day):
        scale_weight = first_per_day[day]
        trend = scale_weight if trend is None else trend + alpha * (scale_weight - trend)
        result[day] = round(trend, 2)
    return result


def trend_on(day: date, trend_days: dict[date, float]) -> float | None:
    """The trend on `day`, carried forward from the last weigh-in on or before it."""
    earlier_days = [trend_day for trend_day in trend_days if trend_day <= day]
    if not earlier_days:
        return None
    return trend_days[max(earlier_days)]
