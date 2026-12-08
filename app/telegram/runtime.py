"""Build the Telegram `Application` with everything it needs.

Used by both the local polling runner (`make bot`) and the webhook in `app/main.py`.
At startup (`post_init`, once the event loop runs) this opens the database pool,
creates the API clients (Anthropic, OpenAI, USDA, Supabase Storage), the agent
runner, the commands and the minute scheduler. `post_shutdown` closes them all.

A missing optional key switches its feature off instead of crashing: no OpenAI key
means no voice notes, no USDA key means AI estimates only, no Supabase key means
photos aren't stored. The Anthropic key is required: nothing works without it.
"""

from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ApplicationBuilder

from app.agents.runner import AgentRunner
from app.config import Settings
from app.db.database import Database
from app.errors import ConfigError
from app.log import get_logger
from app.services.llm import AnthropicLlm
from app.services.prompts import PromptLibrary
from app.services.reports import Reports
from app.services.scheduler import Scheduler, start_scheduler
from app.services.speech import OpenAiSpeech
from app.services.storage import NoStorage, Storage, SupabaseStorage
from app.services.usda import UsdaClient
from app.telegram import steps
from app.telegram.bot import BotRuntime, register_handlers, send_reply
from app.telegram.commands import build_commands
from app.telegram.conversation import Conversation
from app.telegram.intake import Services
from app.telegram.replies import Reply
from app.telegram.strings import StringCatalog
from app.telegram.types import BotApplication

log = get_logger(__name__)

# Only the update types we handle; Telegram then doesn't send us anything else.
ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class TelegramSender:
    """The scheduler's way to message someone: a private chat's id is the user's id."""

    application: BotApplication

    async def send(self, telegram_id: int, replies: list[Reply]) -> None:
        for reply in replies:
            try:
                await send_reply(self.application.bot, telegram_id, reply)
            except TelegramError as error:  # e.g. the user blocked the bot
                log.warning("scheduled_send_failed", error_type=type(error).__name__)
                return


def build_application(settings: Settings, *, use_updater: bool) -> BotApplication:
    """Create the bot application. `use_updater=False` for webhook mode."""
    if settings.telegram_bot_token is None:
        raise ConfigError("TELEGRAM_BOT_TOKEN is not set")
    if settings.app_database_url is None:
        raise ConfigError("APP_DATABASE_URL is not set")
    if settings.anthropic_api_key is None:
        raise ConfigError("ANTHROPIC_API_KEY is not set")
    app_dsn = settings.app_database_url.get_secret_value()
    runtime = BotRuntime()
    # Everything opened at startup, closed in reverse order at shutdown.
    stack = AsyncExitStack()

    async def start(application: BotApplication) -> None:
        database = await Database.connect(app_dsn)
        stack.push_async_callback(database.close)
        http = httpx.AsyncClient(timeout=20)
        stack.push_async_callback(http.aclose)

        anthropic_key = settings.anthropic_api_key
        if anthropic_key is None:  # checked above; narrows the type for pyright
            raise ConfigError("ANTHROPIC_API_KEY is not set")
        prompts = PromptLibrary.load()
        llm = AnthropicLlm(anthropic_key.get_secret_value())
        stack.push_async_callback(llm.close)
        speech: OpenAiSpeech | None = None
        if settings.openai_api_key is not None:
            speech = OpenAiSpeech(settings.openai_api_key.get_secret_value(), prompts.voice_style)
            stack.push_async_callback(speech.close)
        usda = (
            UsdaClient(settings.usda_api_key.get_secret_value(), http)
            if settings.usda_api_key is not None
            else None
        )
        storage: Storage = NoStorage()
        if settings.supabase_url and settings.supabase_service_key is not None:
            storage = SupabaseStorage(
                settings.supabase_url, settings.supabase_service_key.get_secret_value(), http
            )

        catalog = StringCatalog.load()
        runner = AgentRunner(llm, prompts)
        services = Services(
            runner=runner, transcriber=speech, usda=usda, storage=storage, synthesizer=speech
        )
        reports = Reports(database, runner)
        commands = build_commands(
            db=database, settings=settings, catalog=catalog, clock=utc_now, reports=reports
        )
        runtime.conversation = Conversation(
            database, settings, catalog, utc_now, services=services, commands=commands
        )
        steps.warm_caches()
        scheduler = Scheduler(
            db=database,
            settings=settings,
            catalog=catalog,
            runner=runner,
            reports=reports,
            sender=TelegramSender(application),
            synthesizer=speech,
            user_lock=lambda telegram_id: runtime.user_locks[telegram_id],
        )
        timer = start_scheduler(scheduler, utc_now)

        async def stop_timer() -> None:
            timer.shutdown(wait=False)  # pyright: ignore[reportUnknownMemberType]

        stack.push_async_callback(stop_timer)
        log.info(
            "bot_started",
            mode=settings.telegram_mode,
            voice=speech is not None,
            usda=usda is not None,
            photo_storage=not isinstance(storage, NoStorage),
        )

    async def stop(_application: BotApplication) -> None:
        await stack.aclose()

    # The library types its hook setters with unsolved generics, hence the ignores.
    builder = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token.get_secret_value())
        .post_init(start)  # pyright: ignore[reportUnknownMemberType]
        .post_shutdown(stop)  # pyright: ignore[reportUnknownMemberType]
    )
    if not use_updater:
        builder = builder.updater(None)
    application = builder.build()
    register_handlers(application, runtime)
    return application
