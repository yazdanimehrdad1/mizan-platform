"""Whole conversations against a real database: onboarding, resume, settings, languages."""

from datetime import UTC, date, datetime, time

import pytest

from app.config import Settings
from app.contracts.user import UserUpdate
from app.db import users as users_repo
from app.db.database import Database
from app.telegram.conversation import Conversation, Incoming, Reply
from app.telegram.strings import StringCatalog
from tests.conftest import make_test_settings

OWNER_ID = 424242
STRANGER_ID = 777
NOW = datetime(2026, 12, 7, 16, 0, tzinfo=UTC)


@pytest.fixture
def settings() -> Settings:
    return make_test_settings(owner_telegram_id=OWNER_ID)


@pytest.fixture
def conversation(database: Database, settings: Settings) -> Conversation:
    return Conversation(database, settings, StringCatalog.load(), clock=lambda: NOW)


async def say(conversation: Conversation, text: str) -> list[Reply]:
    return await conversation.handle(Incoming(telegram_id=OWNER_ID, text=text))


async def tap(conversation: Conversation, replies: list[Reply], label: str) -> list[Reply]:
    """Tap the button with this label on the last reply that has buttons."""
    with_buttons = [reply for reply in replies if reply.buttons]
    assert with_buttons, f"no buttons to tap for {label!r}"
    for row in with_buttons[-1].buttons:
        for button in row:
            if button.label == label:
                return await conversation.handle(Incoming(telegram_id=OWNER_ID, button=button.data))
    raise AssertionError(f"no button labelled {label!r}")


async def command(
    conversation: Conversation, name: str, telegram_id: int = OWNER_ID
) -> list[Reply]:
    return await conversation.handle(Incoming(telegram_id=telegram_id, command=name))


async def complete_onboarding(
    conversation: Conversation, *, conditions: str = "None"
) -> list[Reply]:
    replies = await command(conversation, "start")
    replies = await tap(conversation, replies, "English")
    replies = await tap(conversation, replies, "US (lb, ft)")
    replies = await say(conversation, "Sam")
    replies = await tap(conversation, replies, "Female")
    replies = await say(conversation, "35")
    replies = await say(conversation, "5'7\"")
    replies = await say(conversation, "165 lb")
    replies = await say(conversation, "145")
    replies = await tap(conversation, replies, "On my feet a lot")
    if conditions == "None":
        replies = await tap(conversation, replies, "None")
    else:
        replies = await say(conversation, conditions)
    replies = await tap(conversation, replies, "None")  # medications
    replies = await say(conversation, "cilantro")  # foods
    replies = await say(conversation, "6:30am")
    replies = await say(conversation, "10:30 pm")
    return await tap(conversation, replies, "Pacific (Los Angeles)")


async def test_strangers_are_refused_and_told_their_id(conversation: Conversation) -> None:
    replies = await command(conversation, "start", telegram_id=STRANGER_ID)

    assert len(replies) == 1
    assert "invite-only" in replies[0].text
    assert str(STRANGER_ID) in replies[0].text


async def test_stranger_messages_create_no_user(
    conversation: Conversation, database: Database
) -> None:
    await conversation.handle(Incoming(telegram_id=STRANGER_ID, text="hello"))

    assert await database.find_user_id(STRANGER_ID) is None


async def test_owner_onboarding_saves_a_correct_profile(
    conversation: Conversation, database: Database
) -> None:
    replies = await complete_onboarding(conversation)

    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    assert (user.name, user.language, user.display_units) == ("Sam", "en", "us")
    assert (user.timezone, user.is_admin, user.pending_step) == ("America/Los_Angeles", True, None)

    profile = await users_repo.get_profile(database, user.id)
    assert profile.sex == "female"
    assert profile.birth_date == date(1991, 12, 7)
    assert profile.height_cm == 170.2
    assert profile.goal_weight_kg == 65.77  # 145 lb, stored in kg
    assert profile.activity_level == "moderate"
    assert (profile.conditions, profile.medications) == ("", "")  # answered "none"
    assert profile.food_dislikes == "cilantro"
    assert (profile.dnd_end, profile.dnd_start) == (time(6, 30), time(22, 30))
    assert profile.slot_morning == time(8, 0)
    assert await users_repo.latest_weight_kg(database, user.id) == 74.84

    # Summary + starting targets; no doctor note without conditions/medications.
    assert len(replies) == 2
    assert "kcal" in replies[1].text
    summary = replies[0].text
    for expected in (
        "Sam",
        "Dec 7, 1991",
        "5'7\"",
        "165 lb",
        "145 lb",
        "8:00 am",
        "America/Los_Angeles",
    ):
        assert expected in summary


