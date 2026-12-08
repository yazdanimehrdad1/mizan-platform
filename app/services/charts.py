"""Charts as PNG bytes (and celebration GIFs), drawn with matplotlib. Pure: no DB, no network.

Style (.claude/skills/render-chart): phone-first 1080x1080, big fonts, one finding
per chart with the finding as the title, targets as a dashed line, raw weight as
light dots and trend weight as a solid line, the user's display units.

Chart text is English for every language for now: matplotlib can't shape Persian
script right-to-left without extra libraries (D-027).
"""
# matplotlib's type stubs leave **kwargs untyped; relax only the "unknown" checks here.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
# pyright: reportUnknownVariableType=false

import io
import random
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to memory; no screen needed

import matplotlib.dates as mdates
from matplotlib.animation import FuncAnimation, PillowWriter
from matplotlib.axes import Axes
from matplotlib.collections import PathCollection
from matplotlib.figure import Figure

from app.contracts.user import DisplayUnits
from app.services.units import FL_OZ_PER_ML, KG_PER_LB

SIZE_INCHES = 7.2  # x 150 dpi = 1080 px
DPI = 150
INK = "#1f2933"
MUTED = "#9aa5b1"
ACCENT = "#2f6fde"
SECOND = "#e07a1f"
GOOD = "#2e9e5b"

matplotlib.rcParams.update(
    {
        "font.size": 15,
        "axes.titlesize": 18,
        "axes.titleweight": "bold",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": MUTED,
        "axes.labelcolor": INK,
        "xtick.color": INK,
        "ytick.color": INK,
        "text.color": INK,
        "legend.frameon": False,
    }
)


@dataclass(frozen=True)
class DayPoint:
    day: date
    value: float | None


def _figure(height_ratio: float = 1.0) -> tuple[Figure, Axes]:
    # A standalone Figure (not pyplot): no shared global state, so charts can be drawn
    # in worker threads at the same time.
    figure = Figure(figsize=(SIZE_INCHES, SIZE_INCHES * height_ratio), dpi=DPI)
    return figure, figure.subplots()


def _png(figure: Figure) -> bytes:
    buffer = io.BytesIO()
    figure.tight_layout()
    figure.savefig(buffer, format="png", dpi=DPI)
    return buffer.getvalue()


def _date_axis(axes: Axes, days: Sequence[date]) -> None:
    axes.xaxis.set_major_formatter(
        mdates.DateFormatter("%a\n%b %d" if len(days) <= 10 else "%b %d")
    )
    if len(days) > 10:
        axes.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=6))


def _x(days: Sequence[date]) -> list[float]:
    """Dates as matplotlib's day numbers (what its date axis expects)."""
    return [float(mdates.date2num(day)) for day in days]


def weight_in_units(kg: float, units: DisplayUnits) -> float:
    return kg if units == "metric" else kg / KG_PER_LB


def _weight_label(units: DisplayUnits) -> str:
    return "kg" if units == "metric" else "lb"


def trend_weight_chart(
    scale: Sequence[DayPoint],
    trend: Sequence[DayPoint],
    units: DisplayUnits,
    goal_kg: float | None = None,
) -> bytes:
    """Scale weight as light dots, trend as a line; the title states the change."""
    figure, axes = _figure()
    unit = _weight_label(units)
    scale_points = [
        (point.day, weight_in_units(point.value, units)) for point in scale if point.value
    ]
    trend_points = [
        (point.day, weight_in_units(point.value, units)) for point in trend if point.value
    ]
    if scale_points:
        axes.scatter(
            _x([day for day, _value in scale_points]),
            [value for _day, value in scale_points],
            color=MUTED,
            s=50,
            label="scale",
            zorder=2,
        )
    if trend_points:
        axes.plot(
            _x([day for day, _value in trend_points]),
            [value for _day, value in trend_points],
            color=ACCENT,
            linewidth=3.5,
            label="trend",
            zorder=3,
        )
    if goal_kg is not None and trend_points:
        goal = weight_in_units(goal_kg, units)
        low = min(value for _day, value in trend_points)
        if goal >= low - 10:  # only draw the goal when it fits the view
            axes.axhline(goal, color=GOOD, linestyle="--", linewidth=1.5, label="goal")
    title = "Trend weight"
    if len(trend_points) >= 2:
        change = trend_points[-1][1] - trend_points[0][1]
        direction = "down" if change < 0 else "up"
        title = f"Trend weight {direction} {abs(change):.1f} {unit}"
        if abs(change) < 0.2:
            title = "Trend weight steady"
    axes.set_title(title, loc="left")
    axes.set_ylabel(unit)
    _date_axis(axes, [point.day for point in scale] or [point.day for point in trend])
    axes.legend(loc="upper right")
    return _png(figure)


