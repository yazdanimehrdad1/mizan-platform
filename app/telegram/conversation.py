"""What the bot says back to a message: onboarding, /settings, logging and check-ins.

This holds the logic, but knows nothing about Telegram's library: it takes a plain
`Incoming` (who, and what they typed, tapped, said or photographed) and returns
`Reply` objects. `bot.py` translates between these and Telegram. That split lets
the tests drive whole conversations against a real database without faking Telegram.

What the bot is waiting for is stored in `users.pending_step`:
  "onb.<step>"        an onboarding question     "set.menu"     the /settings menu
  "set.<step>"        a settings question        "set.slots"    the check-in time menu
  "chk.<question>"    a scheduler check-in       "set.profile"  the profile-fields menu
  "log.clarify|<id>"  a clarifying question about message <id>
  "cmd.delete"        waiting for "yes, delete everything"
  NULL                nothing: free messages are logged (photo, voice or text)

Menus never trap anyone: "Done" closes them, and typing a message (or /start)
closes them too, so the message is handled normally. A check-in question that
gets an answer it can't read lets the message through as a normal log.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.agents.runner import AgentCall
from app.config import Settings
from app.contracts.logging import ProfileDraft
from app.contracts.user import Language, Profile, User, UserUpdate
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.db.logs import Source
from app.log import get_logger
from app.services import coaching
from app.services.units import format_height, format_volume, format_weight, parse_weight_kg
from app.telegram import steps
from app.telegram.intake import CLARIFY_PREFIX, EDIT_PREFIX, Intake, IntakeResult, Photo, Services
from app.telegram.replies import Attachment, Button, Reply
from app.telegram.steps import Choice, Invalid, Step, StepContext
from app.telegram.strings import StringCatalog, Strings

__all__ = ["Attachment", "Button", "Conversation", "Incoming", "Photo", "Reply"]

log = get_logger(__name__)

# Telegram limits button data to 64 bytes; "set.slot_afternoon|..." stays well under.
_BUTTON_SEPARATOR = "|"

# pending_step of each menu -> (question text key, buttons).
_MENUS: dict[str, tuple[str, tuple[Choice, ...]]] = {
    "set.menu": ("settings.menu", steps.SETTINGS_MENU),
    "set.slots": ("settings.slot_menu", steps.SLOT_MENU),
    "set.profile": ("settings.profile_menu", steps.PROFILE_MENU),
}

# Check-in questions the scheduler can leave pending (see app/services/scheduler.py).
CHECKIN_QUESTIONS = ("sleep", "weight")
# Longer audio (a podcast, a song) isn't a log; refuse it before paying to transcribe.
MAX_VOICE_SECONDS = 120
SCORE_CHOICES = tuple(Choice(f"button.score_{score}", str(score)) for score in range(1, 6))

# Onboarding answers a single "about me" voice note can fill (ProfileDraft field -> step).
_VOICE_FIELDS: dict[str, str] = {
    "name": "name",
    "sex": "sex",
    "birth_date_or_age": "age",
    "height": "height",
    "weight": "weight",
    "goal_weight": "goal",
    "activity_level": "activity",
    "conditions": "conditions",
    "medications": "medications",
    "foods_avoided": "foods",
    "wake_time": "wake",
    "sleep_time": "sleep",
    "timezone": "timezone",
}


@dataclass(frozen=True)
class Incoming:
    """One thing the user did: typed text, tapped a button, ran a command, sent media."""

    telegram_id: int
    text: str | None = None  # typed text, or a photo's caption
    button: str | None = None  # the button's data, e.g. "onb.sex|female"
    command: str | None = None  # without the slash, e.g. "start"
    unsupported_media: bool = False  # a file type we can't read
    photo: Photo | None = None
    voice: bytes | None = None
    voice_seconds: float = 0.0


# Commands handled outside this class (reports, export, health token...): name -> handler.
CommandHandler = Callable[[User], Awaitable[list[Reply]]]


class Conversation:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        catalog: StringCatalog,
        clock: Callable[[], datetime],
        services: Services | None = None,
        commands: dict[str, CommandHandler] | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._catalog = catalog
        self._clock = clock  # returns "now" (timezone-aware); injected so tests control it
        self._services = services
        self._intake = Intake(db, services, catalog, clock) if services is not None else None
        self._commands = commands or {}

    def error_reply(self) -> Reply:
        """What to send when handling an update failed (bilingual: no DB needed)."""
        return Reply(self._catalog.for_language("en").text("common.error"))

    async def handle(self, incoming: Incoming) -> list[Reply]:
        user = await users_repo.find_user(self._db, incoming.telegram_id)
        if user is None:
            return await self._handle_stranger(incoming)
        repaired_user = await self._repair_unknown_state(user)
        if repaired_user.pending_step != user.pending_step and repaired_user.pending_step:
            # Onboarding was restarted: show its first question rather than reading
            # this message as an answer to a question the person never saw.
            return [self._ask(repaired_user, self._current_onboarding_step(repaired_user))]
        user = repaired_user

        strings = self._strings(user)
        pending = user.pending_step
        onboarding = pending is not None and pending.startswith("onb.")

        if incoming.command is not None:
            return await self._command(user, incoming.command, onboarding)

        if incoming.unsupported_media or (
            (incoming.photo is not None or incoming.voice is not None) and self._intake is None
        ):
            return [Reply(strings.text("common.not_yet"))]

        if incoming.button is not None:
            return await self._button(user, incoming.button)

        if incoming.voice is not None and incoming.voice_seconds > MAX_VOICE_SECONDS:
            return [Reply(strings.text("common.voice_too_long"))]

        text = incoming.text
        source: Source = "telegram_text"
        if incoming.voice is not None and self._intake is not None:
            text = await self._intake.transcribe(user, incoming.voice, incoming.voice_seconds)
            if text is None:
                return [Reply(strings.text("common.voice_failed"))]
            source = "telegram_voice"
            if onboarding:
                return await self._onboard_from_voice(user, text)

        if incoming.photo is not None:
            if onboarding:
                return [
                    Reply(strings.text("common.finish_onboarding_first")),
                    self._ask_pending(user),
                ]
            if pending is not None:
                user = await self._set_pending(user, None)
            return await self._log(user, text, incoming.photo, "telegram_photo")

        if text is None:
            return []
        if pending in _MENUS:  # typing instead of tapping closes the menu
            user = await self._set_pending(user, None)
            pending = None
        if pending is not None and pending.startswith("chk."):
            answered = await self._checkin_answer(user, pending.removeprefix("chk."), text)
            if answered is not None:
                return answered
            user = await self._set_pending(user, None)  # not an answer: log it normally
            pending = None
        if pending is not None and pending.startswith(EDIT_PREFIX) and self._intake:
            user = await self._set_pending(user, None)
            result = await self._intake.edit_meal(
                user, pending.removeprefix(EDIT_PREFIX), text, source
            )
            return await self._after_intake(user, result)
        if pending is not None and pending.startswith(CLARIFY_PREFIX) and self._intake:
            user = await self._set_pending(user, None)
            result = await self._intake.handle_clarification(user, pending, text, source)
            return await self._after_intake(user, result)
        if pending == "cmd.delete":
            user = await self._set_pending(user, None)
            pending = None
        if pending is None:
            return await self._log(user, text, None, source)
        return await self._answer(user, text)

    # --- Commands -------------------------------------------------------------------

    async def _command(self, user: User, command: str, onboarding: bool) -> list[Reply]:
        strings = self._strings(user)
        pending = user.pending_step
        if command == "start":
            if onboarding:
                return [self._ask(user, self._current_onboarding_step(user))]
            if pending is not None:  # /start also leaves any settings question or menu
                user = await self._set_pending(user, None)
            return [Reply(strings.text("common.welcome_back", name=user.name or ""))]
        if onboarding:
            return [
                Reply(strings.text("common.finish_onboarding_first")),
                self._ask(user, self._current_onboarding_step(user)),
            ]
        if command == "settings":
            user = await self._set_pending(user, "set.menu")
            return [self._ask_pending(user)]
        if command == "help":
            return [Reply(strings.text("cmd.help"))]
        if command == "delete_my_data":
            await self._set_pending(user, "cmd.delete")
            return [
                Reply(
                    strings.text("cmd.delete_confirm"),
                    [
                        [
                            Button(strings.text("button.yes_delete"), "cmd.delete|yes"),
                            Button(strings.text("button.cancel"), "cmd.delete|no"),
                        ]
                    ],
                )
            ]
        handler = self._commands.get(command)
        if handler is None:
            return [Reply(strings.text("cmd.help"))]
        if pending is not None:
            await self._set_pending(user, None)
        return await handler(user)

    # --- Buttons ----------------------------------------------------------------------

    async def _button(self, user: User, data: str) -> list[Reply]:
        strings = self._strings(user)
        step_key, _, value = data.partition(_BUTTON_SEPARATOR)
        pending = user.pending_step
        if step_key in ("log.edit", "log.del", "log.fav") and self._intake is not None:
            if pending is not None and pending.startswith("onb."):
                return [self._ask_pending(user)]
            if step_key == "log.edit":
                # The user's next message (typed or voice) becomes the fix for this meal,
                # but only if the meal is still there (else that message would be lost).
                started = await self._intake.start_edit(user, value)
                await self._set_pending(user, started.pending_step)
                return started.replies
            if pending is not None:
                await self._set_pending(user, None)
            return await self._intake.handle_button(user, step_key, value)
        if step_key == "cmd.delete":
            if pending != "cmd.delete":
                return []
            if value == "yes":
                await users_repo.delete_user(self._db, user.id)
                log.info("user_deleted_own_data")
                return [Reply(strings.text("cmd.deleted"))]
            await self._set_pending(user, None)
            return [Reply(strings.text("cmd.delete_cancelled"))]
        if step_key in ("chk.sleep", "chk.weight"):
            # The button says which question it answers, so it counts even if another
            # message came in between (e.g. a photo after the morning question).
            return await self._checkin_answer(user, step_key.removeprefix("chk."), value) or []
        if step_key != pending:
            # A button from an older message: ignore it, re-ask what's current.
            return [self._ask_pending(user)] if pending and not pending.startswith("log.") else []
        return await self._answer(user, value)

    # --- Logging ------------------------------------------------------------------------

    async def _log(
        self, user: User, text: str | None, photo: Photo | None, source: Source
    ) -> list[Reply]:
        if self._intake is None:
            return [Reply(self._strings(user).text("common.unclear"))]
        result = await self._intake.handle(user, text, photo, source)
        return await self._after_intake(user, result)

    async def _after_intake(self, user: User, result: IntakeResult) -> list[Reply]:
        if result.pending_step is not None:
            await self._set_pending(user, result.pending_step)
        return result.replies

    # --- Scheduler check-in answers -------------------------------------------------------

    async def _checkin_answer(self, user: User, question: str, answer: str) -> list[Reply] | None:
        """Store a check-in answer; None if `answer` doesn't answer the question."""
        strings = self._strings(user)
        local = self._clock().astimezone(ZoneInfo(user.timezone))
        await coaching_repo.mark_answered(self._db, user.id, day=local.date())
        if question == "sleep":
            score = answer.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
            if score not in {"1", "2", "3", "4", "5"}:
                return None
            await logs_repo.upsert_sleep(
                self._db,
                user.id,
                day=local.date(),
                hours=None,
                quality=int(score),
                raw_input=answer,
                source="telegram_button",
            )
            reply = Reply(
                strings.text("log.activity", items=strings.text("log.sleep_quality", quality=score))
            )
            today = (
                await logs_repo.day_summaries(
                    self._db, user.id, local.date(), local.date(), user.timezone
                )
            )[0]
            if today.weight_kg is None and _free_for_checkin(user):
                await self._set_pending(user, "chk.weight")
                return [reply, Reply(strings.text("chk.weight"))]
            if _free_for_checkin(user):
                await self._set_pending(user, None)
            return [reply]
        if question == "weight":
            weight_kg = parse_weight_kg(answer, user.display_units)
            if weight_kg is None:
                return None
            trend = await logs_repo.add_weight(
                self._db,
                user.id,
                weight_kg=weight_kg,
                measured_at=local,
                raw_input=answer,
                timezone=user.timezone,
                source="telegram_text",
            )
            await self._set_pending(user, None)
            units = user.display_units
            shown = format_weight(weight_kg, units)
            if trend is not None and abs(trend - weight_kg) >= 0.05:
                part = strings.text(
                    "log.weight_trend", weight=shown, trend=format_weight(trend, units)
                )
            else:
                part = strings.text("log.weight", weight=shown)
            return [Reply(strings.text("log.activity", items=part))]
        return None

    # --- Voice onboarding (D-017) -----------------------------------------------------------

    async def _onboard_from_voice(self, user: User, transcript: str) -> list[Reply]:
        """One "about me" voice note fills every onboarding answer it can.

        The LLM only pulls out the raw answers; each one goes through the SAME parser
        as the typed question, so the checks (age 18+, plausible height...) still apply.
        Anything missing or unreadable is asked the normal way afterwards.
        """
        assert self._services is not None
        local = self._clock().astimezone(ZoneInfo(user.timezone))
        result = await self._services.runner.run(
            AgentCall(
                "profile_from_voice",
                {
                    "language": user.language,
                    "display_units": user.display_units,
                    "local_time": local.strftime("%H:%M"),
                },
                message=transcript,
            ),
            ProfileDraft,
        )
        await logs_repo.log_message(
            self._db,
            user.id,
            direction="out",
            kind="profile_from_voice",
            text=None,
            usages=result.usages,
        )
        draft = result.output
        if draft is None:
            return [Reply(self._strings(user).text("common.voice_failed")), self._ask_pending(user)]
        context = StepContext(display_units=user.display_units, today=local.date())
        filled = 0
        for field_name, step_name in _VOICE_FIELDS.items():
            value = getattr(draft, field_name)
            step = steps.onboarding_step(step_name)
            if value is None or step is None:
                continue
            answer = str(value)
            if step_name == "age":
                answer = answer.lower().removeprefix("age").strip()
            outcome = step.parse(answer, context)
            if isinstance(outcome, Invalid):
                continue
            await self._save_outcome(user, outcome, answer, local)
            filled += 1
        user = await users_repo.update_user(
            self._db, user.id, UserUpdate(), pending_step=user.pending_step
        )
        current = self._current_onboarding_step(user)
        next_step = await self._first_unanswered(user, current)
        replies = [Reply(self._strings(user).text("onb.voice_filled", count=filled))]
        if next_step is None:
            user = await self._set_pending(user, None)
            return replies + await self._onboarding_summary(user)
        user = await self._set_pending(user, f"onb.{next_step.name}")
        return [*replies, self._ask(user, next_step)]

    async def _first_unanswered(self, user: User, start: Step) -> Step | None:
        """`start` or the first later onboarding step whose answer isn't stored yet."""
        profile = await users_repo.get_profile(self._db, user.id)
        weight = await users_repo.latest_weight_kg(self._db, user.id)
        answered: dict[str, bool] = {
            "name": user.name is not None,
            "sex": profile.sex is not None,
            "age": profile.birth_date is not None,
            "height": profile.height_cm is not None,
            "weight": weight is not None,
            "goal": profile.goal_weight_kg is not None,
            "activity": profile.activity_level is not None,
            "conditions": profile.conditions is not None,
            "medications": profile.medications is not None,
            "foods": profile.food_dislikes is not None,
            "wake": profile.dnd_end is not None,
            "sleep": profile.dnd_start is not None,
        }
        names = [step.name for step in steps.ONBOARDING]
        for step in steps.ONBOARDING[names.index(start.name) :]:
            if not answered.get(step.name, False):
                return step
        return None

    # --- Strangers ------------------------------------------------------------------------

    async def _handle_stranger(self, incoming: Incoming) -> list[Reply]:
        is_owner = (
            self._settings.owner_telegram_id is not None
            and incoming.telegram_id == self._settings.owner_telegram_id
        )
        if not is_owner:
            log.info("stranger_refused", telegram_id=incoming.telegram_id)
            refusal = self._catalog.for_language("en").text(
                "common.refusal", telegram_id=incoming.telegram_id
            )
            return [Reply(refusal)]
        first_step = steps.ONBOARDING[0]
        user = await users_repo.register_user(
            self._db, incoming.telegram_id, is_admin=True, first_step=f"onb.{first_step.name}"
        )
        log.info("owner_registered", user_id=str(user.id))
        return [self._ask(user, first_step)]

    # --- Answers to questions ------------------------------------------------------------------

    async def _set_pending(self, user: User, pending_step: str | None) -> User:
        return await users_repo.update_user(
            self._db, user.id, UserUpdate(), pending_step=pending_step
        )

    async def _repair_unknown_state(self, user: User) -> User:
        """Fix a pending_step this code no longer knows (e.g. a step renamed in an update).

        An unknown onboarding step restarts onboarding (answers already saved stay
        saved), so nobody ends up "onboarded" with an incomplete profile. Anything
        else unknown simply clears.
        """
        pending = user.pending_step
        if pending is None or pending in _MENUS or pending == "cmd.delete":
            return user
        if pending.startswith((CLARIFY_PREFIX, EDIT_PREFIX)):
            return user
        prefix, _, name = pending.partition(".")
        if prefix == "onb" and steps.onboarding_step(name) is None:
            log.warning("unknown_onboarding_step_restarted", user_id=str(user.id))
            return await self._set_pending(user, f"onb.{steps.ONBOARDING[0].name}")
        known = (
            prefix == "onb"
            or (prefix == "set" and name in steps.SETTINGS)
            or (prefix == "chk" and name in CHECKIN_QUESTIONS)
        )
        if not known:
            log.warning("unknown_pending_step_cleared", user_id=str(user.id))
            return await self._set_pending(user, None)
        return user

    async def _save_outcome(
        self, user: User, outcome: steps.Outcome, answer: str, now: datetime
    ) -> None:
        await users_repo.update_profile(self._db, user.id, outcome.profile_changes)
        if outcome.weight_kg is not None:
            await logs_repo.add_weight(
                self._db,
                user.id,
                weight_kg=outcome.weight_kg,
                measured_at=now,
                raw_input=answer,
                timezone=user.timezone,
                source="telegram_text",
            )
        if outcome.user_changes.model_dump(exclude_none=True):
            await users_repo.update_user(
                self._db, user.id, outcome.user_changes, pending_step=user.pending_step
            )

    async def _answer(self, user: User, answer: str) -> list[Reply]:
        pending = user.pending_step or ""
        strings = self._strings(user)

        if pending in _MENUS:
            return await self._menu_choice(user, pending, answer)

        prefix, _, step_name = pending.partition(".")
        step = (
            steps.onboarding_step(step_name) if prefix == "onb" else steps.SETTINGS.get(step_name)
        )
        if step is None:  # can't happen after _repair_unknown_state; stay safe anyway
            await self._set_pending(user, None)
            return [Reply(strings.text("common.welcome_back", name=user.name or ""))]

        now = self._clock()
        context = StepContext(display_units=user.display_units, today=now.date())
        outcome = step.parse(answer, context)
        if isinstance(outcome, Invalid):
            return [Reply(strings.text(outcome.error_key), self._buttons(user, step))]

        await self._save_outcome(user, outcome, answer, now)
        next_step: Step | None = None
        if prefix == "onb":
            following = steps.step_after(step.name)
            user = await users_repo.update_user(
                self._db, user.id, UserUpdate(), pending_step=user.pending_step
            )
            # Skip questions a voice note already answered (the timezone is always asked).
            next_step = await self._first_unanswered(user, following) if following else None
        next_pending = f"onb.{next_step.name}" if next_step else None
        user = await users_repo.update_user(
            self._db, user.id, UserUpdate(), pending_step=next_pending
        )
        if next_step is not None:
            return [self._ask(user, next_step)]
        if prefix == "onb":
            log.info("onboarding_completed", user_id=str(user.id))
            return await self._onboarding_summary(user)
        return [Reply(self._strings(user).text("common.saved"))]

    async def _menu_choice(self, user: User, menu: str, choice: str) -> list[Reply]:
        """A button tapped in one of the /settings menus."""
        strings = self._strings(user)
        if choice == "done":
            await self._set_pending(user, None)
            return [Reply(strings.text("common.closed"))]
        next_menu = {"times": "set.slots", "profile": "set.profile"}.get(choice)
        if menu == "set.menu" and next_menu is not None:
            user = await self._set_pending(user, next_menu)
            return [self._ask_pending(user)]
        setting = f"slot_{choice}" if menu == "set.slots" else choice
        if setting in steps.SETTINGS:
            user = await self._set_pending(user, f"set.{setting}")
            return [self._ask(user, steps.SETTINGS[setting])]
        return [Reply(strings.text("common.tap_button"))]

    async def _onboarding_summary(self, user: User) -> list[Reply]:
        strings = self._strings(user)
        profile = await users_repo.get_profile(self._db, user.id)
        weight_kg = await users_repo.latest_weight_kg(self._db, user.id)
        units = user.display_units
        summary = strings.text(
            "onb.done",
            name=user.name or "",
            birth=_format_birth_date(profile.birth_date, user.language)
            if profile.birth_date
            else "?",
            height=format_height(profile.height_cm, units) if profile.height_cm else "?",
            weight=format_weight(weight_kg, units) if weight_kg else "?",
            goal=format_weight(profile.goal_weight_kg, units) if profile.goal_weight_kg else "?",
            timezone=user.timezone,
            **_slot_times(profile, twelve_hour=user.language == "en" and units == "us"),
        )
        replies = [Reply(summary)]
        today = self._clock().astimezone(ZoneInfo(user.timezone)).date()
        targets = await coaching.current_targets(self._db, user, today)
        if targets is not None:
            replies.append(
                Reply(
                    strings.text(
                        "onb.targets",
                        kcal=f"{targets.kcal:,}",
                        protein=targets.protein_g,
                        per_meal=targets.protein_per_meal_g,
                        water=format_volume(targets.water_ml, units),
                        steps=f"{targets.steps:,}",
                    )
                )
            )
        if profile.conditions or profile.medications:
            replies.append(Reply(strings.text("onb.doctor_note")))
        return replies

    # --- Questions and buttons ------------------------------------------------------------------

    def _strings(self, user: User) -> Strings:
        return self._catalog.for_language(user.language)

    def _current_onboarding_step(self, user: User) -> Step:
        name = (user.pending_step or "").removeprefix("onb.")
        return steps.onboarding_step(name) or steps.ONBOARDING[0]

    def _ask_pending(self, user: User) -> Reply:
        pending = user.pending_step or ""
        if pending in _MENUS:
            question_key, choices = _MENUS[pending]
            return self._menu(user, pending, question_key, choices)
        prefix, _, name = pending.partition(".")
        if prefix == "chk":
            return checkin_question(self._strings(user), name)
        step = steps.onboarding_step(name) if prefix == "onb" else steps.SETTINGS.get(name)
        return self._ask(user, step or steps.ONBOARDING[0])

    def _ask(self, user: User, step: Step) -> Reply:
        strings = self._strings(user)
        slot_label = ""
        if step.name.startswith("slot_"):
            slot_label = strings.text(f"button.{step.name.removeprefix('slot_')}").lower()
        text = (
            strings.text(step.question_key, slot=slot_label)
            if slot_label
            else strings.text(step.question_key)
        )
        return Reply(text, self._buttons(user, step))

    def _buttons(self, user: User, step: Step) -> list[list[Button]]:
        step_key = user.pending_step or ""
        return _rows(self._strings(user), step_key, step.choices, step.choices_per_row)

    def _menu(
        self, user: User, step_key: str, question_key: str, choices: tuple[Choice, ...]
    ) -> Reply:
        return Reply(
            self._strings(user).text(question_key), _rows(self._strings(user), step_key, choices, 2)
        )


