"""Voice notes -> text (speech-to-text) and short replies -> voice (text-to-speech), via OpenAI.

Wrapped behind small interfaces (`Transcriber`, `Synthesizer`) so tests use fakes.

Models (verified against OpenAI's docs, Dec 2026; D-025):
* Transcription: `gpt-transcribe` ($0.0045/min). whisper-1 and the gpt-4o
  transcribe models shut down on 2027-02-26.
* Speech: `gpt-4o-mini-tts`. OpenAI shuts down /audio/speech on 2027-01-06;
  voice replies are off by default and must move to another provider by then.
"""

from dataclasses import dataclass
from typing import Protocol

import openai

from app.errors import ExternalServiceError

TRANSCRIBE_MODEL = "gpt-transcribe"
TRANSCRIBE_USD_PER_MINUTE = 0.0045
TTS_MODEL = "gpt-4o-mini-tts"
TTS_VOICE = "marin"
# gpt-4o-mini-tts bills ~$0.60/M text tokens + $12/M audio tokens; a 30-second reply
# is roughly 1,000 audio tokens, so about $0.012 (an estimate, D-025).
TTS_USD_PER_REPLY_ESTIMATE = 0.012
MAX_VOICE_BYTES = 20 * 1024 * 1024  # Telegram bots can download at most 20 MB


@dataclass(frozen=True)
class Transcript:
    text: str
    seconds: float
    cost_usd: float


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, *, seconds: float, language: str | None) -> Transcript:
        """Turn an OGG/Opus voice note into text. `language` is "en", "fa" or None."""
        ...


class Synthesizer(Protocol):
    async def synthesize(self, text: str) -> tuple[bytes, float]:
        """Speak `text`; return (OGG/Opus bytes, cost in USD)."""
        ...


class OpenAiSpeech:
    """Both interfaces, backed by the official `openai` SDK."""

    def __init__(self, api_key: str, voice_style: str = "") -> None:
        self._voice_style = voice_style  # prompts/voice.md
        self._client = openai.AsyncOpenAI(api_key=api_key, timeout=60.0)

    async def close(self) -> None:
        await self._client.close()

    async def transcribe(self, audio: bytes, *, seconds: float, language: str | None) -> Transcript:
        if len(audio) > MAX_VOICE_BYTES:
            raise ExternalServiceError("voice note too large")
        try:
            # Telegram's ".oga" isn't on OpenAI's extension list; ".ogg" is the same format.
            if language is None:
                result = await self._client.audio.transcriptions.create(
                    model=TRANSCRIBE_MODEL, file=("voice.ogg", audio, "audio/ogg")
                )
            else:
                result = await self._client.audio.transcriptions.create(
                    model=TRANSCRIBE_MODEL,
                    file=("voice.ogg", audio, "audio/ogg"),
                    extra_body={"languages": [language]},
                )
        except openai.APIStatusError as error:
            raise ExternalServiceError(
                f"openai transcription status {error.status_code}"
            ) from error
        except openai.APIConnectionError as error:
            raise ExternalServiceError("openai connection failed") from error
        return Transcript(
            text=result.text.strip(),
            seconds=seconds,
            cost_usd=seconds / 60 * TRANSCRIBE_USD_PER_MINUTE,
        )

    async def synthesize(self, text: str) -> tuple[bytes, float]:
        try:
            response = await self._client.audio.speech.create(
                model=TTS_MODEL,
                voice=TTS_VOICE,
                input=text[:4000],
                response_format="opus",
                instructions=self._voice_style,
            )
        except openai.APIStatusError as error:
            raise ExternalServiceError(f"openai speech status {error.status_code}") from error
        except openai.APIConnectionError as error:
            raise ExternalServiceError("openai connection failed") from error
        return response.content, TTS_USD_PER_REPLY_ESTIMATE
