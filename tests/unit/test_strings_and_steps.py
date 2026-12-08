"""UI texts exist in both languages, and each step understands its answers."""

import re
from datetime import date

import pytest

from app.contracts.user import ProfileUpdate
from app.telegram import steps
from app.telegram.steps import Invalid, Outcome, StepContext
from app.telegram.strings import StringCatalog

CONTEXT = StepContext(display_units="us", today=date(2026, 12, 7))


def test_english_and_persian_have_the_same_keys_and_placeholders() -> None:
    files = StringCatalog.load().files()
    english, persian = files["en"], files["fa"]

    assert english.all_keys() == persian.all_keys()
    for key in english.all_keys():
        english_fields = set(re.findall(r"{(\w+)}", english.text(key)))
        persian_fields = set(re.findall(r"{(\w+)}", persian.text(key)))
        assert english_fields == persian_fields, key


def test_every_text_the_steps_use_exists() -> None:
    english = StringCatalog.load().for_language("en")
    all_steps = [*steps.ONBOARDING, *steps.SETTINGS.values()]
    used_keys = {step.question_key for step in all_steps}
    used_keys |= {choice.label_key for step in all_steps for choice in step.choices}
    used_keys |= {choice.label_key for choice in (*steps.SETTINGS_MENU, *steps.SLOT_MENU)}

    assert used_keys <= english.all_keys()


def test_mixed_language_uses_persian_texts() -> None:
    catalog = StringCatalog.load()
    assert catalog.for_language("mixed").text("common.saved") == catalog.for_language("fa").text(
        "common.saved"
    )


def parse(step_name: str, answer: str) -> Outcome | Invalid:
    step = steps.onboarding_step(step_name)
    assert step is not None
    return step.parse(answer, CONTEXT)


def test_age_becomes_an_approximate_birth_date() -> None:
    outcome = parse("age", "35")
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.birth_date == date(1991, 12, 7)


def test_birth_date_is_accepted_as_is() -> None:
    outcome = parse("age", "1990-05-14")
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.birth_date == date(1990, 5, 14)


@pytest.mark.parametrize("answer", ["17", "2010-01-01"])
def test_minors_are_refused(answer: str) -> None:
    assert parse("age", answer) == Invalid("onb.error.minor")


def test_button_steps_accept_typed_values_too() -> None:
    outcome = parse("activity", "Very Active")
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.activity_level == "very_active"
    assert parse("activity", "couch") == Invalid("common.tap_button")


@pytest.mark.parametrize("answer", ["none", "None", "no", "هیچ", "ندارم"])
def test_none_answers_save_an_empty_answer(answer: str) -> None:
    # "" = answered "nothing" (so the question isn't asked again); NULL = never asked.
    assert parse("conditions", answer) == Outcome(profile_changes=ProfileUpdate(conditions=""))


def test_free_text_is_saved_and_length_limited() -> None:
    outcome = parse("medications", "Ozempic 0.5 mg weekly")
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.medications == "Ozempic 0.5 mg weekly"
    assert parse("medications", "x" * 501) == Invalid("onb.error.text")


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("america/new_york", "America/New_York"), ("Asia/Tehran", "Asia/Tehran")],
)
def test_typed_timezones_are_matched_case_insensitively(typed: str, expected: str) -> None:
    outcome = parse("timezone", typed)
    assert isinstance(outcome, Outcome)
    assert outcome.user_changes.timezone == expected


def test_unknown_timezone_is_rejected() -> None:
    assert parse("timezone", "Mars/Olympus") == Invalid("onb.error.timezone")


def test_wake_and_sleep_set_the_do_not_disturb_window() -> None:
    wake, bedtime = parse("wake", "6:30am"), parse("sleep", "10:30pm")
    assert isinstance(wake, Outcome) and isinstance(bedtime, Outcome)
    assert str(wake.profile_changes.dnd_end) == "06:30:00"
    assert str(bedtime.profile_changes.dnd_start) == "22:30:00"


def test_onboarding_order_ends_after_timezone() -> None:
    assert steps.ONBOARDING[0].name == "language"
    assert steps.step_after("units") == steps.onboarding_step("name")
    assert steps.step_after("timezone") is None


@pytest.mark.parametrize("answer", ["35 years", "35 years old", "35 yo", "۳۵ سال"])
def test_age_with_words(answer: str) -> None:
    outcome = parse("age", answer)
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.birth_date == date(1991, 12, 7)


def test_birth_date_with_slashes() -> None:
    outcome = parse("age", "1990/05/14")
    assert isinstance(outcome, Outcome)
    assert outcome.profile_changes.birth_date == date(1990, 5, 14)


@pytest.mark.parametrize("answer", ["No.", "nothing really", "هیچی", "None!"])
def test_more_ways_of_saying_none(answer: str) -> None:
    assert parse("conditions", answer) == Outcome(profile_changes=ProfileUpdate(conditions=""))


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("PST", "America/Los_Angeles"), ("Tehran", "Asia/Tehran"), ("eastern", "America/New_York")],
)
def test_timezone_nicknames(typed: str, expected: str) -> None:
    outcome = parse("timezone", typed)
    assert isinstance(outcome, Outcome)
    assert outcome.user_changes.timezone == expected


@pytest.mark.parametrize("typed", ["Factory", "EST5EDT"])
def test_odd_official_names_without_a_slash_are_rejected(typed: str) -> None:
    assert parse("timezone", typed) == Invalid("onb.error.timezone")


def test_bedtime_step_reads_a_bare_eleven_as_pm() -> None:
    outcome = parse("sleep", "11")
    assert isinstance(outcome, Outcome)
    assert str(outcome.profile_changes.dnd_start) == "23:00:00"


def test_every_button_fits_telegrams_64_byte_limit() -> None:
    # Button data is "<pending_step>|<value>"; the longest pending step is a settings one.
    all_steps = [*steps.ONBOARDING, *steps.SETTINGS.values()]
    longest_pending = max(
        [f"set.{name}" for name in steps.SETTINGS]
        + [f"onb.{step.name}" for step in steps.ONBOARDING]
        + ["set.menu", "set.slots", "set.profile"],
        key=len,
    )
    values = [choice.value for step in all_steps for choice in step.choices]
    values += [c.value for c in (*steps.SETTINGS_MENU, *steps.SLOT_MENU, *steps.PROFILE_MENU)]
    assert all(len(f"{longest_pending}|{value}".encode()) <= 64 for value in values)