def calories_protein_chart(
    days: Sequence[date],
    kcal: Sequence[float],
    protein_g: Sequence[float],
    kcal_target: int | None,
    protein_target: int | None,
) -> bytes:
    """Bars for calories, with protein below; targets as dashed lines."""
    figure = Figure(figsize=(SIZE_INCHES, SIZE_INCHES), dpi=DPI)
    top, bottom = figure.subplots(2, 1, sharex=True, height_ratios=[3, 2])
    logged = [value for value in kcal if value > 0]
    average = sum(logged) / len(logged) if logged else 0
    title = f"Average {average:,.0f} kcal on logged days"
    if kcal_target and logged:
        difference = average - kcal_target
        side = "under" if difference < 0 else "over"
        title = f"Calories {abs(difference):,.0f} {side} target on average"
    top.bar(_x(days), kcal, color=ACCENT, width=0.7)
    if kcal_target:
        top.axhline(kcal_target, color=INK, linestyle="--", linewidth=1.5, label="target")
        top.legend(loc="upper right")
    top.set_title(title, loc="left")
    top.set_ylabel("kcal")
    bottom.bar(_x(days), protein_g, color=SECOND, width=0.7)
    if protein_target:
        bottom.axhline(protein_target, color=INK, linestyle="--", linewidth=1.5)
    bottom.set_ylabel("protein g")
    _date_axis(bottom, days)
    return _png(figure)


def bar_chart(
    days: Sequence[date],
    values: Sequence[float | None],
    *,
    title: str,
    unit: str,
    target: float | None,
    color: str = ACCENT,
) -> bytes:
    """A single-series daily bar chart (steps, sleep, water)."""
    figure, axes = _figure(0.8)
    axes.bar(_x(days), [value or 0 for value in values], color=color, width=0.7)
    if target:
        axes.axhline(target, color=INK, linestyle="--", linewidth=1.5, label="target")
        axes.legend(loc="upper right")
    axes.set_title(title, loc="left")
    axes.set_ylabel(unit)
    _date_axis(axes, days)
    return _png(figure)


def steps_chart(days: Sequence[date], steps: Sequence[int | None], target: int | None) -> bytes:
    known = [value for value in steps if value is not None]
    average = sum(known) / len(known) if known else 0
    title = f"Steps: {average:,.0f} a day on average" if known else "No steps logged yet"
    return bar_chart(days, list(steps), title=title, unit="steps", target=target, color=GOOD)


def sleep_chart(days: Sequence[date], hours: Sequence[float | None]) -> bytes:
    known = [value for value in hours if value is not None]
    average = sum(known) / len(known) if known else 0
    title = f"Sleep: {average:.1f} h a night on average" if known else "No sleep hours logged yet"
    return bar_chart(days, list(hours), title=title, unit="hours", target=7.0, color="#7b61ff")


def water_chart(
    days: Sequence[date], water_ml: Sequence[float], target_ml: int | None, units: DisplayUnits
) -> bytes:
    factor = 1 / 1000 if units == "metric" else FL_OZ_PER_ML
    unit = "L" if units == "metric" else "fl oz"
    values = [value * factor for value in water_ml]
    target = target_ml * factor if target_ml else None
    hit = sum(1 for value in water_ml if target_ml and value >= target_ml)
    title = f"Water target hit on {hit} of {len(days)} days" if target_ml else "Water"
    return bar_chart(days, values, title=title, unit=unit, target=target, color="#1fa3c4")


