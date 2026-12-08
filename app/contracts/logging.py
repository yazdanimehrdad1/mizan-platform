"""Contracts for the logging agents: Router, Food Logger, Activity Logger, Profile parser.

These are the exact JSON shapes the LLM must return (MASTER_PROMPT §4). The LLM
only identifies things and estimates amounts; it reports amounts *with the unit
the user used* (`Amount`), and our code converts to metric and does all the math.

Changing a field here means updating the prompt that asks for it
(prompts/tasks/*.md) and tests/contract/test_logging_contracts.py.
"""

from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.user import ActivityLevel, Sex


def _every_field_required(schema: dict[str, Any]) -> None:
    """In the schema sent to the model, list every field as required (D-038).

    Structured outputs allow at most 24 optional and 16 nullable fields per request
    (Anthropic docs, "Schema complexity limits"); over that the API answers 400
    "Schema is too complex". Fields that may be empty stay nullable or have an empty
    default, so the model just writes null / [] / "" for them. Python defaults are
    unchanged, so code and tests can still leave them out.
    """
    properties = schema.get("properties")
    if isinstance(properties, dict):
        schema["required"] = list(cast(dict[str, object], properties))


class Contract(BaseModel):
    """Base for LLM outputs: unknown keys are an error, so a typo can't slip through."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_every_field_required)


# --- Router ------------------------------------------------------------------------

Intent = Literal[
    "food",  # something eaten or drunk with calories
    "water",  # plain water
    "workout",  # strength or cardio, steps
    "weight",  # a weigh-in, waist, body fat
    "checkin",  # sleep, mood, stress, hunger, cravings, day tags (salt, alcohol, period...)
    "supplement",  # vitamins, supplements, medication taken
    "setting",  # wants to change a setting (language, times, units...)
    "question",  # asks the coach something
    "confirm",  # "yes", "correct", "ok" about the last log
    "correct",  # fixes the last log: "it was 2 eggs, not 3"
    "unclear",  # can't tell
]


class RouteDecision(Contract):
    intent: Intent
    confidence: float = Field(ge=0, le=1)
    needs_photo_analysis: bool
    # The same message ALSO logs non-food things (water, sleep, a workout...), so
    # the Activity Logger runs too. E.g. "oatmeal and 2 glasses of water".
    also_activity: bool = False


# --- Food Logger ---------------------------------------------------------------------

MealType = Literal["breakfast", "lunch", "dinner", "snack"]


class FoodItem(Contract):
    food_name: str = Field(min_length=1, max_length=120)
    raw_amount: str = Field(max_length=120)  # the user's words, e.g. "a palm-sized piece"
    grams: float = Field(gt=0, le=5000)  # the AI's estimate of the edible amount
    kcal_low: float = Field(ge=0)
    kcal_high: float = Field(ge=0)
    kcal_mid: float = Field(ge=0)
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    fiber_g: float = Field(ge=0)
    # A short generic English name to look up in USDA FoodData Central ("egg, whole,
    # scrambled"). None for mixed home dishes (kuku sabzi) where USDA has no match.
    usda_query: str | None = None


class FoodLogDraft(Contract):
    meal_type: MealType
    items: list[FoodItem] = Field(max_length=20)
    assumptions: list[str] = Field(default_factory=list[str], max_length=5)
    needs_confirmation: bool
    # Set (and items empty) only if nothing can be estimated. One short question.
    clarifying_question: str | None = Field(default=None, max_length=300)
    confidence: float = Field(default=0.7, ge=0, le=1)
    # The user referred to a saved meal ("usual breakfast"): its exact name from the
    # list we gave. The code then copies that meal's stored items instead.
    repeat_meal_name: str | None = None
    # A photo that isn't food (a scale, a menu, a selfie): say what it is instead.
    not_food: Literal["scale", "menu", "body", "other"] | None = None


# --- Activity Logger -------------------------------------------------------------------

VolumeUnit = Literal["ml", "l", "fl_oz", "cup", "glass", "bottle"]
MassUnit = Literal["kg", "g", "lb", "oz", "st"]
LengthUnit = Literal["cm", "in", "m"]


class Volume(Contract):
    value: float = Field(gt=0, le=10_000)  # even in ml, 10 l is the most in one message
    unit: VolumeUnit


class Mass(Contract):
    value: float = Field(gt=0)
    unit: MassUnit


class Length(Contract):
    value: float = Field(gt=0)
    unit: LengthUnit


class ExerciseEntry(Contract):
    """One line of a strength workout: "squats 3x10 at 135 lb" -> sets=3, reps=10."""

    exercise: str = Field(min_length=1, max_length=80)  # lower-case English, e.g. "squat"
    sets: int = Field(ge=1, le=20)
    reps: int | None = Field(default=None, ge=0, le=200)
    load: Mass | None = None  # None for body-weight exercises


class Workout(Contract):
    type: Literal["strength", "cardio"]
    exercises: list[ExerciseEntry] = Field(default_factory=list[ExerciseEntry], max_length=20)
    duration_min: float | None = Field(default=None, gt=0, le=600)
    intensity: Literal["light", "moderate", "vigorous"] | None = None
    # Plain strings ("" = none) instead of nullable: keeps the nullable count under
    # the structured-output limit (D-038).
    notes: str = Field(default="", max_length=200)


class Supplement(Contract):
    name: str = Field(min_length=1, max_length=80)
    dose: str = Field(default="", max_length=40)  # "" = not said


DayTag = Literal["high_salt", "alcohol", "period", "travel", "sick"]


class ActivityLogDraft(Contract):
    water: list[Volume] = Field(default_factory=list[Volume], max_length=10)
    weight: Mass | None = None
    waist: Length | None = None
    body_fat_pct: float | None = Field(default=None, gt=2, lt=70)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    sleep_quality_1_5: int | None = Field(default=None, ge=1, le=5)
    mood_1_5: int | None = Field(default=None, ge=1, le=5)
    stress_1_5: int | None = Field(default=None, ge=1, le=5)
    hunger_1_5: int | None = Field(default=None, ge=1, le=5)
    cravings: str = Field(default="", max_length=120)  # "" = none mentioned
    steps: int | None = Field(default=None, ge=0, le=150_000)
    workouts: list[Workout] = Field(default_factory=list[Workout], max_length=5)
    supplements: list[Supplement] = Field(default_factory=list[Supplement], max_length=10)
    # "my usual supplements": the code copies the user's last logged set.
    usual_supplements: bool = False
    day_tags: list[DayTag] = Field(default_factory=list[DayTag], max_length=5)
    clarifying_question: str | None = Field(default=None, max_length=300)


# --- Profile from one voice note (onboarding, D-017) -----------------------------------


class ProfileDraft(Contract):
    """What a "tell me about yourself" message said. Missing = None.

    Text values are written in a form our own parsers read (the onboarding
    question parsers check every value), e.g. height "5 ft 7 in" or "170 cm",
    birth "1991-02-03" or "age 35", clock times "23:30".
    """

    name: str | None = Field(default=None, max_length=80)
    sex: Sex | None = None
    birth_date_or_age: str | None = None
    height: str | None = None
    weight: str | None = None
    goal_weight: str | None = None
    activity_level: ActivityLevel | None = None
    conditions: str | None = None  # "none" if they said they have none
    medications: str | None = None
    foods_avoided: str | None = None
    wake_time: str | None = None
    sleep_time: str | None = None
    timezone: str | None = None  # an IANA name like "America/Los_Angeles", or a city
