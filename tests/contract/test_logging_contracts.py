"""LLM output contracts (MASTER_PROMPT §4): strict shapes, sane bounds, prompts in sync."""

from typing import cast

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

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


# --- Structured-output schema limits (D-038) -----------------------------------------------

# Anthropic docs, "Schema complexity limits": per request, at most 24 optional
# parameters and 16 parameters with union types (anyOf or a type list such as
# ["string", "null"]). Over that the API answers 400 "Schema is too complex".
MAX_OPTIONAL_FIELDS = 24
MAX_UNION_FIELDS = 16


def _schema_counts(schema: dict[str, object]) -> tuple[int, int]:
    """(optional fields, union-typed fields) across the schema and its $defs."""
    objects: list[dict[str, object]] = [schema]
    definitions = schema.get("$defs")
    if isinstance(definitions, dict):
        objects += [
            cast(dict[str, object], value)
            for value in cast(dict[str, object], definitions).values()
            if isinstance(value, dict)
        ]
    optional = unions = 0
    for item in objects:
        properties = item.get("properties")
        if not isinstance(properties, dict):
            continue
        required = item.get("required")
        required_names: set[str] = (
            set(cast(list[str], required)) if isinstance(required, list) else set()
        )
        for name, field in cast(dict[str, object], properties).items():
            optional += name not in required_names
            if isinstance(field, dict):
                field_schema = cast(dict[str, object], field)
                unions += "anyOf" in field_schema or isinstance(field_schema.get("type"), list)
    return optional, unions


@pytest.mark.parametrize(
    "contract",
    [RouteDecision, FoodLogDraft, ActivityLogDraft, ProfileDraft, CoachMessage, WeeklyAnalysis],
)
def test_llm_contracts_fit_the_structured_output_limits(contract: type[BaseModel]) -> None:
    optional, unions = _schema_counts(TypeAdapter(contract).json_schema())
    assert optional <= MAX_OPTIONAL_FIELDS
    assert unions <= MAX_UNION_FIELDS
