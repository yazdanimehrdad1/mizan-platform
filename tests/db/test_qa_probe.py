"""Regression tests for defects found in the Phases 2-7 QA review (now fixed)."""

from collections.abc import Callable
from datetime import datetime, timedelta

from app.agents.runner import AgentRunner
from app.contracts.logging import FoodLogDraft, RouteDecision
from app.contracts.user import UserUpdate
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.services.prompts import PromptLibrary
from app.services.storage import NoStorage
from app.telegram.conversation import Conversation, Incoming
from app.telegram.intake import Services
from app.telegram.strings import StringCatalog
from tests.conftest import make_test_settings
from tests.db.test_conversation import NOW, OWNER_ID, complete_onboarding, say
from tests.db.test_intake import EGGS
from tests.db.test_scheduler import TimedSender, build_scheduler, coach
from tests.fakes import FakeLlm

SETTINGS = make_test_settings(owner_telegram_id=OWNER_ID, daily_cost_alert_usd=1000)


def conversation_with(
    database: Database, llm: FakeLlm, clock: Callable[[], datetime]
) -> Conversation:
    services = Services(
        runner=AgentRunner(llm, PromptLibrary.load()),
        transcriber=None,
        usda=None,
        storage=NoStorage(),
    )
    return Conversation(database, SETTINGS, StringCatalog.load(), clock=clock, services=services)


async def test_tapping_ok_on_a_meal_stops_the_midday_reminder(database: Database) -> None:
    llm = FakeLlm()
    llm.answer("morning", coach(30))
    llm.answer("route", RouteDecision(intent="food", confidence=0.9, needs_photo_analysis=False))
    llm.answer(
        "food_from_text",
        FoodLogDraft.model_validate(
            {"meal_type": "lunch", "items": [EGGS], "needs_confirmation": True}
        ),
    )
    now = [NOW]  # 08:00 Los Angeles, Monday
    conversation = conversation_with(database, llm, lambda: now[0])
    await complete_onboarding(conversation)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    await coaching_repo.record_slot(
        database, user.id, day=NOW.date(), slot="morning", status="answered"
    )
    now[0] = NOW + timedelta(hours=3)  # 11:00: lunch logged, not confirmed yet
    logged = await say(conversation, "two eggs")
    sender = TimedSender()
    scheduler = build_scheduler(database, llm, SETTINGS, sender)
    midday = NOW + timedelta(hours=4, minutes=31)
    await scheduler.tick(midday)
    assert "correct?" in sender.sent[-1][2][0].text

    ok_button = logged[0].buttons[0][0].data  # the user taps the check mark
    await conversation.handle(Incoming(telegram_id=OWNER_ID, button=ok_button))
    sender.sent.clear()
    for minutes in range(0, 180, 10):
        await scheduler.tick(midday + timedelta(minutes=minutes))

    # Today: "Reminder: What did you have for lunch? A photo is enough."
    assert [reply.text for _at, _to, replies in sender.sent for reply in replies] == []


async def test_a_check_in_does_not_drop_a_pending_clarifying_question(
    database: Database,
) -> None:
    llm = FakeLlm()
    llm.answer("morning", coach(30))
    conversation = conversation_with(database, llm, lambda: NOW)
    await complete_onboarding(conversation)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    clarify = "log.clarify|00000000-0000-0000-0000-000000000001"
    await users_repo.update_user(database, user.id, UserUpdate(), pending_step=clarify)

    scheduler = build_scheduler(database, llm, SETTINGS, TimedSender())
    await scheduler.tick(NOW + timedelta(minutes=1))  # morning slot asks about sleep

    after = await users_repo.find_user(database, OWNER_ID)
    assert after is not None and after.pending_step == clarify  # today: "chk.sleep"


async def test_a_sleep_score_tap_counts_after_another_message(database: Database) -> None:
    conversation = conversation_with(database, FakeLlm(), lambda: NOW)
    await complete_onboarding(conversation)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    # The morning question set chk.sleep; a photo or /today in between cleared it.
    await users_repo.update_user(database, user.id, UserUpdate(), pending_step=None)

    replies = await conversation.handle(Incoming(telegram_id=OWNER_ID, button="chk.sleep|4"))

    day = await logs_repo.day_summaries(database, user.id, NOW.date(), NOW.date(), user.timezone)
    assert replies and day[0].sleep_quality == 4  # today: no reply, nothing stored
