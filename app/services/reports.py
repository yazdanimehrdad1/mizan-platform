"""Reports: the night wrap-up, /today, the Monday 7-day report, the Sunday weekly
summary with next week's targets, the monthly trend, strength progress, and
celebrations (FEATURE_SPEC Module 6).

Numbers come from our code (charts, tables); the LLM only writes the short text
around them (Coach / Analyst / Reporter agents) and every text is length-checked.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.agents.runner import AgentCall, AgentRunner
from app.contracts.coach import CoachMessage, WeekContext, WeeklyAnalysis
from app.contracts.user import User
from app.core import signals
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.coaching import StoredTargets
from app.db.database import Database
from app.db.logs import DaySummary
from app.log import get_logger
from app.services import charts, coaching
from app.services.llm import SONNET, LlmUsage
from app.services.units import format_load, format_volume, format_weight
from app.telegram.intake import enforce_word_limit, word_limit_check
from app.telegram.replies import Attachment, Reply
from app.telegram.strings import Strings

log = get_logger(__name__)


async def _draw(draw: Callable[..., bytes], *args: object) -> bytes:
    """Render a chart in a worker thread: matplotlib is slow and would block the bot."""
    return await asyncio.to_thread(draw, *args)


STRENGTH_EVERY_DAYS = 14
STRENGTH_WINDOW_DAYS = 56


@dataclass(frozen=True)
class ReportResult:
    replies: list[Reply]
    usages: list[LlmUsage]


class Reports:
    def __init__(self, db: Database, runner: AgentRunner) -> None:
        self._db = db
        self._runner = runner

    # --- Daily ----------------------------------------------------------------------

    async def day_table(
        self, user: User, strings: Strings, day: DaySummary, targets: StoredTargets | None
    ) -> str:
        """A small table of the day, one line per measure: "Calories  1,640 / 1,690"."""
        units = user.display_units
        rows: list[tuple[str, str, str]] = [
            (
                strings.text("report.kcal"),
                f"{day.kcal:,.0f}",
                f"{targets.kcal:,}" if targets else "",
            ),
            (
                strings.text("report.protein"),
                f"{day.protein_g:.0f} g",
                f"{targets.protein_g} g" if targets else "",
            ),
            (
                strings.text("report.fiber"),
                f"{day.fiber_g:.0f} g",
                f"{targets.fiber_g} g" if targets else "",
            ),
            (
                strings.text("report.water"),
                format_volume(day.water_ml, units),
                format_volume(targets.water_ml, units) if targets else "",
            ),
            (
                strings.text("report.steps"),
                f"{day.steps:,}" if day.steps is not None else "-",
                f"{targets.steps:,}" if targets else "",
            ),
        ]
        if day.sleep_hours is not None or day.sleep_quality is not None:
            sleep = f"{day.sleep_hours:g} h" if day.sleep_hours is not None else ""
            if day.sleep_quality is not None:
                sleep = f"{sleep} ({day.sleep_quality}/5)".strip()
            rows.append((strings.text("report.sleep"), sleep, ""))
        if day.trend_kg is not None:
            rows.append((strings.text("report.weight"), format_weight(day.trend_kg, units), ""))
        lines = [
            f"{label}: {value}" + (f" / {target}" if target else "")
            for label, value, target in rows
        ]
        return "\n".join(lines)

    async def night_wrapup(self, user: User, strings: Strings, now_local: datetime) -> ReportResult:
        picture = await coaching.day_picture(self._db, user, now_local)
        result = await self._runner.run(
            AgentCall("night_wrapup", picture.context),
            CoachMessage,
            word_limit_check("night_wrapup"),
        )
        table = await self.day_table(user, strings, picture.today, picture.targets)
        title = strings.text("report.today_title")
        replies: list[Reply] = []
        if result.output is not None:
            replies.append(Reply(enforce_word_limit(result.output.text, "night_wrapup")))
        replies.append(Reply(f"{title}\n{table}"))
        replies += await self.celebrations(user, strings, now_local.date(), picture.streak)
        return ReportResult(replies, list(result.usages))

    async def today(self, user: User, strings: Strings, now_local: datetime) -> list[Reply]:
        """/today: the table so far, no LLM call (free)."""
        day = now_local.date()
        summary = (await logs_repo.day_summaries(self._db, user.id, day, day, user.timezone))[0]
        targets = await coaching.current_targets(self._db, user, day)
        table = await self.day_table(user, strings, summary, targets)
        return [Reply(f"{strings.text('report.today_title')}\n{table}")]

    # --- Weekly -----------------------------------------------------------------------

    async def last_7_days(
        self, user: User, strings: Strings, now_local: datetime, *, with_text: bool
    ) -> ReportResult:
        """Monday morning (and /week): trend chart + calories/protein chart (+ short text)."""
        today = now_local.date()
        start = today - timedelta(days=7)
        days = await logs_repo.day_summaries(
            self._db, user.id, start, today - timedelta(days=1), user.timezone
        )
        if not any(day.meal_count or day.weight_kg for day in days):
            # /week explains why there's nothing; the scheduled Monday report stays quiet.
            return ReportResult([Reply(strings.text("report.no_data"))] if with_text else [], [])
        targets = await coaching.current_targets(self._db, user, today)
        profile_goal = (await users_repo.get_profile(self._db, user.id)).goal_weight_kg
        trend_png, calories_png = await self.week_charts(user, days, targets, profile_goal)
        usages: list[LlmUsage] = []
        caption = strings.text("report.week_title")
        if with_text:
            context = await self._week_context(user, days, targets, None, plateau=False)
            result = await self._runner.run(
                AgentCall("weekly_report", {**context.model_dump(), "analysis": None}),
                CoachMessage,
                word_limit_check("weekly_report"),
            )
            usages += result.usages
            if result.output is not None:
                caption = enforce_word_limit(result.output.text, "weekly_report")
        replies = [
            Reply(
                strings.text("report.week_title"),
                attachment=Attachment("photo", trend_png, "trend.png"),
            ),
            Reply(caption, attachment=Attachment("photo", calories_png, "calories.png")),
        ]
        return ReportResult(replies, usages)

    async def week_charts(
        self,
        user: User,
        days: list[DaySummary],
        targets: StoredTargets | None,
        goal_kg: float | None,
    ) -> tuple[bytes, bytes]:
        dates = [day.day for day in days]
        trend_png = await _draw(
            charts.trend_weight_chart,
            [charts.DayPoint(day.day, day.weight_kg) for day in days],
            [charts.DayPoint(day.day, day.trend_kg) for day in days],
            user.display_units,
            goal_kg,
        )
        calories_png = await _draw(
            charts.calories_protein_chart,
            dates,
            [day.kcal for day in days],
            [day.protein_g for day in days],
            targets.kcal if targets else None,
            targets.protein_g if targets else None,
        )
        return trend_png, calories_png

    async def weekly_summary(
        self, user: User, strings: Strings, now_local: datetime
    ) -> ReportResult:
        """Sunday night: Analyst (Sonnet) reads the week, Reporter writes < 300 words,
        charts for steps / sleep / water, and next week's targets (computed by code)."""
        today = now_local.date()
        days = await logs_repo.day_summaries(
            self._db, user.id, today - timedelta(days=6), today, user.timezone
        )
        if not any(day.meal_count or day.weight_kg for day in days):
            return ReportResult([], [])  # scheduled: no data, no message
        retarget = await coaching.next_week_targets(self._db, user, today)
        current = await coaching.current_targets(self._db, user, today)
        context = await self._week_context(
            user,
            days,
            current,
            retarget.targets if retarget else None,
            plateau=retarget.plateau if retarget else False,
        )
        usages: list[LlmUsage] = []
        analysis = await self._runner.run(
            AgentCall("weekly_analysis", context, model=SONNET, effort="medium", max_tokens=4000),
            WeeklyAnalysis,
        )
        usages += analysis.usages
        report = await self._runner.run(
            AgentCall(
                "weekly_report",
                {
                    **context.model_dump(),
                    "analysis": analysis.output.model_dump() if analysis.output else None,
                },
            ),
            CoachMessage,
            word_limit_check("weekly_report"),
        )
        usages += report.usages
        for pattern in context.patterns:
            await coaching_repo.add_insight(
                self._db,
                user.id,
                day=today,
                kind="pattern",
                text=pattern,
                data={"key": pattern[:60]},
            )
        if retarget is not None and retarget.plateau:
            await coaching_repo.add_insight(
                self._db,
                user.id,
                day=today,
                kind="plateau",
                text="trend flat for 14 days",
                data={"key": "plateau"},
            )
        dates = [day.day for day in days]
        units = user.display_units
        replies: list[Reply] = []
        text = (
            enforce_word_limit(report.output.text, "weekly_report")
            if report.output
            else strings.text("report.week_title")
        )
        replies.append(
            Reply(
                text,
                attachment=Attachment(
                    "photo",
                    await _draw(
                        charts.steps_chart,
                        dates,
                        [day.steps for day in days],
                        current.steps if current else None,
                    ),
                    "steps.png",
                ),
            )
        )
        replies.append(
            Reply(
                "",
                attachment=Attachment(
                    "photo",
                    await _draw(charts.sleep_chart, dates, [day.sleep_hours for day in days]),
                    "sleep.png",
                ),
            )
        )
        replies.append(
            Reply(
                "",
                attachment=Attachment(
                    "photo",
                    await _draw(
                        charts.water_chart,
                        dates,
                        [day.water_ml for day in days],
                        current.water_ml if current else None,
                        units,
                    ),
                    "water.png",
                ),
            )
        )
        if retarget is not None:
            new = retarget.targets
            replies.append(
                Reply(
                    strings.text(
                        "report.next_week",
                        kcal=f"{new.kcal:,}",
                        protein=new.protein_g,
                        water=format_volume(new.water_ml, units),
                        steps=f"{new.steps:,}",
                    )
                )
            )
        replies += await self.monthly_and_strength(user, strings, today)
        return ReportResult(replies, usages)

    async def _week_context(
        self,
        user: User,
        days: list[DaySummary],
        targets: StoredTargets | None,
        next_targets: StoredTargets | None,
        *,
        plateau: bool,
    ) -> WeekContext:
        today = days[-1].day
        consistency = signals.consistency(
            [
                signals.DayLogging(day.day, day.meal_count, day.weight_kg is not None)
                for day in days
            ],
            today,
        )
        history = await logs_repo.day_summaries(
            self._db, user.id, today - timedelta(days=41), today, user.timezone
        )
        pattern = signals.sleep_eating_pattern(
            {day.day: day.sleep_hours for day in history if day.sleep_hours is not None},
            {
                day.day: day.kcal
                for day in history
                if day.meal_count >= signals.MIN_FOOD_LOGS_PER_DAY
            },
        )
        patterns: list[str] = []
        if pattern is not None:
            patterns.append(
                f"After nights under 6 h of sleep ({pattern.short_sleep_nights} nights)"
                f" intake averaged {pattern.kcal_after_short_sleep} kcal"
                f" vs {pattern.kcal_after_normal_sleep} kcal otherwise"
            )
        trends = [day.trend_kg for day in days if day.trend_kg is not None]
        units = user.display_units
        profile_goal = (await users_repo.get_profile(self._db, user.id)).goal_weight_kg
        used = next_targets or targets
        return WeekContext(
            language=user.language,
            display_units=units,
            name=user.name or "",
            days=[coaching.day_totals(day, user) for day in days],
            targets=coaching.targets_view(targets),
            next_targets=coaching.targets_view(next_targets),
            trend_start=format_weight(trends[0], units) if trends else None,
            trend_end=format_weight(trends[-1], units) if trends else None,
            consistency_pct=round(consistency.overall * 100),
            weekend_consistency_pct=round(consistency.weekend * 100)
            if consistency.weekend is not None
            else None,
            tdee_method=used.method if used else "formula",
            tdee_kcal=(used.tdee_kcal or 0) if used else 0,
            plateau=plateau,
            patterns=patterns,
            goal_weight=format_weight(profile_goal, units) if profile_goal else None,
        )

    # --- Monthly, strength, celebrations ------------------------------------------------

    async def monthly_and_strength(self, user: User, strings: Strings, today: date) -> list[Reply]:
        """Monthly long-term trend (first Sunday of the month) and strength every 2 weeks."""
        replies: list[Reply] = []
        start = await logs_repo.first_log_day(self._db, user.id, user.timezone)
        units = user.display_units
        if start is not None and today.day <= 7 and (today - start).days >= 28:
            history = await logs_repo.day_summaries(self._db, user.id, start, today, user.timezone)
            trend = [charts.DayPoint(day.day, day.trend_kg) for day in history if day.trend_kg]
            waist = await logs_repo.waist_history(self._db, user.id, user.timezone)
            if len(trend) >= 2:
                png = await _draw(charts.long_term_chart, trend, waist, units)
                text = strings.text(
                    "report.monthly",
                    start=format_weight(trend[0].value or 0, units),
                    end=format_weight(trend[-1].value or 0, units),
                )
                replies.append(Reply(text, attachment=Attachment("photo", png, "month.png")))
        if (
            start is not None
            and (today - start).days >= STRENGTH_EVERY_DAYS
            and today.isocalendar().week % 2 == 0
        ):
            lifts = await logs_repo.lift_history(
                self._db, user.id, today - timedelta(days=STRENGTH_WINDOW_DAYS), user.timezone
            )
            series: dict[str, list[tuple[date, float]]] = {}
            for lift in lifts:
                series.setdefault(lift.exercise, []).append((lift.day, lift.best_load_kg))
            series = {name: points for name, points in series.items() if len(points) >= 2}
            if series:
                png = await _draw(charts.strength_chart, series, units)
                replies.append(
                    Reply(
                        strings.text("report.strength"),
                        attachment=Attachment("photo", png, "strength.png"),
                    )
                )
        return replies

    async def celebrations(
        self, user: User, strings: Strings, today: date, streak: int
    ) -> list[Reply]:
        """A GIF for a streak milestone, a new lift record or reaching the goal (once each)."""
        replies: list[Reply] = []
        milestone = signals.streak_milestone(streak)
        if milestone is not None and not await coaching_repo.has_insight(
            self._db,
            user.id,
            kind="milestone",
            key=f"streak_{milestone}",
            since=today - timedelta(days=400),
        ):
            text = strings.text("report.streak", days=milestone)
            await coaching_repo.add_insight(
                self._db,
                user.id,
                day=today,
                kind="milestone",
                text=text,
                data={"key": f"streak_{milestone}"},
            )
            replies.append(
                Reply(
                    text,
                    attachment=Attachment(
                        "animation",
                        await _draw(charts.celebration_gif, f"{milestone} days!"),
                        "streak.gif",
                    ),
                )
            )

        lifts = await logs_repo.lift_history(
            self._db, user.id, today - timedelta(days=365), user.timezone
        )
        best_before: dict[str, float] = {}
        records: list[tuple[str, float]] = []
        for lift in lifts:
            previous = best_before.get(lift.exercise)
            if lift.day == today and previous is not None and lift.best_load_kg > previous:
                records.append((lift.exercise, lift.best_load_kg))
            if lift.day < today:
                best_before[lift.exercise] = max(previous or 0.0, lift.best_load_kg)
        for exercise, load in records[:1]:
            key = f"record_{exercise}_{load:.1f}"
            if await coaching_repo.has_insight(
                self._db, user.id, kind="record", key=key, since=today - timedelta(days=1)
            ):
                continue
            load_text = format_load(load, user.display_units)
            text = strings.text("report.record", exercise=exercise, load=load_text)
            await coaching_repo.add_insight(
                self._db, user.id, day=today, kind="record", text=text, data={"key": key}
            )
            replies.append(
                Reply(
                    text,
                    attachment=Attachment(
                        "animation",
                        await _draw(
                            charts.celebration_gif, "New record!", f"{exercise} {load_text}"
                        ),
                        "record.gif",
                    ),
                )
            )

        profile_goal = (await users_repo.get_profile(self._db, user.id)).goal_weight_kg
        trend = await logs_repo.latest_trend_kg(self._db, user.id)
        start = await logs_repo.first_weight_kg(self._db, user.id)
        if (
            profile_goal is not None
            and trend is not None
            and start is not None
            and start > profile_goal  # started above the goal: not "reached" on day one
            and trend <= profile_goal
            and not await coaching_repo.has_insight(
                self._db, user.id, kind="milestone", key="goal", since=today - timedelta(days=3650)
            )
        ):
            text = strings.text("report.goal")
            await coaching_repo.add_insight(
                self._db, user.id, day=today, kind="milestone", text=text, data={"key": "goal"}
            )
            replies.append(
                Reply(
                    text,
                    attachment=Attachment(
                        "animation",
                        await _draw(charts.celebration_gif, "Goal reached!"),
                        "goal.gif",
                    ),
                )
            )
        return replies