def strength_chart(series: dict[str, list[tuple[date, float]]], units: DisplayUnits) -> bytes:
    """Best load per main lift over time (up to 4 lifts, most-logged first)."""
    figure, axes = _figure()
    unit = _weight_label(units)
    ranked = sorted(series.items(), key=lambda item: len(item[1]), reverse=True)[:4]
    gains: list[tuple[str, float]] = []
    for exercise, points in ranked:
        values = [weight_in_units(load, units) for _day, load in points]
        axes.plot(
            _x([day for day, _load in points]), values, marker="o", linewidth=2.5, label=exercise
        )
        gains.append((exercise, values[-1] - values[0]))
    best = max(gains, key=lambda item: item[1]) if gains else None
    title = "Strength progress"
    if best is not None and best[1] > 0:
        title = f"{best[0].title()} up {best[1]:.0f} {unit}"
    axes.set_title(title, loc="left")
    axes.set_ylabel(f"best set, {unit}")
    _date_axis(axes, [day for _exercise, points in ranked for day, _load in points])
    axes.legend(loc="upper left")
    return _png(figure)


def long_term_chart(
    trend: Sequence[DayPoint], waist_cm: Sequence[tuple[date, float]], units: DisplayUnits
) -> bytes:
    """Monthly: trend weight since the start, with waist on a second axis."""
    figure, axes = _figure()
    unit = _weight_label(units)
    points = [(point.day, weight_in_units(point.value, units)) for point in trend if point.value]
    if points:
        axes.plot(
            _x([day for day, _value in points]),
            [value for _day, value in points],
            color=ACCENT,
            linewidth=3.5,
            label="trend weight",
        )
    axes.set_ylabel(unit)
    title = "Since you started"
    if len(points) >= 2:
        change = points[-1][1] - points[0][1]
        title = (
            f"Since you started: trend {'down' if change < 0 else 'up'} {abs(change):.1f} {unit}"
        )
    if waist_cm:
        right = axes.twinx()
        factor = 1.0 if units == "metric" else 1 / 2.54
        right.plot(
            _x([day for day, _value in waist_cm]),
            [value * factor for _day, value in waist_cm],
            color=SECOND,
            marker="s",
            linewidth=2,
            label="waist",
        )
        right.set_ylabel("waist " + ("cm" if units == "metric" else "in"))
        right.spines["right"].set_visible(True)
    axes.set_title(title, loc="left")
    _date_axis(axes, [day for day, _value in points])
    return _png(figure)


def celebration_gif(headline: str, subline: str = "") -> bytes:
    """A 2-second celebration (goal, record, streak): confetti falling around the text."""
    randomizer = random.Random(7)  # fixed seed: the same GIF every time (testable)
    figure = Figure(figsize=(4.8, 4.8), dpi=100)
    axes = figure.subplots()
    axes.set_xlim(0, 1)
    axes.set_ylim(0, 1)
    axes.axis("off")
    colors = [ACCENT, SECOND, GOOD, "#7b61ff", "#e0475b"]
    pieces = [
        (randomizer.random(), randomizer.random() * 0.6 + 1.0, randomizer.choice(colors))
        for _ in range(60)
    ]
    dots = axes.scatter(
        [x for x, _y, _c in pieces],
        [y for _x, y, _c in pieces],
        c=[c for _x, _y, c in pieces],
        s=60,
    )
    axes.text(
        0.5, 0.55, headline, ha="center", va="center", fontsize=26, fontweight="bold", wrap=True
    )
    if subline:
        axes.text(0.5, 0.4, subline, ha="center", va="center", fontsize=15, color=MUTED, wrap=True)
    frames = 24

    def step(frame: int) -> tuple[PathCollection]:
        offsets = [
            (x + 0.02 * ((index % 3) - 1) * frame / frames, y - 1.6 * frame / frames)
            for index, (x, y, _c) in enumerate(pieces)
        ]
        dots.set_offsets(offsets)
        return (dots,)

    animation = FuncAnimation(figure, step, frames=frames, interval=80, blit=False)
    # PillowWriter writes to a file path, so render into a temporary folder.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "celebration.gif"
        animation.save(str(path), writer=PillowWriter(fps=12))
        data = path.read_bytes()
    return data
