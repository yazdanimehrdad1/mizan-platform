"""Translate between Telegram and `Conversation` (D-016).

Telegram update -> `Incoming` -> `Conversation.handle` -> `Reply` list -> Telegram messages.
The same `Application` is used for polling (local) and the webhook (Railway).

Message text is never logged: it is health data. Logs carry ids and event names only.
"""

from dataclasses import dataclass

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.errors import ConfigError
from app.log import get_logger
from app.telegram.conversation import Conversation, Incoming, Reply
from app.telegram.types import BotApplication

log = get_logger(__name__)


@dataclass
class BotRuntime:
    """Holds the `Conversation` once startup has created it (it needs the DB pool)."""

    conversation: Conversation | None = None

    def require_conversation(self) -> Conversation:
        if self.conversation is None:
            raise ConfigError("bot used before startup finished")
        return self.conversation


def register_handlers(application: BotApplication, runtime: BotRuntime) -> None:
    """Attach the handlers for /start, /settings, typed text and button taps."""

    async def on_start(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, runtime, command="start")

    async def on_settings(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, runtime, command="settings")

    async def on_text(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        await _respond(update, runtime, text=message.text if message else None)

    async def on_media(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, runtime, unsupported_media=True)

    async def on_button(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()  # stops the button's loading spinner
        # Remove the buttons from the answered question so they can't be tapped twice.
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except BadRequest:
            # A fast double tap: the buttons are already gone. The conversation
            # ignores the stale second tap, so there is nothing else to do.
            log.info("buttons_already_removed")
        await _respond(update, runtime, button=query.data)

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _report_failure(update, context.error, runtime)

    # Only brand-new messages: an edited earlier answer must not count as the answer
    # to the current question.
    new_messages = filters.UpdateType.MESSAGE
    application.add_handler(CommandHandler("start", on_start, filters=new_messages))
    application.add_handler(CommandHandler("settings", on_settings, filters=new_messages))
    application.add_handler(MessageHandler(new_messages & filters.TEXT & ~filters.COMMAND, on_text))
    application.add_handler(
        MessageHandler(
            new_messages & (filters.PHOTO | filters.VOICE | filters.AUDIO | filters.Document.ALL),
            on_media,
        )
    )
    application.add_handler(CallbackQueryHandler(on_button))
    application.add_error_handler(on_error)


async def _report_failure(update: object, error: BaseException | None, runtime: BotRuntime) -> None:
    """Log a failed update without its contents, and tell the person something broke.

    Only the error's type and code location are logged: database errors can quote
    the failing row (health data) in their message, so the message is left out.
    """
    location = ""
    if error is not None and error.__traceback__ is not None:
        frame = error.__traceback__
        while frame.tb_next is not None:
            frame = frame.tb_next
        location = f"{frame.tb_frame.f_code.co_filename}:{frame.tb_lineno}"
    log.error("update_failed", error_type=type(error).__name__, location=location)
    chat = update.effective_chat if isinstance(update, Update) else None
    if chat is None or runtime.conversation is None:
        return
    try:
        await chat.send_message(runtime.conversation.error_reply().text)
    except TelegramError as send_error:
        log.error("error_reply_failed", error_type=type(send_error).__name__)


async def _respond(
    update: Update,
    runtime: BotRuntime,
    *,
    text: str | None = None,
    button: str | None = None,
    command: str | None = None,
    unsupported_media: bool = False,
) -> None:
    sender = update.effective_user
    chat = update.effective_chat
    if sender is None or chat is None or chat.type != "private":
        return  # only private chats with a person are supported
    incoming = Incoming(
        telegram_id=sender.id,
        text=text,
        button=button,
        command=command,
        unsupported_media=unsupported_media,
    )
    replies = await runtime.require_conversation().handle(incoming)
    log.info("update_handled", telegram_id=sender.id, command=command, replies=len(replies))
    for reply in replies:
        await chat.send_message(reply.text, reply_markup=_keyboard(reply))


def _keyboard(reply: Reply) -> InlineKeyboardMarkup | None:
    if not reply.buttons:
        return None
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(button.label, callback_data=button.data) for button in row]
            for row in reply.buttons
        ]
    )
