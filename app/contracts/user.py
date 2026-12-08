"""User and profile models: what the repository layer returns and accepts.

`*Update` models list the fields that may change; a field left as None is not
touched. Column names come only from these models (never from user input), so the
repository can build its UPDATE statement safely.
"""

from datetime import date, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["en", "fa", "mixed"]
DisplayUnits = Literal["us", "metric"]
Sex = Literal["male", "female"]
ActivityLevel = Literal["sedentary", "light", "moderate", "very_active"]
MessageMode = Literal["text", "voice"]
Slot = Literal["morning", "midday", "afternoon", "night"]


class User(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    telegram_id: int
    name: str | None
    timezone: str
    language: Language
    display_units: DisplayUnits
    status: Literal["active", "invited"]
    is_admin: bool
    pending_step: str | None


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    timezone: str | None = None
    language: Language | None = None
    display_units: DisplayUnits | None = None


class Profile(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    sex: Sex | None
    birth_date: date | None
    height_cm: float | None
    goal_weight_kg: float | None
    activity_level: ActivityLevel | None
    conditions: str | None
    medications: str | None
    food_dislikes: str | None
    dnd_start: time | None
    dnd_end: time | None
    slot_morning: time
    slot_midday: time
    slot_afternoon: time
    slot_night: time
    message_mode: MessageMode
    daily_reminders: int  # check-in messages per day, night wrap-up excluded (D-035)


class ProfileUpdate(BaseModel):
    sex: Sex | None = None
    birth_date: date | None = None
    height_cm: float | None = Field(default=None, ge=50, le=260)
    goal_weight_kg: float | None = Field(default=None, ge=25, le=400)
    activity_level: ActivityLevel | None = None
    conditions: str | None = Field(default=None, max_length=500)
    medications: str | None = Field(default=None, max_length=500)
    food_dislikes: str | None = Field(default=None, max_length=500)
    dnd_start: time | None = None
    dnd_end: time | None = None
    slot_morning: time | None = None
    slot_midday: time | None = None
    slot_afternoon: time | None = None
    slot_night: time | None = None
    message_mode: MessageMode | None = None
    daily_reminders: int | None = Field(default=None, ge=1, le=6)
