"""Logging flows end to end: real database, fake LLM / USDA / speech (tests/fakes.py)."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.agents.runner import AgentRunner
from app.config import Settings
from app.contracts.coach import CoachMessage
from app.contracts.logging import (
    ActivityLogDraft,
    FoodItem,
    FoodLogDraft,
    RouteDecision,
    Volume,
)
from app.contracts.user import UserUpdate
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.errors import ContractValidationError, LlmError
from app.services.prompts import PromptLibrary
from app.services.storage import NoStorage
from app.services.usda import UsdaFood
from app.telegram.conversation import Conversation, Incoming
from app.telegram.intake import Services
from app.telegram.strings import StringCatalog
from tests.conftest import make_test_settings
from tests.db.test_conversation import NOW, OWNER_ID, command, complete_onboarding, say, tap
from tests.fakes import FakeLlm, FakeTranscriber, FakeUsda

EGGS = FoodItem(
    food_name="scrambled eggs",
    raw_amount="two eggs",
    grams=100,
    kcal_low=150,
    kcal_high=210,
    kcal_mid=180,
    protein_g=12,
    carbs_g=1,
    fat_g=14,
    fiber_g=0,
    usda_query="egg, whole, scrambled",
)
USDA_EGG = UsdaFood(
    fdc_id=171768,
    description="Egg, whole, cooked, scrambled",
    kcal_per_100g=149,
    protein_per_100g=10,
    carbs_per_100g=1.6,
    fat_per_100g=11,
    fiber_per_100g=0,
    sodium_mg_per_100g=145,
)


def food_route() -> RouteDecision:
    return RouteDecision(intent="food", confidence=0.95, needs_photo_analysis=False)


def eggs_draft(**changes: object) -> FoodLogDraft:
    values: dict[str, object] = {
        "meal_type": "breakfast",
        "items": [EGGS],
        "needs_confirmation": True,
    }
    values.update(changes)
    return FoodLogDraft.model_validate(values)


@pytest.fixture
def settings() -> Settings:
    return make_test_settings(owner_telegram_id=OWNER_ID)


@pytest.fixture
def llm() -> FakeLlm:
    return FakeLlm()


@pytest.fixture
def usda() -> FakeUsda:
    return FakeUsda({"egg, whole, scrambled": USDA_EGG})


@pytest.fixture
def transcriber() -> FakeTranscriber:
    return FakeTranscriber()


@pytest.fixture
def conversation(
    database: Database,
    settings: Settings,
    llm: FakeLlm,
    usda: FakeUsda,
    transcriber: FakeTranscriber,
) -> Conversation:
    services = Services(
        runner=AgentRunner(llm, PromptLibrary.load()),
        transcriber=transcriber,
        usda=usda,
        storage=NoStorage(),
    )
    return Conversation(
        database, settings, StringCatalog.load(), clock=lambda: NOW, services=services
    )


async def owner_id(database: Database) -> UUID:
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    return user.id


async def test_a_text_meal_is_logged_in_one_line_with_usda_numbers(
    conversation: Conversation, database: Database, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", food_route())
    llm.answer("food_from_text", eggs_draft())

    replies = await say(conversation, "two scrambled eggs")

    assert len(replies) == 1
    line = replies[0].text
    # USDA: 149 kcal/100 g x 100 g -> 150 (rounded to 5); range recentred on it.
    assert line.startswith("Logged breakfast: ~150 kcal")
    assert "\n" not in line  # a log confirmation is ONE line
    assert [button.data.split("|")[0] for button in replies[0].buttons[0]] == [
        "log.edit",
        "log.del",
    ]
    user_id = await owner_id(database)
    meals = await logs_repo.meals_on_day(database, user_id, NOW.date(), "America/Los_Angeles")
    assert len(meals) == 1 and meals[0].confirmed  # saved straight away (D-036)
    assert meals[0].items[0].usda_fdc_id == 171768
    assert round(meals[0].kcal_total) == 149
    # Both LLM calls were paid for and logged (messages are stamped with the DB clock).
    today_utc = datetime.now(UTC).date()
    assert await logs_repo.cost_on_day(database, user_id, today_utc, "UTC") > 0


async def test_an_implausible_usda_match_is_ignored(
    conversation: Conversation, database: Database, llm: FakeLlm, usda: FakeUsda
) -> None:
    await complete_onboarding(conversation)
    usda.foods["egg, whole, scrambled"] = replace(USDA_EGG, kcal_per_100g=900)
    llm.answer("route", food_route())
    llm.answer("food_from_text", eggs_draft())

    replies = await say(conversation, "two scrambled eggs")

    assert replies[0].text.startswith("Logged breakfast: ~180 kcal")  # the AI's own estimate


async def test_edit_remove_and_save_usual_buttons(
    conversation: Conversation, database: Database, llm: FakeLlm, transcriber: FakeTranscriber
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", food_route())
    llm.answer("food_from_text", eggs_draft())
    logged = await say(conversation, "two scrambled eggs")

    # ✏️ Edit, then a voice note with the fix: that meal is re-estimated in place.
    assert (await tap(conversation, logged, "✏️ Edit"))[0].text.startswith("What should I change?")
    half = FoodItem.model_validate(
        EGGS.model_dump()
        | {"grams": 50, "kcal_low": 75, "kcal_mid": 90, "kcal_high": 105}
        | {"protein_g": 6, "carbs_g": 0.5, "fat_g": 7}
    )
    llm.answer("food_correction", eggs_draft(items=[half], needs_confirmation=False))
    transcriber.text = "it was only one egg"
    fixed = await conversation.handle(Incoming(telegram_id=OWNER_ID, voice=b"ogg", voice_seconds=3))
    assert fixed[0].text.startswith("Fixed: ~75 kcal")  # USDA 149 kcal/100 g x 50 g
    user_id = await owner_id(database)
    meals = await logs_repo.meals_on_day(database, user_id, NOW.date(), "America/Los_Angeles")
    assert len(meals) == 1 and abs(meals[0].kcal_total - 74.5) < 0.01
    assert llm.tasks().count("route") == 1  # the fix was not routed as a new log
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step is None

    second = await say(conversation, "two scrambled eggs")
    assert (await tap(conversation, second, "✗ Remove"))[0].text == "Removed."
    # ✏️ Edit on the removed meal: told so, and the next message is NOT swallowed.
    gone = await tap(conversation, second, "✏️ Edit")
    assert gone[0].text == "That meal isn't there anymore."
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step is None
    user_id = await owner_id(database)
    meals = await logs_repo.meals_on_day(database, user_id, NOW.date(), "America/Los_Angeles")
    assert len(meals) == 1

    third = await say(conversation, "two scrambled eggs")
    saved = await tap(conversation, third, "⭐ Save as usual")
    assert "usual breakfast" in saved[0].text

    # "my usual breakfast": the saved items are copied, no new estimate needed.
    llm.answer("food_from_text", eggs_draft(items=[], repeat_meal_name="usual breakfast"))
    repeated = await say(conversation, "my usual breakfast")
    assert repeated[0].text.startswith("Logged breakfast: ~150 kcal")
    meals = await logs_repo.meals_on_day(database, user_id, NOW.date(), "America/Los_Angeles")
    assert len(meals) == 3 and meals[-1].confirmed


async def test_a_clarifying_question_then_the_answer_logs_the_meal(
    conversation: Conversation, database: Database, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", food_route())
    llm.answer(
        "food_from_text",
        eggs_draft(items=[], clarifying_question="How many eggs?"),
        eggs_draft(),
    )

    question = await say(conversation, "eggs")
    assert question[0].text == "How many eggs?"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and (user.pending_step or "").startswith("log.clarify|")

    logged = await say(conversation, "two")

    assert logged[0].text.startswith("Logged breakfast")
    assert "eggs\n(two)" in llm.calls[-1].text  # the original message + the answer


async def test_water_in_glasses_is_stored_in_ml(
    conversation: Conversation, database: Database, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", RouteDecision(intent="water", confidence=0.9, needs_photo_analysis=False))
    llm.answer("activity_parse", ActivityLogDraft(water=[Volume(value=2, unit="glass")]))

    replies = await say(conversation, "2 glasses of water")

    assert replies[0].text.startswith("Logged: ")
    user_id = await owner_id(database)
    today = await logs_repo.day_summaries(
        database, user_id, NOW.date(), NOW.date(), "America/Los_Angeles"
    )
    assert today[0].water_ml == 500  # 2 glasses x 250 ml (D-024)


async def test_two_bad_llm_answers_fall_back_to_a_short_message(
    conversation: Conversation, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", ContractValidationError("bad json"))

    replies = await say(conversation, "something")

    assert llm.tasks() == ["route", "route"]  # retried exactly once
    assert len(replies) == 1 and replies[0].text


async def test_an_api_outage_gives_a_reply_not_a_crash(
    conversation: Conversation, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", LlmError("anthropic status 529"))

    replies = await say(conversation, "something")

    assert llm.tasks() == ["route"]  # no retry on an outage
    assert replies and replies[0].text


async def test_a_voice_note_is_transcribed_then_logged(
    conversation: Conversation, llm: FakeLlm, transcriber: FakeTranscriber
) -> None:
    await complete_onboarding(conversation)
    llm.answer("route", food_route())
    llm.answer("food_from_text", eggs_draft())

    replies = await conversation.handle(
        Incoming(telegram_id=OWNER_ID, voice=b"OggS", voice_seconds=4)
    )

    assert transcriber.calls == 1
    assert "two eggs and toast" in llm.calls[0].text
    assert replies[0].text.startswith("Logged breakfast")


async def test_a_failed_transcription_says_so(
    conversation: Conversation, transcriber: FakeTranscriber
) -> None:
    await complete_onboarding(conversation)
    transcriber.text = None

    replies = await conversation.handle(
        Incoming(telegram_id=OWNER_ID, voice=b"OggS", voice_seconds=4)
    )

    assert "voice" in replies[0].text.lower()


async def test_coach_answers_are_cut_to_the_word_limit(
    conversation: Conversation, llm: FakeLlm
) -> None:
    await complete_onboarding(conversation)
    llm.answer(
        "route", RouteDecision(intent="question", confidence=0.9, needs_photo_analysis=False)
    )
    long_text = " ".join(["word"] * 400)
    llm.answer(
        "question",
        CoachMessage(
            language="en", text=long_text, word_count=400, attach_chart=None, voice_ok=False
        ),
    )

    replies = await say(conversation, "is rice ok at night?")

    # The check rejects it twice, so the answer is a fallback, never 400 words.
    assert llm.tasks().count("question") == 2
    assert len(replies[0].text.split()) <= 120


async def test_sleep_and_weight_check_in_answers(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    user_id = await owner_id(database)
    await users_repo.update_user(database, user_id, UserUpdate(), pending_step="chk.sleep")

    stored = await conversation.handle(Incoming(telegram_id=OWNER_ID, button="chk.sleep|4"))

    # Onboarding already recorded today's weight, so no weight question follows.
    assert [reply.text for reply in stored] == ["Logged: sleep 4/5 ✓"]
    today = await logs_repo.day_summaries(
        database, user_id, NOW.date(), NOW.date(), "America/Los_Angeles"
    )
    assert today[0].sleep_quality == 4

    await users_repo.update_user(database, user_id, UserUpdate(), pending_step="chk.weight")
    weighed = await say(conversation, "164.5")

    assert weighed[0].text.startswith("Logged: weight 164.5 lb")
    assert await users_repo.latest_weight_kg(database, user_id) == pytest.approx(74.62, abs=0.01)


async def test_delete_my_data_needs_a_yes(conversation: Conversation, database: Database) -> None:
    await complete_onboarding(conversation)

    asked = await command(conversation, "delete_my_data")
    cancelled = await tap(conversation, asked, "Cancel")
    assert "Nothing was deleted" in cancelled[0].text
    assert await users_repo.find_user(database, OWNER_ID) is not None

    asked = await command(conversation, "delete_my_data")
    deleted = await tap(conversation, asked, "Yes, delete everything")

    assert "deleted" in deleted[0].text
    assert await users_repo.find_user(database, OWNER_ID) is None
