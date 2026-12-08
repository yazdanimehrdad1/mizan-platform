"""The smart scheduler's decisions (MASTER_PROMPT §7, FEATURE_SPEC Module 4). Pure.

Given the user's local time, their check-in slots, do-not-disturb hours, what is
already logged today and what was already sent today, decide what to do now:

* send a slot's message (with at most ONE question, and only one that isn't
  answered yet);
* send at most one reminder for an unanswered question (never stack messages);
* or skip a slot, with the reason recorded.

Daily reminder budget (D-035): the user picks how many check-in messages they get
per day (default 3, /settings). Every message sent before the night wrap-up counts:
the morning, midday and afternoon check-ins and the follow-up reminders. The night
wrap-up is the day's summary, not a reminder, so it is always sent.

`app/services/scheduler.py` calls this every minute and does the sending (D-011).
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Literal

from app.contracts.user import Slot

SLOT_ORDER: tuple[Slot, ...] = ("morning", "midday", "afternoon", "night")
LATE_WINDOW = timedelta(hours=3)  # a slot more than 3 h late (bot was down) is skipped
REMIND_AFTER = timedelta(minutes=90)
WATER_BEHIND_SHARE = 0.4  # at midday, under 40% of the water target -> a nudge

Question = Literal["sleep", "weight", "meal_missing", "water", "steps", "workout"]
DEFAULT_DAILY_REMINDERS = 3


@dataclass(frozen=True)
class DayFacts:
    """What is already logged today (local day)."""

    sleep_logged: bool
    weighed_in: bool
    meal_types: tuple[str, ...]
    water_ml: float
    water_target_ml: float | None
    steps_known: bool
    workout_logged: bool


@dataclass(frozen=True)
class SlotRecord:
    status: Literal["pending", "sent", "skipped", "answered"]
    question: str | None
    sent_at: datetime | None
    reminded_at: datetime | None


@dataclass(frozen=True)
class SendSlot:
    slot: Slot
    question: Question | None
    meal: str | None = None  # for meal_missing
    coach_task: str | None = None  # "morning" / "night_wrapup" (40-60 words)
    weekly_report: bool = False  # Monday morning: last 7 days with charts
    weekly_summary: bool = False  # Sunday night: week summary + next week's targets


@dataclass(frozen=True)
class Remind:
    slot: Slot
    question: str


@dataclass(frozen=True)
class Skip:
    slot: Slot
    reason: Literal["dnd", "missed", "all_logged", "budget"]


Action = SendSlot | Remind | Skip


def in_dnd(moment: time, dnd_start: time | None, dnd_end: time | None) -> bool:
    """Is `moment` inside do-not-disturb (bedtime -> wake time, may cross midnight)?"""
    if dnd_start is None or dnd_end is None or dnd_start == dnd_end:
        return False
    if dnd_start < dnd_end:
        return dnd_start <= moment < dnd_end
    return moment >= dnd_start or moment < dnd_end


def decide(
    *,
    now: datetime,
    slots: dict[Slot, time],
    dnd_start: time | None,
    dnd_end: time | None,
    facts: DayFacts,
    records: dict[str, SlotRecord],
    daily_reminders: int = DEFAULT_DAILY_REMINDERS,
) -> Action | None:
    """The single thing to do right now, or None. `now` is the user's local time."""
    quiet = in_dnd(now.time(), dnd_start, dnd_end)
    budget_left = daily_reminders - reminders_used(records)
    # By clock time, not by name: someone may set "morning" later than "midday".
    ordered = sorted(SLOT_ORDER, key=lambda slot: slots[slot])
    for slot in ordered:
        if slot in records:
            continue
        slot_moment = _at(now, slots[slot])
        if now < slot_moment:
            break  # later slots aren't due either
        if in_dnd(slots[slot], dnd_start, dnd_end):
            # Recorded (nothing is sent) so the skip is visible and Sunday's
            # targets still get computed (app/services/scheduler.py).
            return Skip(slot, "dnd")
        if quiet:
            return None  # never send during do-not-disturb
        if now - slot_moment > LATE_WINDOW:
            return Skip(slot, "missed")
        action = _slot_message(slot, now, facts)
        if isinstance(action, SendSlot) and slot != "night" and budget_left <= 0:
            return Skip(slot, "budget")
        return action
    if quiet or budget_left <= 0:
        return None
    return _reminder(now, slots, ordered, records, facts)


def reminders_used(records: dict[str, SlotRecord]) -> int:
    """Check-in messages already sent today: day slots that went out, plus reminders."""
    sent_slots = sum(
        1
        for slot, record in records.items()
        if slot != "night" and record.status != "skipped" and record.sent_at is not None
    )
    reminders = sum(1 for record in records.values() if record.reminded_at is not None)
    return sent_slots + reminders


def still_open(question: str, facts: DayFacts) -> bool:
    """Is this check-in question still unanswered by what's logged? (No reminder if not.)"""
    if question == "sleep":
        return not facts.sleep_logged
    if question == "weight":
        return not facts.weighed_in
    if question == "meal_missing":
        return not ({"breakfast", "lunch"} & set(facts.meal_types))
    if question == "water":
        target = facts.water_target_ml
        return bool(target) and facts.water_ml < (target or 0) * WATER_BEHIND_SHARE
    if question == "steps":
        return not facts.steps_known
    if question == "workout":
        return not facts.workout_logged
    return False


def _at(now: datetime, clock_time: time) -> datetime:
    return now.replace(hour=clock_time.hour, minute=clock_time.minute, second=0, microsecond=0)


def _slot_message(slot: Slot, now: datetime, facts: DayFacts) -> Action:
    weekday = now.weekday()  # Monday = 0, Sunday = 6
    if slot == "morning":
        question: Question | None = None
        if still_open("sleep", facts):
            question = "sleep"
        elif still_open("weight", facts):
            question = "weight"
        return SendSlot(slot, question, coach_task="morning", weekly_report=weekday == 0)
    if slot == "midday":
        if still_open("meal_missing", facts):
            return SendSlot(slot, "meal_missing", meal="lunch")
        if still_open("water", facts):
            return SendSlot(slot, "water")
        return Skip(slot, "all_logged")
    if slot == "afternoon":
        if still_open("steps", facts):
            return SendSlot(slot, "steps")
        if still_open("workout", facts):
            return SendSlot(slot, "workout")
        return Skip(slot, "all_logged")
    return SendSlot(slot, None, coach_task="night_wrapup", weekly_summary=weekday == 6)


def _reminder(
    now: datetime,
    slots: dict[Slot, time],
    ordered: list[Slot],
    records: dict[str, SlotRecord],
    facts: DayFacts,
) -> Remind | None:
    """One reminder for the latest question, if it's still unanswered (by a reply OR by
    what got logged meanwhile, e.g. Apple Health steps) and the next slot isn't close."""
    recorded: list[Slot] = [name for name in ordered if name in records]
    if not recorded:
        return None
    slot: Slot = recorded[-1]  # only the most recent recorded slot can be reminded
    record = records[slot]
    if (
        record.status != "sent"
        or record.question is None
        or record.sent_at is None
        or record.reminded_at is not None
        or now - record.sent_at < REMIND_AFTER
        or not still_open(record.question, facts)
    ):
        return None
    for next_slot in ordered[ordered.index(slot) + 1 :]:
        if _at(now, slots[next_slot]) - now < timedelta(minutes=30):
            return None  # the next check-in is about to go out; don't stack
    return Remind(slot, record.question)