async def test_conditions_trigger_the_doctor_note(conversation: Conversation) -> None:
    replies = await complete_onboarding(conversation, conditions="type 2 diabetes")

    assert len(replies) == 3
    assert "doctor" in replies[-1].text


async def test_invalid_answer_keeps_the_same_question(conversation: Conversation) -> None:
    replies = await command(conversation, "start")
    replies = await tap(conversation, replies, "English")
    replies = await tap(conversation, replies, "US (lb, ft)")
    replies = await say(conversation, "Sam")
    replies = await tap(conversation, replies, "Male")
    replies = await say(conversation, "40")

    replies = await say(conversation, "very tall")

    assert "didn't get that height" in replies[0].text
    replies = await say(conversation, "180 cm")
    assert "weight" in replies[0].text.lower()


async def test_start_resumes_an_unfinished_onboarding(conversation: Conversation) -> None:
    replies = await command(conversation, "start")
    replies = await tap(conversation, replies, "English")
    replies = await tap(conversation, replies, "US (lb, ft)")

    resumed = await command(conversation, "start")

    assert resumed[0].text.startswith("What should I call you?")


async def test_old_buttons_are_ignored(conversation: Conversation) -> None:
    first_question = await command(conversation, "start")
    await tap(conversation, first_question, "English")

    # Tap the language button again on the old message: units is still asked.
    replies = await tap(conversation, first_question, "فارسی")

    assert "units" in replies[0].text


async def test_settings_change_language_and_replies_switch_to_persian(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)

    menu = await command(conversation, "settings")
    question = await tap(conversation, menu, "Language")
    saved = await tap(conversation, question, "فارسی")

    assert saved[0].text == "ذخیره شد ✓"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.language == "fa"
    # Without LLM services a free message gets the "not sure what to log" text, in Persian.
    answer = await say(conversation, "سلام")
    assert answer[0].text.startswith("مطمئن نیستم")


async def test_mixed_language_gets_persian_fixed_texts(conversation: Conversation) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")
    question = await tap(conversation, menu, "Language")

    saved = await tap(conversation, question, "Mixed / ترکیبی")

    assert saved[0].text == "ذخیره شد ✓"


async def test_settings_change_a_check_in_time(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)

    menu = await command(conversation, "settings")
    slot_menu = await tap(conversation, menu, "Check-in times")
    question = await tap(conversation, slot_menu, "Morning")
    assert "morning" in question[0].text
    saved = await say(conversation, "7:15am")

    assert saved[0].text == "Saved ✓"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    profile = await users_repo.get_profile(database, user.id)
    assert profile.slot_morning == time(7, 15)


