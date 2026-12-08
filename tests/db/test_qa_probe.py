"""Regression tests for defects found in the Phases 2-7 QA review (now fixed)."""

from collections.abc import Callable
from datetime import datetime, timedelta

from app.agents.runner import AgentRunner
from app.contracts.logging import FoodLogDraft, RouteDecision
from app.contracts.user import UserUpdate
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


async def test_edit_tapped_during_a_check_in_fixes_the_meal_not_the_answer(
    database: Database,
) -> None:
    """✏️ Edit while the morning sleep question waits: the next message edits the meal."""
    llm = FakeLlm()
    llm.answer("morning", coach(30))
    llm.answer("route", RouteDecision(intent="food", confidence=0.9, needs_photo_analysis=False))
    llm.answer(
        "food_from_text",
        FoodLogDraft.model_validate(
            {"meal_type": "breakfast", "items": [EGGS], "needs_confirmation": False}
        ),
    )
    conversation = conversation_with(database, llm, lambda: NOW)
    await complete_onboarding(conversation)
    logged = await say(conversation, "two eggs")
    scheduler = build_scheduler(database, llm, SETTINGS, TimedSender())
    await scheduler.tick(NOW + timedelta(minutes=1))  # morning: "How did you sleep?"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step == "chk.sleep"

    edit_button = logged[0].buttons[0][0].data
    assert edit_button.startswith("log.edit|")
    await conversation.handle(Incoming(telegram_id=OWNER_ID, button=edit_button))
    llm.answer(
        "food_correction",
        FoodLogDraft.model_validate(
            {"meal_type": "breakfast", "items": [EGGS], "needs_confirmation": False}
        ),
    )
    replies = await say(conversation, "3")  # "3 eggs", not a sleep score of 3

    assert replies[0].text.startswith("Fixed:")
    day = await logs_repo.day_summaries(database, user.id, NOW.date(), NOW.date(), user.timezone)
    assert day[0].sleep_quality is None


async def test_an_unanswered_edit_gives_way_to_the_next_check_in(database: Database) -> None:
    llm = FakeLlm()
    llm.answer("morning", coach(30))
    conversation = conversation_with(database, llm, lambda: NOW)
    await complete_onboarding(conversation)
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    stale_edit = "log.edit|00000000-0000-0000-0000-000000000001"
    await users_repo.update_user(database, user.id, UserUpdate(), pending_step=stale_edit)

    scheduler = build_scheduler(database, llm, SETTINGS, TimedSender())
    await scheduler.tick(NOW + timedelta(minutes=1))  # morning slot asks about sleep

    after = await users_repo.find_user(database, OWNER_ID)
    assert after is not None and after.pending_step == "chk.sleep"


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
