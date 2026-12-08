"""A simulated week of the minute scheduler: fake clock, fake LLM, real database.

The clock advances 10 minutes per tick from Monday 08:00 (Los Angeles) through
the next Monday morning. We check the promises in MASTER_PROMPT §7: at most one
message per slot, at most one reminder, nothing inside do-not-disturb hours, a
Monday report, a Sunday weekly summary (Sonnet) with new targets, and the owner's
cost alert at most once a day.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.agents.runner import AgentRunner
from app.config import Settings
from app.contracts.coach import CoachMessage, WeeklyAnalysis
from app.contracts.user import ProfileUpdate
from app.core.scheduler import in_dnd
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.db.logs import MealItemRecord, MealRecord
from app.errors import ExternalServiceError
from app.services.prompts import PromptLibrary
from app.services.reports import Reports
from app.services.scheduler import Scheduler
from app.telegram.conversation import Conversation
from app.telegram.replies import Reply
from app.telegram.strings import StringCatalog
from tests.conftest import make_test_settings
from tests.db.test_conversation import NOW, OWNER_ID, complete_onboarding
from tests.fakes import FakeLlm

LOCAL = ZoneInfo("America/Los_Angeles")
TICK = timedelta(minutes=10)
BEDTIME, WAKE = time(22, 30), time(6, 30)  # from complete_onboarding


def coach(word_total: int) -> CoachMessage:
    return CoachMessage(language="en", text=" ".join(["fine"] * word_total), word_count=word_total)


@dataclass
class TimedSender:
    """Records every send with the (fake) time it happened."""

    now: datetime = NOW
    sent: list[tuple[datetime, int, list[Reply]]] = field(
        default_factory=list[tuple[datetime, int, list[Reply]]]
    )

    async def send(self, telegram_id: int, replies: list[Reply]) -> None:
        self.sent.append((self.now, telegram_id, replies))


def lunch(day: date) -> MealRecord:
    item = MealItemRecord(
        food_name="rice and chicken",
        grams=350,
        kcal=600,
        protein_g=40,
        carbs_g=70,
        fat_g=15,
        fiber_g=3,
        estimate_low_kcal=500,
        estimate_high_kcal=700,
        usda_fdc_id=None,
        raw_input="rice and chicken",
        source="ai_estimate",
    )
    return MealRecord(
        eaten_at=datetime(day.year, day.month, day.day, 12, 0, tzinfo=LOCAL),
        meal_type="lunch",
        confidence=0.8,
        confirmed=True,
        raw_input="rice and chicken",
        source="telegram_text",
        items=[item],
    )


@pytest.fixture
def llm() -> FakeLlm:
    fake = FakeLlm()
    fake.answer("morning", coach(30))
    fake.answer("night_wrapup", coach(45))
    fake.answer("weekly_report", coach(120))
    fake.answer(
        "weekly_analysis",
        WeeklyAnalysis(
            headline="Steady week",
            went_well=["logged lunch daily"],
            fell_short=["water"],
            target_change_reason="formula",
            focus_next_week="more water",
        ),
    )
    return fake


def build_scheduler(
    database: Database, llm: FakeLlm, settings: Settings, sender: TimedSender
) -> Scheduler:
    runner = AgentRunner(llm, PromptLibrary.load())
    return Scheduler(
        db=database,
        settings=settings,
        catalog=StringCatalog.load(),
        runner=runner,
        reports=Reports(database, runner),
        sender=sender,
    )


async def onboard(database: Database, settings: Settings) -> None:
    conversation = Conversation(database, settings, StringCatalog.load(), clock=lambda: NOW)
    await complete_onboarding(conversation)


async def simulate_week(database: Database, llm: FakeLlm) -> TimedSender:
    settings = make_test_settings(owner_telegram_id=OWNER_ID, daily_cost_alert_usd=1000)
    await onboard(database, settings)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    sender = TimedSender()
    scheduler = build_scheduler(database, llm, settings, sender)

    now, end = NOW, NOW + timedelta(days=7)
    logged_days: set[date] = set()
    while now <= end:
        local = now.astimezone(LOCAL)
        if local.hour >= 12 and local.date() not in logged_days:
            await logs_repo.insert_meal(database, user.id, lunch(local.date()))
            logged_days.add(local.date())
        sender.now = now
        await scheduler.tick(now)
        now += TICK
    return sender


async def test_a_simulated_week_keeps_the_scheduler_promises(
    database: Database, llm: FakeLlm
) -> None:
    sender = await simulate_week(database, llm)

    sends = sender.sent
    assert sends, "nothing was sent all week"
    per_day: dict[date, int] = {}
    for moment, _telegram_id, _replies in sends:
        local = moment.astimezone(LOCAL)
        assert not in_dnd(local.time(), BEDTIME, WAKE), f"sent during DND at {local}"
        per_day[local.date()] = per_day.get(local.date(), 0) + 1
    # The default budget: 3 check-ins or reminders a day, plus the night wrap-up (D-035).
    assert max(per_day.values()) <= 4

    texts = [reply.text for _moment, _telegram_id, replies in sends for reply in replies]
    # Every morning asks about sleep; every night sends the wrap-up table.
    assert sum("How did you sleep" in text for text in texts) >= 7
    assert sum(text.startswith("Today\n") for text in texts) == 7

    # Sunday night: the Analyst runs once, then the report and next week's targets.
    assert llm.tasks().count("weekly_analysis") == 1
    assert any("Next week's daily targets" in text for text in texts)
    # Charts are real PNGs, celebrations real GIFs.
    photos = [
        reply.attachment
        for _moment, _telegram_id, replies in sends
        for reply in replies
        if reply.attachment is not None
    ]
    assert photos
    signatures = {"photo": b"\x89PNG", "animation": b"GIF8"}
    assert all(photo.data[:4] == signatures[photo.kind] for photo in photos)
    # A full week of lunches earns the 7-day streak celebration, once.
    assert sum(photo.kind == "animation" for photo in photos) == 1


async def test_each_slot_is_recorded_once_per_day(database: Database, llm: FakeLlm) -> None:
    await simulate_week(database, llm)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None

    tuesday = (NOW + timedelta(days=1)).astimezone(LOCAL).date()
    states = await coaching_repo.slot_states(database, user.id, tuesday)

    assert set(states) == {"morning", "midday", "afternoon", "night"}
    assert states["morning"].question == "sleep"


async def test_the_owner_gets_one_cost_alert_per_day(database: Database, llm: FakeLlm) -> None:
    # Message costs are stamped with the database clock, so this test uses real time.
    settings = make_test_settings(owner_telegram_id=OWNER_ID, daily_cost_alert_usd=1.0)
    await onboard(database, settings)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    await logs_repo.log_message(
        database, user.id, direction="out", kind="test", text=None, extra_cost_usd=1.5
    )
    sender = TimedSender()
    scheduler = build_scheduler(database, llm, settings, sender)

    for _ in range(3):
        await scheduler.tick(datetime.now(UTC))

    alerts = [
        replies[0].text
        for _moment, telegram_id, replies in sender.sent
        if telegram_id == OWNER_ID and replies[0].text.startswith("Cost alert")
    ]
    assert alerts == ["Cost alert: $1.50 spent today in total (alert at $1.00). Most: Sam, $1.50."]


class BrokenVoice:
    async def synthesize(self, text: str) -> tuple[bytes, float]:
        raise ExternalServiceError("speech endpoint gone")


async def test_a_voice_failure_still_sends_the_text(database: Database, llm: FakeLlm) -> None:
    settings = make_test_settings(owner_telegram_id=OWNER_ID, daily_cost_alert_usd=1000)
    await onboard(database, settings)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    await users_repo.update_profile(database, user.id, ProfileUpdate(message_mode="voice"))
    sender = TimedSender()
    runner = AgentRunner(llm, PromptLibrary.load())
    scheduler = Scheduler(
        db=database,
        settings=settings,
        catalog=StringCatalog.load(),
        runner=runner,
        reports=Reports(database, runner),
        sender=sender,
        synthesizer=BrokenVoice(),
    )

    await scheduler.tick(NOW)  # Monday 08:00: the morning slot

    texts = [reply.text for _at, _to, replies in sender.sent for reply in replies]
    assert texts[0] == " ".join(["fine"] * 30)  # the coach text, without a voice note
    assert sender.sent[0][2][0].attachment is None


async def test_a_skipped_sunday_night_still_sets_next_weeks_targets(
    database: Database, llm: FakeLlm
) -> None:
    settings = make_test_settings(owner_telegram_id=OWNER_ID, daily_cost_alert_usd=1000)
    await onboard(database, settings)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    # Bedtime 20:30: the 21:00 night slot falls inside do-not-disturb every day.
    await users_repo.update_profile(database, user.id, ProfileUpdate(dnd_start=time(20, 30)))
    scheduler = build_scheduler(database, llm, settings, TimedSender())
    sunday_evening = datetime(2026, 12, 13, 20, 0, tzinfo=LOCAL)
    for slot in ("morning", "midday", "afternoon"):
        await coaching_repo.record_slot(
            database, user.id, day=sunday_evening.date(), slot=slot, status="answered"
        )

    await scheduler.tick(sunday_evening + timedelta(minutes=1))  # 20:01: night is due... in DND
    await scheduler.tick(datetime(2026, 12, 13, 21, 5, tzinfo=LOCAL))

    states = await coaching_repo.slot_states(database, user.id, sunday_evening.date())
    assert states["night"].status == "skipped"
    next_monday = sunday_evening.date() + timedelta(days=1)
    assert await coaching_repo.targets_for(database, user.id, next_monday) is not None
