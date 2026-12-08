"""Translate between Telegram and `Conversation` (D-016).

Telegram update -> `Incoming` -> `Conversation.handle` -> `Reply` list -> Telegram messages.
The same `Application` is used for polling (local) and the webhook (Railway).

Message text is never logged: it is health data. Logs carry ids and event names only.
"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Message, Update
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
from app.telegram.conversation import MAX_VOICE_SECONDS, Conversation, Incoming, Photo, Reply
from app.telegram.types import BotApplication

log = get_logger(__name__)

COMMANDS = (
    "start",
    "settings",
    "help",
    "today",
    "week",
    "charts",
    "export",
    "delete_my_data",
    "health",
)
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram bots can download at most 20 MB
CAPTION_LIMIT = 1024  # Telegram's limit for a photo caption


@dataclass
class BotRuntime:
    """Holds the `Conversation` once startup has created it (it needs the DB pool)."""

    conversation: Conversation | None = None
    # One lock per person: two quick messages are handled one after the other, so
    # they can't both read the same `pending_step` and race (webhook updates can
    # arrive concurrently).
    user_locks: defaultdict[int, asyncio.Lock] = field(
        default_factory=lambda: defaultdict(asyncio.Lock)
    )

    def require_conversation(self) -> Conversation:
        if self.conversation is None:
            raise ConfigError("bot used before startup finished")
        return self.conversation


def register_handlers(application: BotApplication, runtime: BotRuntime) -> None:
    """Attach the handlers for commands, text, photos, voice notes and button taps."""

    def command_handler(name: str) -> CommandHandler[ContextTypes.DEFAULT_TYPE, None]:
        async def on_command(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
            await _respond(update, runtime, Incoming(telegram_id=0, command=name))

        return CommandHandler(name, on_command, filters=new_messages)

    async def on_text(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        await _respond(
            update, runtime, Incoming(telegram_id=0, text=message.text if message else None)
        )

    async def on_photo(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message is None or not message.photo:
            return
        largest = message.photo[-1]  # Telegram lists sizes smallest first
        data = await _download(largest.file_id, message, largest.file_size)
        if data is None:
            await _respond(update, runtime, Incoming(telegram_id=0, unsupported_media=True))
            return
        incoming = Incoming(
            telegram_id=0,
            text=message.caption,
            photo=Photo(data=data, file_id=largest.file_unique_id),
        )
        await _respond(update, runtime, incoming)

    async def on_voice(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        audio = (message.voice or message.audio) if message else None
        if message is None or audio is None:
            return
        seconds = float(audio.duration or 0)
        if seconds > MAX_VOICE_SECONDS:  # don't even download it
            await _respond(
                update, runtime, Incoming(telegram_id=0, voice=b"", voice_seconds=seconds)
            )
            return
        data = await _download(audio.file_id, message, audio.file_size)
        if data is None:
            await _respond(update, runtime, Incoming(telegram_id=0, unsupported_media=True))
            return
        incoming = Incoming(telegram_id=0, voice=data, voice_seconds=float(audio.duration or 0))
        await _respond(update, runtime, incoming)

    async def on_other_media(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, runtime, Incoming(telegram_id=0, unsupported_media=True))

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
        await _respond(update, runtime, Incoming(telegram_id=0, button=query.data))

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _report_failure(update, context.error, runtime)

    # Only brand-new messages: an edited earlier answer must not count as the answer
    # to the current question.
    new_messages = filters.UpdateType.MESSAGE
    for name in COMMANDS:
        application.add_handler(command_handler(name))
    application.add_handler(MessageHandler(new_messages & filters.TEXT & ~filters.COMMAND, on_text))
    application.add_handler(MessageHandler(new_messages & filters.PHOTO, on_photo))
    application.add_handler(
        MessageHandler(new_messages & (filters.VOICE | filters.AUDIO), on_voice)
    )
    application.add_handler(MessageHandler(new_messages & filters.Document.ALL, on_other_media))
    application.add_handler(CallbackQueryHandler(on_button))
    application.add_error_handler(on_error)


async def _download(file_id: str, message: Message, size: int | None) -> bytes | None:
    if size is not None and size > MAX_DOWNLOAD_BYTES:
        return None
    telegram_file = await message.get_bot().get_file(file_id)
    return bytes(await telegram_file.download_as_bytearray())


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


async def _respond(update: Update, runtime: BotRuntime, incoming: Incoming) -> None:
    sender = update.effective_user
    chat = update.effective_chat
    if sender is None or chat is None or chat.type != "private":
        return  # only private chats with a person are supported
    incoming = Incoming(
        telegram_id=sender.id,
        text=incoming.text,
        button=incoming.button,
        command=incoming.command,
        unsupported_media=incoming.unsupported_media,
        photo=incoming.photo,
        voice=incoming.voice,
        voice_seconds=incoming.voice_seconds,
    )
    async with runtime.user_locks[sender.id]:
        if incoming.photo is not None or incoming.voice is not None:
            await chat.send_chat_action("typing")  # LLM calls take a few seconds
        replies = await runtime.require_conversation().handle(incoming)
        log.info(
            "update_handled",
            telegram_id=sender.id,
            command=incoming.command,
            replies=len(replies),
        )
        for reply in replies:
            await send_reply(chat.get_bot(), chat.id, reply)


async def send_reply(bot: Bot, chat_id: int, reply: Reply) -> None:
    """Send one `Reply`: text with buttons, or a photo / voice / GIF / file with it."""
    keyboard = _keyboard(reply)
    attachment = reply.attachment
    if attachment is None:
        await bot.send_message(chat_id, reply.text, reply_markup=keyboard)
        return
    caption = reply.text if reply.text and len(reply.text) <= CAPTION_LIMIT else None
    upload = InputFile(attachment.data, filename=attachment.filename)
    if attachment.kind == "photo":
        await bot.send_photo(chat_id, upload, caption=caption, reply_markup=keyboard)
    elif attachment.kind == "voice":
        await bot.send_voice(chat_id, upload, caption=caption, reply_markup=keyboard)
    elif attachment.kind == "animation":
        await bot.send_animation(chat_id, upload, caption=caption, reply_markup=keyboard)
    else:
        await bot.send_document(chat_id, upload, caption=caption, reply_markup=keyboard)
    if caption is None and reply.text:
        await bot.send_message(chat_id, reply.text)


def _keyboard(reply: Reply) -> InlineKeyboardMarkup | None:
    if not reply.buttons:
        return None
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(button.label, callback_data=button.data) for button in row]
            for row in reply.buttons
        ]
    )
