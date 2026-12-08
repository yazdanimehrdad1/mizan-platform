"""Web routes and the commands that hand out their credentials (real database).

Apple Health: POST /health/ingest with a per-user token from /health.
Charts: GET /charts/<signed token> from /charts; links expire and can't be forged.
"""

import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from app.agents.runner import AgentRunner
from app.config import Settings
from app.core.links import sign_link, verify_link
from app.db import logs as logs_repo
from app.db import users as users_repo
from app.db.database import Database
from app.services.prompts import PromptLibrary
from app.services.reports import Reports
from app.telegram.commands import build_commands
from app.telegram.conversation import Conversation
from app.telegram.strings import StringCatalog
from app.web import charts_page, health
from tests.conftest import make_test_settings
from tests.db.test_conversation import NOW, OWNER_ID, command, complete_onboarding
from tests.fakes import FakeLlm

BASE = "https://mizan.example"
LINK_SECRET = "test-link-secret-0123456789-abcdefgh"


@pytest.fixture
def settings() -> Settings:
    return make_test_settings(
        owner_telegram_id=OWNER_ID,
        public_base_url=BASE,
        chart_link_secret=SecretStr(LINK_SECRET),
    )


@pytest.fixture
def conversation(database: Database, settings: Settings) -> Conversation:
    catalog = StringCatalog.load()
    reports = Reports(database, AgentRunner(FakeLlm(), PromptLibrary.load()))
    commands = build_commands(
        db=database, settings=settings, catalog=catalog, clock=lambda: NOW, reports=reports
    )
    return Conversation(database, settings, catalog, clock=lambda: NOW, commands=commands)


