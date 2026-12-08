"""The questions the bot asks, and how each answer is understood. Pure: no I/O.

A `Step` is one question: its text key, its optional buttons, and a `parse` function
that turns the answer (a typed text, or the value of the tapped button) into either
an `Outcome` (what to save) or `Invalid` (which error to show before asking again).

The same steps serve onboarding (`onb.<name>`) and /settings (`set.<name>`).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from app.contracts.user import DisplayUnits, ProfileUpdate, Slot, UserUpdate
from app.services.dates import parse_birth_date
from app.services.units import normalize, parse_clock_time, parse_height_cm, parse_weight_kg

MAX_FREE_TEXT = 500
MIN_AGE, MAX_AGE = 18, 100

# Typed answers that mean "nothing to report" (English and Persian), compared after
# dropping punctuation, so "No." and "nothing really" count too.
_NONE_ANSWERS = {
    "none",
    "no",
    "nope",
    "nothing",
    "nothing really",
    "na",
    "n a",
    "nah",
    "no thanks",
    "هیچ",
    "هیچی",
    "نه",
    "ندارم",
    "خیر",
    "هیچ چیز",
}

# Common names people type instead of an official timezone name.
_TIMEZONE_NICKNAMES = {
    "pacific": "America/Los_Angeles",
    "pst": "America/Los_Angeles",
    "pdt": "America/Los_Angeles",
    "mountain": "America/Denver",
    "mst": "America/Denver",
    "mdt": "America/Denver",
    "central": "America/Chicago",
    "cst": "America/Chicago",
    "cdt": "America/Chicago",
    "eastern": "America/New_York",
    "est": "America/New_York",
    "edt": "America/New_York",
    "tehran": "Asia/Tehran",
    "iran": "Asia/Tehran",
    "تهران": "Asia/Tehran",
    "ایران": "Asia/Tehran",
    "london": "Europe/London",
    "uk": "Europe/London",
}


@dataclass(frozen=True)
class Choice:
    """One button: its label (a UI text key) and the value it sends."""

    label_key: str
    value: str


@dataclass(frozen=True)
class StepContext:
    display_units: DisplayUnits
    today: date


@dataclass(frozen=True)
class Outcome:
    """What a valid answer changes."""

    user_changes: UserUpdate = field(default_factory=UserUpdate)
    profile_changes: ProfileUpdate = field(default_factory=ProfileUpdate)
    weight_kg: float | None = None


@dataclass(frozen=True)
class Invalid:
    error_key: str


Parser = Callable[[str, StepContext], Outcome | Invalid]


@dataclass(frozen=True)
class Step:
    name: str
    question_key: str
    parse: Parser
    choices: tuple[Choice, ...] = ()
    choices_per_row: int = 2


# --- Parsers -----------------------------------------------------------------


def _choice_parser(choices: tuple[Choice, ...], build: Callable[[str], Outcome]) -> Parser:
    """For button steps: accept a button value (or its value typed by hand)."""
    allowed = {choice.value for choice in choices}

    def parse(answer: str, _context: StepContext) -> Outcome | Invalid:
        value = normalize(answer).replace(" ", "_")
        return build(value) if value in allowed else Invalid("common.tap_button")

    return parse


def _parse_name(answer: str, _context: StepContext) -> Outcome | Invalid:
    name = " ".join(answer.split())
    if not 1 <= len(name) <= 80:
        return Invalid("onb.error.name")
    return Outcome(user_changes=UserUpdate(name=name))


def _parse_age(answer: str, context: StepContext) -> Outcome | Invalid:
    cleaned = normalize(answer).replace("/", "-")
    cleaned = re.sub(r"\s*(years?( old)?|yrs?|y/?o|سال(ه)?)$", "", cleaned)
    today = context.today
    if re.fullmatch(r"\d{1,3}", cleaned):
        age = int(cleaned)
        # Approximate birth date from age: same day and month, `age` years ago.
        birth_date = _years_before(today, age)
    else:
        parsed = parse_birth_date(answer, month_first=context.display_units == "us")
        if parsed is None:
            return Invalid("onb.error.age")
        birth_date = parsed
        age = (
            today.year
            - birth_date.year
            - ((today.month, today.day) < (birth_date.month, birth_date.day))
        )
    if age < MIN_AGE:
        return Invalid("onb.error.minor")
    if age > MAX_AGE:
        return Invalid("onb.error.age")
    return Outcome(profile_changes=ProfileUpdate(birth_date=birth_date))


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February in a non-leap year
        return day.replace(year=day.year - years, day=28)


def _parse_height(answer: str, context: StepContext) -> Outcome | Invalid:
    height_cm = parse_height_cm(answer, context.display_units)
    if height_cm is None:
        return Invalid("onb.error.height")
    return Outcome(profile_changes=ProfileUpdate(height_cm=height_cm))


def _parse_weight(answer: str, context: StepContext) -> Outcome | Invalid:
    weight_kg = parse_weight_kg(answer, context.display_units)
    if weight_kg is None:
        return Invalid("onb.error.weight")
    return Outcome(weight_kg=weight_kg)


def _parse_goal(answer: str, context: StepContext) -> Outcome | Invalid:
    weight_kg = parse_weight_kg(answer, context.display_units)
    if weight_kg is None:
        return Invalid("onb.error.weight")
    return Outcome(profile_changes=ProfileUpdate(goal_weight_kg=weight_kg))


def _free_text_parser(build: Callable[[str], ProfileUpdate]) -> Parser:
    """For "type it, or tap None" steps. "None" is saved as an empty text, which
    means "answered: nothing" (NULL would mean "not asked yet")."""

    def parse(answer: str, _context: StepContext) -> Outcome | Invalid:
        text = answer.strip()
        words_only = re.sub(r"[^\w\s]", " ", normalize(text))
        if " ".join(words_only.split()) in _NONE_ANSWERS:
            return Outcome(profile_changes=build(""))
        if len(text) > MAX_FREE_TEXT:
            return Invalid("onb.error.text")
        return Outcome(profile_changes=build(text))

    return parse


def _time_parser(column: str, window_start_hour: int) -> Parser:
    """For time-of-day answers stored in profile column `column`.

    `window_start_hour` decides what a bare "11" means for this question
    (see `parse_clock_time`).
    """

    def parse(answer: str, _context: StepContext) -> Outcome | Invalid:
        clock_time = parse_clock_time(answer, window_start_hour)
        if clock_time is None:
            return Invalid("onb.error.time")
        return Outcome(profile_changes=ProfileUpdate.model_validate({column: clock_time}))

    return parse


@cache
def _timezones_by_lowercase() -> dict[str, str]:
    """Official timezone names that contain a "/" (skips odd ones like "EST", "Factory")."""
    return {name.lower(): name for name in available_timezones() if "/" in name}


def warm_caches() -> None:
    """Load the timezone list now (it reads many small files) rather than mid-chat."""
    _timezones_by_lowercase()


def _parse_timezone(answer: str, _context: StepContext) -> Outcome | Invalid:
    typed = answer.strip()
    name = _TIMEZONE_NICKNAMES.get(typed.lower()) or _timezones_by_lowercase().get(
        typed.replace(" ", "_").lower()
    )
    if name is None:
        return Invalid("onb.error.timezone")
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return Invalid("onb.error.timezone")
    return Outcome(user_changes=UserUpdate(timezone=name))


# --- Step definitions -----------------------------------------------------------

_LANGUAGES = (Choice("button.en", "en"), Choice("button.fa", "fa"), Choice("button.mixed", "mixed"))
_UNITS = (Choice("button.us", "us"), Choice("button.metric", "metric"))
_SEXES = (Choice("button.male", "male"), Choice("button.female", "female"))
_ACTIVITY = (
    Choice("button.sedentary", "sedentary"),
    Choice("button.light", "light"),
    Choice("button.moderate", "moderate"),
    Choice("button.very_active", "very_active"),
)
_NONE = (Choice("button.none", "none"),)
_TIMEZONES = (
    Choice("button.tz_los_angeles", "America/Los_Angeles"),
    Choice("button.tz_denver", "America/Denver"),
    Choice("button.tz_chicago", "America/Chicago"),
    Choice("button.tz_new_york", "America/New_York"),
    Choice("button.tz_tehran", "Asia/Tehran"),
    Choice("button.tz_london", "Europe/London"),
)

LANGUAGE = Step(
    "language",
    "onb.language",
    _choice_parser(
        _LANGUAGES,
        lambda value: Outcome(user_changes=UserUpdate.model_validate({"language": value})),
    ),
    _LANGUAGES,
    choices_per_row=3,
)
UNITS = Step(
    "units",
    "onb.units",
    _choice_parser(
        _UNITS,
        lambda value: Outcome(user_changes=UserUpdate.model_validate({"display_units": value})),
    ),
    _UNITS,
)
TIMEZONE = Step("timezone", "onb.timezone", _parse_timezone, _TIMEZONES)
_REPLIES = (Choice("button.reply_text", "text"), Choice("button.reply_voice", "voice"))
REPLIES = Step(
    "replies",
    "settings.replies",
    _choice_parser(
        _REPLIES,
        lambda value: Outcome(
            profile_changes=ProfileUpdate.model_validate({"message_mode": value})
        ),
    ),
    _REPLIES,
)
_REMINDER_COUNTS = tuple(Choice(f"button.score_{count}", str(count)) for count in (1, 2, 3, 4, 5))
REMINDERS = Step(
    "reminders",
    "settings.reminders",
    _choice_parser(
        _REMINDER_COUNTS,
        lambda value: Outcome(
            profile_changes=ProfileUpdate.model_validate({"daily_reminders": int(value)})
        ),
    ),
    _REMINDER_COUNTS,
    choices_per_row=5,
)

ONBOARDING: tuple[Step, ...] = (
    LANGUAGE,
    UNITS,
    Step("name", "onb.name", _parse_name),
    Step(
        "sex",
        "onb.sex",
        _choice_parser(
            _SEXES,
            lambda value: Outcome(profile_changes=ProfileUpdate.model_validate({"sex": value})),
        ),
        _SEXES,
    ),
    Step("age", "onb.age", _parse_age),
    Step("height", "onb.height", _parse_height),
    Step("weight", "onb.weight", _parse_weight),
    Step("goal", "onb.goal", _parse_goal),
    Step(
        "activity",
        "onb.activity",
        _choice_parser(
            _ACTIVITY,
            lambda value: Outcome(
                profile_changes=ProfileUpdate.model_validate({"activity_level": value})
            ),
        ),
        _ACTIVITY,
    ),
    Step(
        "conditions",
        "onb.conditions",
        _free_text_parser(lambda text: ProfileUpdate(conditions=text)),
        _NONE,
    ),
    Step(
        "medications",
        "onb.medications",
        _free_text_parser(lambda text: ProfileUpdate(medications=text)),
        _NONE,
    ),
    Step(
        "foods",
        "onb.foods",
        _free_text_parser(lambda text: ProfileUpdate(food_dislikes=text)),
        _NONE,
    ),
    # Wake time ends the do-not-disturb window; bedtime starts it.
    Step("wake", "onb.wake", _time_parser("dnd_end", window_start_hour=3)),
    Step("sleep", "onb.sleep", _time_parser("dnd_start", window_start_hour=18)),
    TIMEZONE,
)

SLOTS: tuple[Slot, ...] = ("morning", "midday", "afternoon", "night")
# Where each check-in's 12-hour window starts, to read a bare "4:30" sensibly.
_SLOT_WINDOW_START: dict[Slot, int] = {"morning": 4, "midday": 10, "afternoon": 12, "night": 17}

# Profile answers that can be corrected later from /settings -> Profile.
PROFILE_FIELDS: tuple[str, ...] = (
    "name",
    "age",
    "height",
    "weight",
    "goal",
    "activity",
    "conditions",
    "medications",
    "foods",
    "wake",
    "sleep",
)

# Settings reuse onboarding steps; check-in times get one step per slot.
SETTINGS: dict[str, Step] = {
    "language": LANGUAGE,
    "units": UNITS,
    "timezone": TIMEZONE,
    "replies": REPLIES,
    "reminders": REMINDERS,
    **{step.name: step for step in ONBOARDING if step.name in PROFILE_FIELDS},
    **{
        f"slot_{slot}": Step(
            f"slot_{slot}",
            "settings.slot_time",
            _time_parser(f"slot_{slot}", _SLOT_WINDOW_START[slot]),
        )
        for slot in SLOTS
    },
}

# Menu buttons. "done" closes a menu without changing anything.
_DONE = Choice("button.done", "done")
SETTINGS_MENU = (
    Choice("button.language", "language"),
    Choice("button.units", "units"),
    Choice("button.timezone", "timezone"),
    Choice("button.times", "times"),
    Choice("button.profile", "profile"),
    Choice("button.replies", "replies"),
    Choice("button.reminders", "reminders"),
    _DONE,
)
SLOT_MENU = (*(Choice(f"button.{slot}", slot) for slot in SLOTS), _DONE)
PROFILE_MENU = (*(Choice(f"button.field_{field}", field) for field in PROFILE_FIELDS), _DONE)


def onboarding_step(name: str) -> Step | None:
    return next((step for step in ONBOARDING if step.name == name), None)


def step_after(name: str) -> Step | None:
    """The onboarding step after `name`, or None when onboarding is complete."""
    names = [step.name for step in ONBOARDING]
    position = names.index(name)
    return ONBOARDING[position + 1] if position + 1 < len(ONBOARDING) else None
