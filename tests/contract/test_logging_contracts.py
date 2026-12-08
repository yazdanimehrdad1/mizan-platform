"""LLM output contracts (MASTER_PROMPT §4): strict shapes, sane bounds, prompts in sync."""

import pytest
from pydantic import BaseModel, ValidationError

from app.contracts.coach import CoachMessage, WeeklyAnalysis
from app.contracts.logging import (
    ActivityLogDraft,
    FoodItem,
    FoodLogDraft,
    ProfileDraft,
    RouteDecision,
)
from app.services.prompts import TASK_MODULES, PromptLibrary

ITEM: dict[str, object] = {
    "food_name": "rice",
    "raw_amount": "a cup",
    "grams": 158,
    "kcal_low": 180,
    "kcal_high": 240,
    "kcal_mid": 205,
    "protein_g": 4.3,
    "carbs_g": 45,
    "fat_g": 0.4,
    "fiber_g": 0.6,
}

# A clarifying question is ONE short question (the code also cuts it to 30 words).
LONG_QUESTION: dict[str, object] = {
    "meal_type": "lunch",
    "items": [],
    "needs_confirmation": False,
    "clarifying_question": "why? " * 100,
}

VALID: list[tuple[type[BaseModel], dict[str, object]]] = [
    (RouteDecision, {"intent": "food", "confidence": 0.9, "needs_photo_analysis": False}),
    (FoodItem, ITEM),
    (FoodLogDraft, {"meal_type": "lunch", "items": [ITEM], "needs_confirmation": False}),
    (ActivityLogDraft, {"water": [{"value": 2, "unit": "glass"}]}),
    (ProfileDraft, {"name": "Sam", "height": "5 ft 7 in"}),
    (CoachMessage, {"language": "fa", "text": "آفرین", "word_count": 1}),
    (
        WeeklyAnalysis,
        {
            "headline": "Good week",
            "went_well": ["protein"],
            "fell_short": [],
            "target_change_reason": "adaptive TDEE",
            "focus_next_week": "steps",
        },
    ),
]


@pytest.mark.parametrize(("contract", "payload"), VALID)
def test_valid_payloads_parse(contract: type[BaseModel], payload: dict[str, object]) -> None:
    contract.model_validate(payload)


@pytest.mark.parametrize(("contract", "payload"), VALID)
def test_unknown_keys_are_rejected(contract: type[BaseModel], payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        contract.model_validate({**payload, "surprise": 1})


@pytest.mark.parametrize(
    ("contract", "payload"),
    [
        (RouteDecision, {"intent": "dance", "confidence": 0.9, "needs_photo_analysis": False}),
        (RouteDecision, {"intent": "food", "confidence": 1.5, "needs_photo_analysis": False}),
        (FoodItem, {**ITEM, "grams": 0}),
        (FoodItem, {**ITEM, "kcal_mid": -5}),
        (ActivityLogDraft, {"water": [{"value": 2, "unit": "bucket"}]}),
        (ActivityLogDraft, {"sleep_quality_1_5": 6}),
        (ActivityLogDraft, {"steps": 1_000_000}),
        (CoachMessage, {"language": "de", "text": "hallo", "word_count": 1}),
        (
            FoodLogDraft,
            LONG_QUESTION,
        ),
        (ActivityLogDraft, {"water": [{"value": 50_000, "unit": "ml"}]}),
    ],
)
def test_out_of_range_values_are_rejected(
    contract: type[BaseModel], payload: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        contract.model_validate(payload)


def test_every_task_has_its_prompt_and_module() -> None:
    library = PromptLibrary.load()
    for task in TASK_MODULES:
        pair = library.for_task(task)
        assert pair.task_system.strip(), task
        assert pair.cached_system.strip(), task
