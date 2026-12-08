"""`POST /telegram/webhook`: where Telegram delivers updates in webhook mode (D-016).

Telegram sends our secret in the `X-Telegram-Bot-Api-Secret-Token` header (we
give it the secret when registering the webhook). Anything without the right
secret gets 403, so nobody else can feed fake messages to the bot.
"""

import json
import secrets
from collections import deque
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, SecretStr
from telegram import Update

from app.telegram.types import BotApplication

RECENT_UPDATES = 1000


class WebhookAck(BaseModel):
    ok: Literal[True]


def build_webhook_router(application: BotApplication, webhook_secret: SecretStr) -> APIRouter:
    """A router whose single route feeds verified updates into `application`."""
    router = APIRouter()
    # Telegram re-sends an update if our answer is slow (LLM calls can take a while).
    # Remember recent update ids so a re-sent meal photo isn't logged twice.
    recent_ids: deque[int] = deque(maxlen=RECENT_UPDATES)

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
        if update.update_id in recent_ids:
            return WebhookAck(ok=True)
        recent_ids.append(update.update_id)
        await application.process_update(update)
        return WebhookAck(ok=True)

    return router