def _free_for_checkin(user: User) -> bool:
    """May a check-in set what the bot waits for? Not over a clarifying question etc."""
    return user.pending_step is None or user.pending_step.startswith(("chk.", EDIT_PREFIX))


def checkin_question(strings: Strings, question: str) -> Reply:
    """The scheduler's sleep / weight questions (sleep gets 1-5 buttons)."""
    if question == "sleep":
        return Reply(strings.text("chk.sleep"), _rows(strings, "chk.sleep", SCORE_CHOICES, 5))
    return Reply(strings.text(f"chk.{question}"))


def _rows(
    strings: Strings, step_key: str, choices: tuple[Choice, ...], per_row: int
) -> list[list[Button]]:
    buttons = [
        Button(strings.text(choice.label_key), f"{step_key}{_BUTTON_SEPARATOR}{choice.value}")
        for choice in choices
    ]
    return [buttons[start : start + per_row] for start in range(0, len(buttons), per_row)]


_PERSIAN_MONTH_NAMES = (
    "ژانویه",
    "فوریه",
    "مارس",
    "آوریل",
    "مه",
    "ژوئن",
    "ژوئیه",
    "اوت",
    "سپتامبر",
    "اکتبر",
    "نوامبر",
    "دسامبر",
)


def _format_birth_date(birth_date: date, language: Language) -> str:
    """ "Feb 3, 1991" in English; "3 فوریه 1991" in Persian. The month is spelled
    out so a day/month mix-up (02-03 vs 03-02) is obvious in the summary."""
    if language == "en":
        return f"{birth_date:%b} {birth_date.day}, {birth_date.year}"
    return f"{birth_date.day} {_PERSIAN_MONTH_NAMES[birth_date.month - 1]} {birth_date.year}"


def _slot_times(profile: Profile, *, twelve_hour: bool) -> dict[str, str]:
    """Check-in times for display: "8:00 am" for US English, "08:00" otherwise."""

    def show(clock_time: time) -> str:
        if twelve_hour:
            return clock_time.strftime("%I:%M %p").lstrip("0").lower()
        return clock_time.strftime("%H:%M")

    return {
        "morning": show(profile.slot_morning),
        "midday": show(profile.slot_midday),
        "afternoon": show(profile.slot_afternoon),
        "night": show(profile.slot_night),
    }
