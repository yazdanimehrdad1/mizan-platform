"""What the bot says back to a message: onboarding, /settings, and the echo fallback.

This holds the logic, but knows nothing about Telegram's library: it takes a plain
`Incoming` (who, and what they typed, tapped or commanded) and returns `Reply`
objects (text + buttons). `bot.py` translates between these and Telegram. That
split lets the tests drive whole conversations against a real database without
faking Telegram.

What the bot is waiting for is stored in `users.pending_step`:
  "onb.<step>"   an onboarding question       "set.menu"     the /settings menu
  "set.<step>"   a settings question          "set.slots"    the check-in time menu
  NULL           nothing; free messages       "set.profile"  the profile-fields menu
                 are echoed (logging arrives in Phase 2)

Menus never trap anyone: "Done" closes them, and typing a message (or /start)
closes them too, so the message is handled normally.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time

from app.config import Settings
from app.contracts.user import Language, Profile, User, UserUpdate
from app.db import users as users_repo
from app.db.database import Database
from app.log import get_logger
from app.services.units import format_height, format_weight
from app.telegram import steps
from app.telegram.steps import Choice, Invalid, Step, StepContext
from app.telegram.strings import StringCatalog, Strings

log = get_logger(__name__)

# Telegram limits button data to 64 bytes; "set.slot_afternoon|..." stays well under.
_BUTTON_SEPARATOR = "|"

# pending_step of each menu -> (question text key, buttons).
_MENUS: dict[str, tuple[str, tuple[Choice, ...]]] = {
    "set.menu": ("settings.menu", steps.SETTINGS_MENU),
    "set.slots": ("settings.slot_menu", steps.SLOT_MENU),
    "set.profile": ("settings.profile_menu", steps.PROFILE_MENU),
}


@dataclass(frozen=True)
class Button:
    label: str
    data: str


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: list[list[Button]] = field(default_factory=list[list[Button]])


@dataclass(frozen=True)
class Incoming:
    """One thing the user did. Exactly one of text / button / command is set."""

    telegram_id: int
    text: str | None = None
    button: str | None = None  # the button's data, e.g. "onb.sex|female"
    command: str | None = None  # without the slash, e.g. "start"
    unsupported_media: bool = False  # a photo / voice note / file we can't read yet


class Conversation:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        catalog: StringCatalog,
        clock: Callable[[], datetime],
    ) -> None:
        self._db = db
        self._settings = settings
        self._catalog = catalog
        self._clock = clock  # returns "now" (timezone-aware); injected so tests control it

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

        strings = self._catalog.for_language(user.language)
        pending = user.pending_step
        onboarding = pending is not None and pending.startswith("onb.")

        if incoming.command == "start":
            if onboarding:
                return [self._ask(user, self._current_onboarding_step(user))]
            if pending is not None:  # /start also leaves any settings question or menu
                user = await self._set_pending(user, None)
            return [Reply(strings.text("common.welcome_back", name=user.name or ""))]

        if incoming.command == "settings":
            if onboarding:
                return [
                    Reply(strings.text("common.finish_onboarding_first")),
                    self._ask(user, self._current_onboarding_step(user)),
                ]
            user = await self._set_pending(user, "set.menu")
            return [self._ask_pending(user)]

        if incoming.unsupported_media:
            return [Reply(strings.text("common.not_yet"))]

        if incoming.button is not None:
            step_key, _, value = incoming.button.partition(_BUTTON_SEPARATOR)
            if step_key != pending:
                # A button from an older message: ignore it, re-ask what's current.
                return [self._ask_pending(user)] if pending else []
            return await self._answer(user, value)

        if incoming.text is not None:
            if pending in _MENUS:  # typing instead of tapping closes the menu
                user = await self._set_pending(user, None)
                pending = None
            if pending is None:
                return [Reply(strings.text("common.echo", text=incoming.text[:200]))]
            return await self._answer(user, incoming.text)

        return []

    async def _set_pending(self, user: User, pending_step: str | None) -> User:
        return await users_repo.update_user(
            self._db, user.id, UserUpdate(), pending_step=pending_step
        )

    async def _repair_unknown_state(self, user: User) -> User:
        """Fix a pending_step this code no longer knows (e.g. a step renamed in an update).

        An unknown onboarding step restarts onboarding (answers already saved stay
        saved), so nobody ends up "onboarded" with an incomplete profile. An unknown
        settings step simply closes settings.
        """
        pending = user.pending_step
        if pending is None or pending in _MENUS:
            return user
        prefix, _, name = pending.partition(".")
        if prefix == "onb" and steps.onboarding_step(name) is None:
            log.warning("unknown_onboarding_step_restarted", user_id=str(user.id))
            return await self._set_pending(user, f"onb.{steps.ONBOARDING[0].name}")
        if prefix != "onb" and (prefix != "set" or name not in steps.SETTINGS):
            log.warning("unknown_pending_step_cleared", user_id=str(user.id))
            return await self._set_pending(user, None)
        return user

    # --- Strangers ----------------------------------------------------------------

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

    # --- Answers ------------------------------------------------------------------

    async def _answer(self, user: User, answer: str) -> list[Reply]:
        pending = user.pending_step or ""
        strings = self._catalog.for_language(user.language)

        if pending in _MENUS:
            return await self._menu_choice(user, pending, answer)

        prefix, _, step_name = pending.partition(".")
        step = (
            steps.onboarding_step(step_name) if prefix == "onb" else steps.SETTINGS.get(step_name)
        )
        if step is None:  # can't happen after _repair_unknown_state; stay safe anyway
            await self._set_pending(user, None)
            return [Reply(strings.text("common.welcome_back", name=user.name or ""))]

        context = StepContext(display_units=user.display_units, today=self._clock().date())
        outcome = step.parse(answer, context)
        if isinstance(outcome, Invalid):
            return [Reply(strings.text(outcome.error_key), self._buttons(user, step))]

        await users_repo.update_profile(self._db, user.id, outcome.profile_changes)
        if outcome.weight_kg is not None:
            await users_repo.add_weight(
                self._db,
                user.id,
                weight_kg=outcome.weight_kg,
                measured_at=self._clock(),
                raw_input=answer,
            )

        next_step = steps.step_after(step.name) if prefix == "onb" else None
        next_pending = f"onb.{next_step.name}" if next_step else None
        user = await users_repo.update_user(
            self._db, user.id, outcome.user_changes, pending_step=next_pending
        )
        if next_step is not None:
            return [self._ask(user, next_step)]
        if prefix == "onb":
            log.info("onboarding_completed", user_id=str(user.id))
            return await self._onboarding_summary(user)
        return [Reply(self._catalog.for_language(user.language).text("common.saved"))]

    async def _menu_choice(self, user: User, menu: str, choice: str) -> list[Reply]:
        """A button tapped in one of the /settings menus."""
        strings = self._catalog.for_language(user.language)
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
        strings = self._catalog.for_language(user.language)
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
        if profile.conditions or profile.medications:
            replies.append(Reply(strings.text("onb.doctor_note")))
        return replies

    # --- Questions and buttons ------------------------------------------------------

    def _current_onboarding_step(self, user: User) -> Step:
        name = (user.pending_step or "").removeprefix("onb.")
        return steps.onboarding_step(name) or steps.ONBOARDING[0]

    def _ask_pending(self, user: User) -> Reply:
        pending = user.pending_step or ""
        if pending in _MENUS:
            question_key, choices = _MENUS[pending]
            return self._menu(user, pending, question_key, choices)
        prefix, _, name = pending.partition(".")
        step = steps.onboarding_step(name) if prefix == "onb" else steps.SETTINGS.get(name)
        return self._ask(user, step or steps.ONBOARDING[0])

    def _ask(self, user: User, step: Step) -> Reply:
        strings = self._catalog.for_language(user.language)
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
        strings = self._catalog.for_language(user.language)
        return _rows(strings, step_key, step.choices, step.choices_per_row)

    def _menu(
        self, user: User, step_key: str, question_key: str, choices: tuple[Choice, ...]
    ) -> Reply:
        strings = self._catalog.for_language(user.language)
        return Reply(strings.text(question_key), _rows(strings, step_key, choices, 2))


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