async def test_settings_change_timezone_by_typing(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")
    await tap(conversation, menu, "Timezone")

    saved = await say(conversation, "europe/berlin")

    assert saved[0].text == "Saved ✓"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.timezone == "Europe/Berlin"


async def test_settings_wait_until_onboarding_is_finished(conversation: Conversation) -> None:
    replies = await command(conversation, "start")
    await tap(conversation, replies, "English")

    replies = await command(conversation, "settings")

    assert replies[0].text == "Let's finish setting up first."
    assert "units" in replies[1].text


async def test_done_closes_the_settings_menu(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")

    closed = await tap(conversation, menu, "Done")

    assert closed[0].text == "OK."
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step is None


async def test_typing_while_a_menu_is_open_closes_it_and_handles_the_message(
    conversation: Conversation,
) -> None:
    await complete_onboarding(conversation)
    await command(conversation, "settings")

    replies = await say(conversation, "had oatmeal")

    # Handled like any free message (here: no LLM, so "not sure"), not "tap a button".
    assert replies[0].text.startswith("Not sure what to log")


async def test_start_leaves_a_settings_question(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")
    await tap(conversation, menu, "Timezone")

    replies = await command(conversation, "start")

    assert replies[0].text.startswith("Welcome back")
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step is None


async def test_a_profile_answer_can_be_corrected_in_settings(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")
    profile_menu = await tap(conversation, menu, "Profile")
    question = await tap(conversation, profile_menu, "Height")
    assert "height" in question[0].text.lower()

    saved = await say(conversation, "5'9\"")

    assert saved[0].text == "Saved ✓"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    assert (await users_repo.get_profile(database, user.id)).height_cm == 175.3


async def test_an_unknown_onboarding_step_restarts_onboarding(
    conversation: Conversation, database: Database
) -> None:
    await command(conversation, "start")
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    # Simulate a step that a later code version removed.
    await users_repo.update_user(database, user.id, UserUpdate(), pending_step="onb.removed_step")

    replies = await say(conversation, "anything")

    assert "Which language" in replies[0].text  # back to the first question, not "done"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.pending_step == "onb.language"


async def test_metric_onboarding_stores_metric_answers(
    conversation: Conversation, database: Database
) -> None:
    replies = await command(conversation, "start")
    replies = await tap(conversation, replies, "English")
    replies = await tap(conversation, replies, "Metric (kg, cm)")
    for answer in ("Ana", None, "40", "165", "80", "70"):
        if answer is None:
            replies = await tap(conversation, replies, "Female")
        else:
            replies = await say(conversation, answer)

    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and user.display_units == "metric"
    profile = await users_repo.get_profile(database, user.id)
    assert (profile.height_cm, profile.goal_weight_kg) == (165.0, 70.0)
    assert await users_repo.latest_weight_kg(database, user.id) == 80.0


async def test_persian_onboarding_uses_persian_texts_and_digits(
    conversation: Conversation, database: Database
) -> None:
    replies = await command(conversation, "start")
    replies = await tap(conversation, replies, "فارسی")
    assert "واحد" in replies[0].text  # the units question, in Persian
    replies = await tap(conversation, replies, "متریک (kg، cm)")
    replies = await say(conversation, "سارا")
    replies = await tap(conversation, replies, "زن")
    replies = await say(conversation, "۳۵ سال")
    replies = await say(conversation, "۱۶۵ سانت")
    replies = await say(conversation, "۸۰ کیلو")

    assert "هدف" in replies[0].text
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None and (user.name, user.language) == ("سارا", "fa")
    profile = await users_repo.get_profile(database, user.id)
    assert profile.height_cm == 165.0
    assert await users_repo.latest_weight_kg(database, user.id) == 80.0


async def test_unreadable_files_get_a_polite_answer(conversation: Conversation) -> None:
    await complete_onboarding(conversation)

    replies = await conversation.handle(Incoming(telegram_id=OWNER_ID, unsupported_media=True))

    assert "can't read that kind of file" in replies[0].text


async def test_photos_from_strangers_are_refused(conversation: Conversation) -> None:
    replies = await conversation.handle(Incoming(telegram_id=STRANGER_ID, unsupported_media=True))

    assert "invite-only" in replies[0].text


def test_error_reply_is_bilingual(conversation: Conversation) -> None:
    text = conversation.error_reply().text

    assert "went wrong" in text and "مشکل" in text


async def test_voice_replies_can_be_switched_on_in_settings(
    conversation: Conversation, database: Database
) -> None:
    await complete_onboarding(conversation)
    menu = await command(conversation, "settings")
    question = await tap(conversation, menu, "Replies: text or voice")

    saved = await tap(conversation, question, "Voice notes")

    assert saved[0].text == "Saved ✓"
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    assert (await users_repo.get_profile(database, user.id)).message_mode == "voice"
