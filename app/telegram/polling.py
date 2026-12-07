"""Run the bot on your own computer by polling Telegram (`make bot`). Ctrl+C stops it.

Polling = the bot repeatedly asks Telegram "any new messages?". No public web
address needed, which is why it's used locally (D-016). Telegram allows only one
of polling or a webhook at a time, so this first removes any webhook.
"""

from app.config import get_settings
from app.log import configure_logging
from app.telegram.runtime import ALLOWED_UPDATES, build_application
from app.telegram.types import BotApplication


async def _remove_webhook(application: BotApplication) -> None:
    await application.bot.delete_webhook()


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    application = build_application(settings, use_updater=True)
    # post_init from build_application opens the DB; also drop any webhook first.
    original_post_init = application.post_init

    async def post_init(app: BotApplication) -> None:
        await _remove_webhook(app)
        if original_post_init is not None:
            await original_post_init(app)

    application.post_init = post_init
    application.run_polling(allowed_updates=ALLOWED_UPDATES)


if __name__ == "__main__":
    main()
