"""The one place that talks to the Anthropic API (MASTER_PROMPT §4, §9).

`LlmClient` is a small interface of our own; `AnthropicLlm` implements it with the
official SDK, and tests use a fake. ("Don't mock what you don't own": we wrap the
SDK, then fake the wrapper.)

Each call returns the parsed contract plus `LlmUsage` (tokens and USD), which the
orchestrator writes to the `messages` table.

Prompt caching: the system prompt is sent as two blocks. Block 1 (master + module
prompt) is identical for every call of a module, so it is marked cacheable; later
calls read it at a fraction of the price. The volatile context goes in the user
message, after the cached prefix.
"""

import base64
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

import anthropic
from anthropic.types import Message
from pydantic import BaseModel, ValidationError

from app.errors import ContractValidationError, LlmError
from app.log import get_logger

log = get_logger(__name__)

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"
ModelName = Literal["claude-haiku-5-5", "claude-sonnet-5-5"]
Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class Price:
    """USD per million tokens. Check https://claude.com/pricing before changing."""

    input: float
    output: float
    cache_write: float  # 5-minute cache writes: 1.25 x input
    cache_read: float


# Haiku 5.5 rates are for prompts up to 100K tokens (we stay far below that).
# Cache-read rates: Sonnet 5.5 is published ($0.10); Haiku 5.5's is assumed at 0.1 x
# input (D-024) - re-check on the pricing page.
PRICES: dict[str, Price] = {
    HAIKU: Price(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01),
    SONNET: Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
}


@dataclass(frozen=True)
class LlmUsage:
    model: str
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int

    @property
    def cost_usd(self) -> float:
        price = PRICES[self.model]
        return (
            self.input_tokens * price.input
            + self.output_tokens * price.output
            + self.cache_write_tokens * price.cache_write
            + self.cache_read_tokens * price.cache_read
        ) / 1_000_000


@dataclass(frozen=True)
class TextPart:
    text: str


@dataclass(frozen=True)
class ImagePart:
    data: bytes
    media_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"] = "image/jpeg"


ContentPart = TextPart | ImagePart


@dataclass(frozen=True)
class LlmRequest:
    model: ModelName
    cached_system: str  # master.md + module prompt (cacheable prefix)
    task_system: str  # the task prompt
    content: Sequence[ContentPart]  # context + the user's message (+ photo)
    max_tokens: int = 2000
    effort: Effort = "low"
    thinking: bool = False  # small structured tasks don't need extended thinking


class RejectedOutput(ContractValidationError):
    """The model answered, but the answer is unusable. Carries the call's token usage,
    so the cost of a rejected attempt is still logged."""

    def __init__(self, problem: str, usage: LlmUsage) -> None:
        super().__init__(problem)
        self.usage = usage


class LlmClient(Protocol):
    async def structured[OutputT: BaseModel](
        self, request: LlmRequest, output_type: type[OutputT]
    ) -> tuple[OutputT, LlmUsage]:
        """Call the model; return its output parsed as `output_type`.

        Raises ContractValidationError if the output doesn't fit the contract
        (the caller retries once), LlmError if the API call itself failed.
        """
        ...


class AnthropicLlm:
    """`LlmClient` backed by the official Anthropic SDK (async)."""

    def __init__(self, api_key: str) -> None:
        # The SDK retries rate limits and 5xx errors itself (2 retries by default).
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=60.0)

    async def close(self) -> None:
        await self._client.close()

    async def structured[OutputT: BaseModel](
        self, request: LlmRequest, output_type: type[OutputT]
    ) -> tuple[OutputT, LlmUsage]:
        system: list[anthropic.types.TextBlockParam] = [
            {"type": "text", "text": request.cached_system, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": request.task_system},
        ]
        content: list[anthropic.types.TextBlockParam | anthropic.types.ImageBlockParam] = []
        for part in request.content:
            if isinstance(part, ImagePart):
                content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": part.media_type,
                            "data": base64.standard_b64encode(part.data).decode("ascii"),
                        },
                    }
                )
            else:
                content.append({"type": "text", "text": part.text})
        # Haiku 5.5 runs adaptive thinking by default; switching it off is allowed at
        # effort "high" or below. Sonnet 5.5 rejects "disabled", so it keeps adaptive.
        thinking: anthropic.types.ThinkingConfigParam = (
            {"type": "adaptive"}
            if request.thinking or request.model == SONNET
            else {"type": "disabled"}
        )
        try:
            response = await self._client.messages.parse(
                model=request.model,
                max_tokens=request.max_tokens,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_format=output_type,
                output_config={"effort": request.effort},
                thinking=thinking,
            )
        except ValidationError as error:
            raise ContractValidationError(_short_error(error)) from error
        except anthropic.APIStatusError as error:
            raise LlmError(f"anthropic status {error.status_code}") from error
        except anthropic.APIConnectionError as error:
            raise LlmError("anthropic connection failed") from error
        usage = _usage(response, request.model)
        log.info(
            "llm_call",
            model=request.model,
            tokens_in=usage.input_tokens,
            tokens_out=usage.output_tokens,
            cache_read=usage.cache_read_tokens,
            cost_usd=round(usage.cost_usd, 6),
        )
        if response.stop_reason == "refusal":
            raise RejectedOutput("the model declined this request", usage)
        if response.stop_reason == "max_tokens":
            raise RejectedOutput("the answer was cut off: keep it shorter", usage)
        parsed = response.parsed_output
        if parsed is None:
            raise RejectedOutput("no JSON answer was returned", usage)
        return parsed, usage


def _usage(response: Message, model: str) -> LlmUsage:
    usage = response.usage
    return LlmUsage(
        model=model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
    )


def _short_error(error: ValidationError) -> str:
    """A compact description of what was wrong, to send back on the retry."""
    problems = [
        f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
        for issue in error.errors()[:5]
    ]
    return "; ".join(problems)
