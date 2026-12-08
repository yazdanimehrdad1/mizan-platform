"""What the bot sends back, independent of Telegram's library.

`Conversation` and the scheduler return these; `bot.py` turns them into Telegram
messages. A reply is text (with optional buttons), optionally with a photo
(chart), a voice note, an animation (GIF) or a file attached.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Button:
    label: str
    data: str  # callback data, at most 64 bytes (Telegram's limit)


@dataclass(frozen=True)
class Attachment:
    kind: str  # "photo" | "voice" | "animation" | "document"
    data: bytes
    filename: str = "file"


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: list[list[Button]] = field(default_factory=list[list[Button]])
    attachment: Attachment | None = None
