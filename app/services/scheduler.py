"""The smart scheduler's side effects (MASTER_PROMPT §7, D-011).

Every minute `tick(now)` walks the onboarded users. For each one it reads what is
already logged and sent today, asks the pure `app.core.scheduler.decide` what to do,
records the decision FIRST (so a failure while sending can never make the bot send
the same thing every minute), then sends it through a `Sender`.

APScheduler only provides the "every minute" timer (`start_scheduler`); all the
logic is in `Scheduler.tick`, which tests call directly with a fake clock.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, time
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # pyright: ignore[reportMissingTypeStubs]

from app.agents.runner import AgentCall, AgentRunner
from app.config import Settings
from app.contracts.coach import CoachMessage
from app.contracts.user import Profile, Slot, User, UserUpdate
from app.core import scheduler as core
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.errors import ExternalServiceError
from app.log import get_logger
from app.services import coaching
from app.services.llm import LlmUsage
from app.services.reports import Reports
from app.services.speech import Synthesizer
from app.services.units import format_volume
from app.telegram.conversation import checkin_question
from app.telegram.intake import enforce_word_limit, word_limit_check
from app.telegram.replies import Attachment, Button, Reply
from app.telegram.strings import StringCatalog, Strings

log = get_logger(__name__)

TICK_SECONDS = 60
# Check-ins whose answer is read by `Conversation` as a check-in (others are free logs).
PENDING_QUESTIONS = ("sleep", "weight")

# Given a Telegram id, an async context manager that holds that user's lock.
UserLock = Callable[[int], AbstractAsyncContextManager[object]]


class Sender(Protocol):
    async def send(self, telegram_id: int, replies: list[Reply]) -> None: ...


@dataclass(frozen=True)
class TickResult:
    """What one tick did, per user id (for logs and tests)."""

    actions: dict[UUID, str]


class Scheduler:
    def __init__(
        self,
        *,
        db: Database,
        settings: Settings,
        catalog: StringCatalog,
        runner: AgentRunner,
        reports: Reports,
        sender: Sender,
        synthesizer: Synthesizer | None = None,
        user_lock: UserLock | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._catalog = catalog
        self._runner = runner
        self._reports = reports
        self._sender = sender
        self._synthesizer = synthesizer
        # The bot's per-user lock: a check-in is never written while that person's
        # message is being handled (both touch `pending_step`).
        self._user_lock = user_lock or _no_lock

    async def tick(self, now: datetime) -> TickResult:
        actions: dict[UUID, str] = {}
        spend: dict[UUID, tuple[User, float]] = {}
        for user_id in await self._db.scheduled_user_ids():
            try:
                user = await users_repo.get_user(self._db, user_id)
                local_day = now.astimezone(ZoneInfo(user.timezone)).date()
                spend[user_id] = (
                    user,
                    await logs_repo.cost_on_day(self._db, user_id, local_day, user.timezone),
                )
                async with self._user_lock(user.telegram_id):
                    actions[user_id] = await self._tick_user(user_id, now)
            except Exception as error:
                # Logged without the message (errors can quote health data); retried next minute.
                log.error(
                    "scheduler_user_failed",
                    user_id=str(user_id),
                    error_type=type(error).__name__,
                    location=_location(error),
                )
                actions[user_id] = "error"
        await self._cost_alert(spend, now)
        return TickResult(actions)

    async def _tick_user(self, user_id: UUID, now: datetime) -> str:
        user = await users_repo.get_user(self._db, user_id)  # fresh, inside the lock
        if user.pending_step is not None and user.pending_step.startswith("onb."):
            return "onboarding"
        profile = await users_repo.get_profile(self._db, user_id)
        local = now.astimezone(ZoneInfo(user.timezone))
        facts = await self._facts(user, local)
        states = await coaching_repo.slot_states(self._db, user_id, local.date())
        records = {
            slot: core.SlotRecord(state.status, state.question, state.sent_at, state.reminded_at)
            for slot, state in states.items()
        }
        action = core.decide(
            now=local,
            slots=_slots(profile),
            dnd_start=profile.dnd_start,
            dnd_end=profile.dnd_end,
            facts=facts,
            records=records,
        )
        if action is None:
            return "none"
        strings = self._catalog.for_language(user.language)
        if isinstance(action, core.Skip):
            await coaching_repo.record_slot(
                self._db, user_id, day=local.date(), slot=action.slot, status="skipped",
                question=action.reason,
            )  # fmt: skip
            log.info("slot_skipped", user_id=str(user_id), slot=action.slot, reason=action.reason)
            if action.slot == "night" and local.weekday() == 6:
                # No Sunday summary tonight, but next week still needs its targets.
                await coaching.next_week_targets(self._db, user, local.date())
            return f"skip:{action.slot}:{action.reason}"
        if isinstance(action, core.Remind):
            await coaching_repo.record_reminder(
                self._db, user_id, day=local.date(), slot=action.slot, at=now
            )
            question = await self._question(user, strings, action.question, local)
            reminder = Reply(strings.text("chk.reminder", question=question.text), question.buttons)
            await self._deliver(user, [reminder], [], kind="reminder")
            return f"remind:{action.slot}"
        return await self._send_slot(user, profile, strings, action, local, now)

    async def _send_slot(
        self,
        user: User,
        profile: Profile,
        strings: Strings,
        action: core.SendSlot,
        local: datetime,
        now: datetime,
    ) -> str:
        await coaching_repo.record_slot(
            self._db,
            user.id,
            day=local.date(),
            slot=action.slot,
            status="sent" if action.question else "answered",
            question=action.question,
            sent_at=now,
        )
        replies: list[Reply] = []
        usages: list[LlmUsage] = []
        voice_cost = 0.0
        if action.coach_task == "night_wrapup":
            wrapup = await self._reports.night_wrapup(user, strings, local)
            replies += wrapup.replies
            usages += wrapup.usages
        elif action.coach_task is not None:
            coach_text, coach_usages = await self._coach(user, action.coach_task, local)
            usages += coach_usages
            if coach_text is not None:
                voice, voice_cost = await self._voice(profile, coach_text)
                replies.append(Reply(coach_text, attachment=voice))
        if action.question is not None:
            replies.append(await self._question(user, strings, action.question, local, action.meal))
            # Only claim the next answer if the bot isn't already waiting for something
            # else (a clarifying question, a settings answer, a delete confirmation).
            pending = user.pending_step
            if action.question in PENDING_QUESTIONS and (
                pending is None or pending.startswith("chk.")
            ):
                await users_repo.update_user(
                    self._db, user.id, _NO_CHANGES, pending_step=f"chk.{action.question}"
                )
        if action.weekly_report:
            report = await self._reports.last_7_days(user, strings, local, with_text=False)
            replies += report.replies
            usages += report.usages
        if action.weekly_summary:
            summary = await self._reports.weekly_summary(user, strings, local)
            replies += summary.replies
            usages += summary.usages
        await self._deliver(
            user, replies, usages, kind=f"slot_{action.slot}", extra_cost=voice_cost
        )
        log.info("slot_sent", user_id=str(user.id), slot=action.slot, question=action.question)
        return f"send:{action.slot}:{action.question or '-'}"

    async def _facts(self, user: User, local: datetime) -> core.DayFacts:
        today = local.date()
        summary = (await logs_repo.day_summaries(self._db, user.id, today, today, user.timezone))[0]
        meals = await logs_repo.meals_on_day(self._db, user.id, today, user.timezone)
        unconfirmed = [meal for meal in meals if not meal.confirmed]
        targets = await coaching.current_targets(self._db, user, today)
        return core.DayFacts(
            sleep_logged=summary.sleep_hours is not None or summary.sleep_quality is not None,
            weighed_in=summary.weight_kg is not None,
            meal_types=tuple(summary.meal_types),
            unconfirmed_meal=unconfirmed[-1].meal_type if unconfirmed else None,
            water_ml=summary.water_ml,
            water_target_ml=float(targets.water_ml) if targets else None,
            steps_known=summary.steps is not None,
            workout_logged=bool(summary.workouts),
        )

    async def _question(
        self,
        user: User,
        strings: Strings,
        question: str,
        local: datetime,
        meal: str | None = None,
    ) -> Reply:
        """The one-sentence check-in question (with buttons where they help)."""
        if question in PENDING_QUESTIONS:
            return checkin_question(strings, question)
        if question == "confirm_meal":
            meals = await logs_repo.meals_on_day(self._db, user.id, local.date(), user.timezone)
            unconfirmed = [item for item in meals if not item.confirmed]
            if unconfirmed:
                latest = unconfirmed[-1]
                return Reply(
                    strings.text("chk.confirm_meal", meal=strings.text(f"log.{latest.meal_type}")),
                    [
                        [
                            Button(strings.text("button.ok"), f"log.ok|{latest.id}"),
                            Button(strings.text("button.remove"), f"log.del|{latest.id}"),
                        ]
                    ],
                )
            question = "meal_missing"  # raced: confirmed meanwhile (core re-checks reminders)
        if question == "meal_missing":
            return Reply(
                strings.text("chk.meal_missing", meal=strings.text(f"log.{meal or 'lunch'}"))
            )
        if question == "water":
            today = local.date()
            summary = (
                await logs_repo.day_summaries(self._db, user.id, today, today, user.timezone)
            )[0]
            targets = await coaching.current_targets(self._db, user, today)
            units = user.display_units
            return Reply(
                strings.text(
                    "chk.water_nudge",
                    water=format_volume(summary.water_ml, units),
                    target=format_volume(targets.water_ml, units) if targets else "",
                )
            )
        return Reply(strings.text(f"chk.{question}"))

    async def _coach(
        self, user: User, task: str, local: datetime
    ) -> tuple[str | None, list[LlmUsage]]:
        picture = await coaching.day_picture(self._db, user, local)
        result = await self._runner.run(
            AgentCall(task, picture.context), CoachMessage, word_limit_check(task)
        )
        if result.output is None:
            return None, list(result.usages)
        return enforce_word_limit(result.output.text, task), list(result.usages)

    async def _voice(self, profile: Profile, text: str) -> tuple[Attachment | None, float]:
        """A voice note of `text` when the user chose voice messages (D-017); else none."""
        if profile.message_mode != "voice" or self._synthesizer is None:
            return None, 0.0
        try:
            audio, cost = await self._synthesizer.synthesize(text)
        except ExternalServiceError as error:
            # The slot is already recorded: send the text rather than lose the message.
            log.warning("voice_reply_failed", error_type=type(error).__name__)
            return None, 0.0
        return Attachment("voice", audio, "coach.ogg"), cost

    async def _deliver(
        self,
        user: User,
        replies: list[Reply],
        usages: list[LlmUsage],
        *,
        kind: str,
        extra_cost: float = 0.0,
    ) -> None:
        text = "\n\n".join(reply.text for reply in replies if reply.text) or None
        await logs_repo.log_message(
            self._db,
            user.id,
            direction="out",
            kind=kind,
            text=text,
            usages=usages,
            extra_cost_usd=extra_cost,
        )
        if replies:
            await self._sender.send(user.telegram_id, replies)

    async def _cost_alert(self, spend: dict[UUID, tuple[User, float]], now: datetime) -> None:
        """Tell the owner once a day when TOTAL spend passes DAILY_COST_ALERT_USD (§9).

        Each user's spend is counted on their own local day. The "already sent today"
        mark is a message row on the owner's account, dated in the owner's timezone.
        """
        owner_id = self._settings.owner_telegram_id
        limit = self._settings.daily_cost_alert_usd
        total = sum(cost for _user, cost in spend.values())
        if owner_id is None or total < limit:
            return
        owner = next((user for user, _cost in spend.values() if user.telegram_id == owner_id), None)
        if owner is None:
            owner = await users_repo.find_user(self._db, owner_id)
        if owner is None:
            return
        owner_day = now.astimezone(ZoneInfo(owner.timezone)).date()
        if await logs_repo.has_message_kind_on_day(
            self._db, owner.id, "cost_alert", owner_day, owner.timezone
        ):
            return
        await logs_repo.log_message(
            self._db, owner.id, direction="out", kind="cost_alert", text=None
        )
        top_user, top_cost = max(spend.values(), key=lambda entry: entry[1])
        text = self._catalog.for_language("en").text(
            "chk.cost_alert",
            cost=f"{total:.2f}",
            limit=f"{limit:.2f}",
            name=top_user.name or str(top_user.telegram_id),
            top=f"{top_cost:.2f}",
        )
        log.warning("cost_alert", cost_usd=round(total, 4), users=len(spend))
        await self._sender.send(owner_id, [Reply(text)])


def _slots(profile: Profile) -> dict[Slot, time]:
    return {
        "morning": profile.slot_morning,
        "midday": profile.slot_midday,
        "afternoon": profile.slot_afternoon,
        "night": profile.slot_night,
    }


_NO_CHANGES = UserUpdate()


@asynccontextmanager
async def _held() -> AsyncGenerator[None]:
    yield


def _no_lock(_telegram_id: int) -> AbstractAsyncContextManager[object]:
    return _held()


def _location(error: BaseException) -> str:
    """file:line where the error was raised (logs carry no error message: health data)."""
    frame = error.__traceback__
    if frame is None:
        return ""
    while frame.tb_next is not None:
        frame = frame.tb_next
    return f"{frame.tb_frame.f_code.co_filename}:{frame.tb_lineno}"


def start_scheduler(scheduler: Scheduler, clock: Callable[[], datetime]) -> AsyncIOScheduler:
    """Run `scheduler.tick` every minute on the running event loop.

    coalesce + max_instances=1: if a tick runs long (LLM calls), the next one waits
    instead of two ticks sending the same check-in twice.
    """

    async def run_tick() -> None:
        result = await scheduler.tick(clock())
        sent = sum(1 for action in result.actions.values() if action.startswith(("send", "remind")))
        if sent:
            log.info("scheduler_tick", users=len(result.actions), sent=sent)

    timer = AsyncIOScheduler()
    timer.add_job(  # pyright: ignore[reportUnknownMemberType]
        run_tick, "interval", seconds=TICK_SECONDS, coalesce=True, max_instances=1
    )
    timer.start()  # pyright: ignore[reportUnknownMemberType]
    return timer