@pytest.fixture
async def client(database: Database, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.state.settings = settings
    app.state.database = database
    app.include_router(health.router)
    app.include_router(charts_page.router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


def yesterday() -> date:
    """In the owner's timezone: the endpoint accepts only the last 7 days."""
    return datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=1)


async def health_token(conversation: Conversation) -> str:
    replies = await command(conversation, "health")
    text = replies[0].text
    assert f"{BASE}/health/ingest" in text
    match = re.search(r"\n\n(\S{40,})\n\n", text)
    assert match is not None, text
    return match.group(1)


async def test_apple_health_data_is_stored_for_the_tokens_owner(
    conversation: Conversation, client: httpx.AsyncClient, database: Database
) -> None:
    await complete_onboarding(conversation)
    token = await health_token(conversation)

    response = await client.post(
        "/health/ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "date": yesterday().isoformat(),
            "steps": 8400,
            "sleep_hours": 6.5,
            "weight_kg": 74.2,
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "stored": ["activity", "sleep", "weight"]}
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    day = yesterday()
    summary = (await logs_repo.day_summaries(database, user.id, day, day, user.timezone))[0]
    assert (summary.steps, summary.sleep_hours, summary.weight_kg) == (8400, 6.5, 74.2)


async def test_a_wrong_or_replaced_token_is_refused(
    conversation: Conversation, client: httpx.AsyncClient
) -> None:
    await complete_onboarding(conversation)
    old_token = await health_token(conversation)
    await health_token(conversation)  # /health again replaces the token

    for headers in ({"Authorization": f"Bearer {old_token}"}, {"Authorization": "Bearer x"}, {}):
        response = await client.post(
            "/health/ingest", headers=headers, json={"date": yesterday().isoformat()}
        )
        assert response.status_code == 401


async def test_out_of_range_numbers_are_rejected(
    conversation: Conversation, client: httpx.AsyncClient
) -> None:
    await complete_onboarding(conversation)
    token = await health_token(conversation)

    response = await client.post(
        "/health/ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"date": yesterday().isoformat(), "steps": 10_000_000},
    )

    assert response.status_code == 422


async def test_the_charts_link_opens_a_page_with_the_users_data(
    conversation: Conversation, client: httpx.AsyncClient
) -> None:
    await complete_onboarding(conversation)
    replies = await command(conversation, "charts")
    match = re.search(r"/charts/(\S+)", replies[0].text)
    assert match is not None
    token = match.group(1)

    response = await client.get(f"/charts/{token}")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    page = response.text
    assert 'integrity="sha384-' in page  # Chart.js pinned with SRI
    data = page_data(page)
    assert data["weight_unit"] == "lb"
    assert 165 in data["weight"]  # the onboarding weigh-in, in pounds


async def test_tampered_or_expired_chart_links_are_refused(client: httpx.AsyncClient) -> None:
    user_id = UUID(int=7)
    expired = sign_link(user_id, LINK_SECRET, datetime.now(UTC) - timedelta(days=2))
    forged = sign_link(user_id, "someone-elses-secret", datetime.now(UTC))

    valid = sign_link(user_id, LINK_SECRET, datetime.now(UTC))
    other_user = valid.replace(user_id.hex, UUID(int=8).hex)  # tampered: someone else's id
    for token in (expired, forged, "not-a-token", other_user):
        response = await client.get(f"/charts/{token}")
        assert response.status_code == 404


def test_links_verify_only_before_expiry() -> None:
    user_id = UUID(int=42)
    token = sign_link(user_id, LINK_SECRET, NOW)

    assert verify_link(token, LINK_SECRET, NOW + timedelta(hours=23)) == user_id
    assert verify_link(token, LINK_SECRET, NOW + timedelta(hours=25)) is None
    assert verify_link(token, "other", NOW) is None


async def test_export_contains_the_users_rows_but_no_secrets(
    conversation: Conversation,
) -> None:
    await complete_onboarding(conversation)
    await health_token(conversation)

    replies = await command(conversation, "export")

    attachment = replies[0].attachment
    assert attachment is not None and attachment.kind == "document"
    exported = json.loads(attachment.data)
    assert exported["users"][0]["name"] == "Sam"
    assert len(exported["weights"]) == 1
    assert "token_hash" not in attachment.data.decode()


async def test_today_and_week_commands(conversation: Conversation) -> None:
    await complete_onboarding(conversation)

    today = await command(conversation, "today")
    week = await command(conversation, "week")

    assert today[0].text.startswith("Today\nCalories: 0 / ")
    # /week covers the 7 full days before today; on day one there's nothing yet.
    assert week[0].text.startswith("Not enough logs yet")


async def test_future_dates_are_refused_and_a_resent_weight_replaces_itself(
    conversation: Conversation, client: httpx.AsyncClient, database: Database
) -> None:
    await complete_onboarding(conversation)
    token = await health_token(conversation)
    headers = {"Authorization": f"Bearer {token}"}
    future = (yesterday() + timedelta(days=5)).isoformat()

    refused = await client.post("/health/ingest", headers=headers, json={"date": future})
    for weight in (74.0, 73.9):  # the Shortcut runs twice for the same day
        await client.post(
            "/health/ingest",
            headers=headers,
            json={"date": yesterday().isoformat(), "weight_kg": weight},
        )

    assert refused.status_code == 422
    user = await users_repo.find_user(database, OWNER_ID)
    assert user is not None
    day = yesterday()
    summary = (await logs_repo.day_summaries(database, user.id, day, day, user.timezone))[0]
    assert summary.weight_kg == 73.9  # one Apple Health weigh-in for that day, the latest


async def test_one_users_token_and_link_never_reach_another_user(
    conversation: Conversation, client: httpx.AsyncClient, database: Database
) -> None:
    await complete_onboarding(conversation)
    owner = await users_repo.find_user(database, OWNER_ID)
    assert owner is not None
    friend_id = await database.register_user(5555, is_admin=False)
    token = await health_token(conversation)

    await client.post(
        "/health/ingest",
        headers={"Authorization": f"Bearer {token}"},
        json={"date": yesterday().isoformat(), "steps": 1234},
    )

    day = yesterday()
    friend = await logs_repo.day_summaries(database, friend_id, day, day, owner.timezone)
    mine = await logs_repo.day_summaries(database, owner.id, day, day, owner.timezone)
    assert (friend[0].steps, mine[0].steps) == (None, 1234)
    friend_link = sign_link(friend_id, LINK_SECRET, datetime.now(UTC))
    friend_page = await client.get(f"/charts/{friend_link}")
    assert friend_page.status_code == 200
    assert 1234 not in page_data(friend_page.text)["steps"]


def page_data(page: str) -> dict[str, list[object]]:
    """The JSON the charts page draws from."""
    match = re.search(r"const data = (.*);\n", page)
    assert match is not None
    data: dict[str, list[object]] = json.loads(match.group(1))
    return data
