"""`POST /health/ingest`: daily numbers from Apple Health via a free iOS Shortcut.

The Shortcut (docs/APPLE_HEALTH_SETUP.md) sends JSON with the user's personal token
in the `Authorization: Bearer <token>` header. We store only a sha256 hash of each
token, so the database alone can't be used to send data as someone else.

Phone/watch totals replace what was typed for that day (the device is more exact);
weight goes through the normal weigh-in path so the trend weight updates.
"""

from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.links import hash_token
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.log import get_logger
from app.web.deps import database_dependency

log = get_logger(__name__)

MAX_AGE = timedelta(days=7)  # a week of catch-up if the Shortcut didn't run


class HealthPayload(BaseModel):
    """What the Shortcut sends. Every measure is optional; units are fixed (metric)."""

    model_config = ConfigDict(extra="ignore")

    date: date
    steps: int | None = Field(default=None, ge=0, le=200_000)
    active_minutes: int | None = Field(default=None, ge=0, le=1440)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    weight_kg: float | None = Field(default=None, ge=25, le=400)


class HealthAck(BaseModel):
    ok: Literal[True]
    stored: list[str]


router = APIRouter()


@router.post("/health/ingest", response_model=HealthAck, tags=["health"])
async def ingest(
    payload: HealthPayload,
    db: Annotated[Database, Depends(database_dependency)],
    authorization: Annotated[str | None, Header()] = None,
) -> HealthAck:
    token = (authorization or "").removeprefix("Bearer ").strip()
    user_id = await db.find_user_by_health_token(hash_token(token)) if token else None
    if user_id is None:
        raise HTTPException(status_code=401, detail="unknown token")
    user = await users_repo.get_user(db, user_id)
    today = datetime.now(ZoneInfo(user.timezone)).date()
    if not today - MAX_AGE <= payload.date <= today + timedelta(days=1):
        # A future date would become the "latest" weigh-in and drive the targets.
        raise HTTPException(status_code=422, detail="date must be within the last 7 days")
    raw = payload.model_dump_json(exclude_none=True)
    stored: list[str] = []
    if payload.steps is not None or payload.active_minutes is not None:
        await logs_repo.upsert_activity(
            db,
            user_id,
            day=payload.date,
            steps=payload.steps,
            active_minutes=payload.active_minutes,
            raw_input=raw,
            source="apple_health",
        )
        stored.append("activity")
    if payload.sleep_hours is not None:
        await logs_repo.upsert_sleep(
            db,
            user_id,
            day=payload.date,
            hours=round(payload.sleep_hours, 2),
            quality=None,
            raw_input=raw,
            source="apple_health",
        )
        stored.append("sleep")
    if payload.weight_kg is not None:
        # Apple Health gives a day, not a time: count it as that morning (07:00 local).
        measured_at = datetime.combine(payload.date, time(7), tzinfo=ZoneInfo(user.timezone))
        await logs_repo.add_weight(
            db,
            user_id,
            weight_kg=payload.weight_kg,
            measured_at=measured_at,
            raw_input=raw,
            timezone=user.timezone,
            source="apple_health",
            replace_same_day=True,
        )
        stored.append("weight")
    log.info("health_ingested", user_id=str(user_id), stored=stored)
    return HealthAck(ok=True, stored=stored)
