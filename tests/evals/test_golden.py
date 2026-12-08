"""Golden-message evals against the real model (`make eval`; costs money: ~$0.05 a run).

Not part of `make test`/CI (marker `eval`). Each case sends a real prompt through
the same AgentRunner the bot uses and checks the answer against what a person
would accept: the right intent, a sane calorie range, the length limit.
Skipped when ANTHROPIC_API_KEY is not set.
"""

from collections.abc import AsyncIterator

import pytest

from app.agents.runner import AgentCall, AgentRunner
from app.config import Settings
from app.contracts.coach import CoachMessage
from app.contracts.logging import ActivityLogDraft, FoodLogDraft, RouteDecision
from app.services.llm import AnthropicLlm
from app.services.prompts import PromptLibrary
from app.services.units import mass_to_kg
from app.telegram.intake import check_food_draft, word_limit_check

pytestmark = pytest.mark.eval

CONTEXT: dict[str, object] = {
    "language": "en",
    "display_units": "us",
    "local_time": "12:40",
    "weekday": "Tuesday",
    "saved_meals": [],
    "has_photo": False,
}


@pytest.fixture
async def runner() -> AsyncIterator[AgentRunner]:
    settings = Settings()  # the real .env: evals use the real key
    if settings.anthropic_api_key is None:
        pytest.skip("ANTHROPIC_API_KEY not set")
    llm = AnthropicLlm(settings.anthropic_api_key.get_secret_value())
    try:
        yield AgentRunner(llm, PromptLibrary.load())
    finally:
        await llm.close()


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("2 eggs and toast", "food"),
        ("دو لیوان آب خوردم", "water"),
        ("squats 3x10 at 135", "workout"),
        ("164.2", "weight"),
        ("slept badly, maybe 5 hours", "checkin"),
        ("is rice ok at night?", "question"),
        ("actually it was 3 eggs not 2", "correct"),
    ],
)
async def test_router(runner: AgentRunner, message: str, intent: str) -> None:
    result = await runner.run(AgentCall("route", CONTEXT, message=message), RouteDecision)
    assert result.output is not None
    assert result.output.intent == intent


@pytest.mark.parametrize(
    ("message", "low", "high"),
    [
        ("2 scrambled eggs and a slice of toast", 250, 450),
        ("a bowl of ghormeh sabzi with rice", 550, 1100),
        ("a grande latte with whole milk", 150, 300),
    ],
)
async def test_food_estimates(runner: AgentRunner, message: str, low: int, high: int) -> None:
    result = await runner.run(
        AgentCall("food_from_text", CONTEXT, message=message, thinking=True),
        FoodLogDraft,
        check_food_draft,
    )
    assert result.output is not None
    total = sum(item.kcal_mid for item in result.output.items)
    assert low <= total <= high, total


async def test_night_wrapup_respects_the_word_limit(runner: AgentRunner) -> None:
    context = {
        **CONTEXT,
        "name": "Sam",
        "local_time": "21:00",
        "today": {"kcal": 1650, "protein_g": 128, "water": "70 fl oz", "steps": 8200},
        "targets": {"kcal": 1690, "protein_g": 135, "water": "88 fl oz", "steps": 7000},
        "streak_days": 5,
    }
    result = await runner.run(
        AgentCall("night_wrapup", context), CoachMessage, word_limit_check("night_wrapup")
    )
    assert result.output is not None


# --- MASTER_PROMPT §8 seed cases (input + expected fields + tolerance) ----------------------


@pytest.mark.parametrize(
    ("message", "item_count", "kcal_range", "protein_range"),
    [
        (
            "200 g kuku sabzi with a palm-sized piece of sangak bread",
            2,
            (450, 550),
            (12, 30),
        ),
        (
            "Half a 70-calorie flatbread, 2 scrambled eggs,"
            " 2 spoons homemade mashed potato with butter",
            3,
            (235, 385),
            (10, 22),
        ),
    ],
)
async def test_seed_food_cases(
    runner: AgentRunner,
    message: str,
    item_count: int,
    kcal_range: tuple[int, int],
    protein_range: tuple[int, int],
) -> None:
    result = await runner.run(
        AgentCall("food_from_text", CONTEXT, message=message, thinking=True),
        FoodLogDraft,
        check_food_draft,
    )
    assert result.output is not None
    items = result.output.items
    assert len(items) == item_count, [item.food_name for item in items]
    total_kcal = sum(item.kcal_mid for item in items)
    total_protein = sum(item.protein_g for item in items)
    assert kcal_range[0] <= total_kcal <= kcal_range[1], total_kcal
    assert protein_range[0] <= total_protein <= protein_range[1], total_protein


async def test_seed_squats_3x10_at_135_lb(runner: AgentRunner) -> None:
    result = await runner.run(
        AgentCall("activity_parse", CONTEXT, message="Squats 3x10 at 135 lb"), ActivityLogDraft
    )
    assert result.output is not None
    entries = [entry for workout in result.output.workouts for entry in workout.exercises]
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.sets, entry.reps) == (3, 10)
    assert entry.load is not None
    # The LLM reports the user's unit; code converts (D-024): 135 lb = 61.2 kg.
    assert mass_to_kg(entry.load.value, entry.load.unit) == pytest.approx(61.2, abs=0.1)


async def test_seed_slept_badly_like_2(runner: AgentRunner) -> None:
    result = await runner.run(
        AgentCall("activity_parse", CONTEXT, message="slept badly, like 2"), ActivityLogDraft
    )
    assert result.output is not None
    assert result.output.sleep_quality_1_5 == 2
