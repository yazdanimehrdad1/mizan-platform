"""`POST /telegram/webhook`: where Telegram delivers updates in webhook mode (D-016).

Telegram sends our secret in the `X-Telegram-Bot-Api-Secret-Token` header (we
give it the secret when registering the webhook). Anything without the right
secret gets 403, so nobody else can feed fake messages to the bot.
"""

import json
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, SecretStr
from telegram import Update

from app.telegram.types import BotApplication


class WebhookAck(BaseModel):
    ok: Literal[True]


def build_webhook_router(application: BotApplication, webhook_secret: SecretStr) -> APIRouter:
    """A router whose single route feeds verified updates into `application`."""
    router = APIRouter()

    @router.post("/telegram/webhook", response_model=WebhookAck, tags=["telegram"])
    async def telegram_webhook(  # pyright: ignore[reportUnusedFunction]  (registered by decorator)
        request: Request,
        secret_token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
    ) -> WebhookAck:
        # compare_digest takes the same time whether or not a guess is close. Compare
        # bytes: with str it raises on non-ASCII input instead of returning False.
        if secret_token is None or not secrets.compare_digest(
            secret_token.encode(), webhook_secret.get_secret_value().encode()
        ):
            raise HTTPException(status_code=403, detail="forbidden")
        try:
            payload: object = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="body is not JSON") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="expected a JSON object")
        update = Update.de_json(payload, application.bot)  # pyright: ignore[reportUnknownArgumentType]
        await application.process_update(update)
        return WebhookAck(ok=True)

    return router
