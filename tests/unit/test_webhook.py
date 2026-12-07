"""The Telegram webhook only accepts updates that carry our secret."""

import json
from collections.abc import AsyncGenerator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from telegram.ext import ApplicationBuilder, TypeHandler
from telegram.request import BaseRequest, RequestData

from app.telegram.types import BotApplication
from app.telegram.webhook import build_webhook_router

SECRET = "correct-secret"
HEADER = "X-Telegram-Bot-Api-Secret-Token"
# Minimal real-shaped Telegram update (a private "hi" message).
UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 1,
        "date": 1_765_000_000,
        "chat": {"id": 5, "type": "private"},
        "from": {"id": 5, "is_bot": False, "first_name": "Test"},
        "text": "hi",
    },
}


class OfflineTelegram(BaseRequest):
    """The bot library's network layer, answered locally (no real Telegram calls).

    `initialize()` asks Telegram "who am I?" (getMe); we answer with a fake bot.
    Any other call fails loudly, so a test can't silently depend on the network.
    """

    async def initialize(self) -> None:
        return None

    async def shutdown(self) -> None:
        return None

    @property
    def read_timeout(self) -> float | None:
        return None

    async def do_request(
        self,
        url: str,
        method: str,
        request_data: RequestData | None = None,
        read_timeout: object = None,
        write_timeout: object = None,
        connect_timeout: object = None,
        pool_timeout: object = None,
    ) -> tuple[int, bytes]:
        if url.endswith("/getMe"):
            bot = {"id": 123456, "is_bot": True, "first_name": "Test", "username": "test_bot"}
            return 200, json.dumps({"ok": True, "result": bot}).encode()
        raise AssertionError(f"unexpected Telegram call in a test: {url}")


@pytest.fixture
async def application() -> AsyncGenerator[BotApplication]:
    telegram_app = (
        ApplicationBuilder()
        .token("123456:TEST")
        .request(OfflineTelegram())
        .get_updates_request(OfflineTelegram())
        .updater(None)
        .build()
    )
    received: list[object] = []

    async def record(update: object, _context: object) -> None:
        received.append(update)

    telegram_app.add_handler(TypeHandler(object, record))
    telegram_app.bot_data["received"] = received
    await telegram_app.initialize()
    yield telegram_app
    await telegram_app.shutdown()


async def post(application: BotApplication, **kwargs: object) -> httpx.Response:
    web_app = FastAPI()
    web_app.include_router(build_webhook_router(application, SecretStr(SECRET)))
    transport = httpx.ASGITransport(app=web_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/telegram/webhook", **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("headers", [{}, {HEADER: "wrong"}, {HEADER: ""}])
async def test_missing_or_wrong_secret_is_rejected(
    application: BotApplication, headers: dict[str, str]
) -> None:
    response = await post(application, json=UPDATE, headers=headers)

    assert response.status_code == 403
    assert application.bot_data["received"] == []


async def test_non_object_body_is_rejected(application: BotApplication) -> None:
    response = await post(application, json=[1, 2], headers={HEADER: SECRET})

    assert response.status_code == 400


async def test_valid_update_is_processed(application: BotApplication) -> None:
    response = await post(application, json=UPDATE, headers={HEADER: SECRET})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert len(application.bot_data["received"]) == 1


async def test_non_ascii_secret_is_rejected_not_crashed(application: BotApplication) -> None:
    response = await post(application, json=UPDATE, headers={HEADER: "é".encode()})

    assert response.status_code == 403


async def test_body_that_is_not_json_is_rejected(application: BotApplication) -> None:
    response = await post(application, content=b"not json", headers={HEADER: SECRET})

    assert response.status_code == 400
