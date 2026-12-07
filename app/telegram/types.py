"""The Telegram application type, spelled out once.

`python-telegram-bot` is generic over six types. We use its defaults; the
`dict[Any, Any]` parts are the library's own per-user/chat/bot storage, which this
app never uses (all state lives in the database).
"""

from typing import Any

from telegram.ext import Application, CallbackContext, ExtBot, JobQueue

_LibraryStorage = dict[Any, Any]
_Context = CallbackContext[ExtBot[None], _LibraryStorage, _LibraryStorage, _LibraryStorage]

BotApplication = Application[
    ExtBot[None], _Context, _LibraryStorage, _LibraryStorage, _LibraryStorage, JobQueue[_Context]
]
