"""Build the Telegram `Application` with everything it needs (DB pool, texts, clock).

Used by both the local polling runner (`make bot`) and the webhook in `app/main.py`.
"""

from datetime import UTC, datetime

from telegram import Update
from telegram.ext import ApplicationBuilder

from app.config import Settings
from app.db.database import Database
from app.errors import ConfigError
from app.log import get_logger
from app.telegram import steps
from app.telegram.bot import BotRuntime, register_handlers
from app.telegram.conversation import Conversation
from app.telegram.strings import StringCatalog
from app.telegram.types import BotApplication

log = get_logger(__name__)

# Only the update types we handle; Telegram then doesn't send us anything else.
ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]


def utc_now() -> datetime:
    return datetime.now(UTC)


def build_application(settings: Settings, *, use_updater: bool) -> BotApplication:
    """Create the bot application. `use_updater=False` for webhook mode.

    The database pool is opened in `post_init` (once the bot's event loop is
    running) and closed in `post_shutdown`.
    """
    if settings.telegram_bot_token is None:
        raise ConfigError("TELEGRAM_BOT_TOKEN is not set")
    if settings.app_database_url is None:
        raise ConfigError("APP_DATABASE_URL is not set")
    app_dsn = settings.app_database_url.get_secret_value()
    runtime = BotRuntime()
    database_holder: list[Database] = []

    async def open_database(_application: BotApplication) -> None:
        database = await Database.connect(app_dsn)
        database_holder.append(database)
        runtime.conversation = Conversation(database, settings, StringCatalog.load(), utc_now)
        steps.warm_caches()
        log.info("bot_started", mode=settings.telegram_mode)

    async def close_database(_application: BotApplication) -> None:
        for database in database_holder:
            await database.close()

    # The library types its hook setters with unsolved generics, hence the ignores.
    builder = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token.get_secret_value())
        .post_init(open_database)  # pyright: ignore[reportUnknownMemberType]
        .post_shutdown(close_database)  # pyright: ignore[reportUnknownMemberType]
    )
    if not use_updater:
        builder = builder.updater(None)
    application = builder.build()
    register_handlers(application, runtime)
    return application
