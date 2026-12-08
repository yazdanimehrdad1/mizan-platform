"""Run one agent call with the contract rules from MASTER_PROMPT §4:

1. call the model; the answer must parse into the pydantic contract AND pass the
   agent's own checks (e.g. "low <= mid <= high");
2. if not, retry once with the problem appended ("Your previous answer was rejected: ...");
3. if it still fails, return no output: the caller falls back to a short clarifying question.

Every attempt's token usage is returned, so the cost of retries is logged too.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.errors import ContractValidationError, ExternalServiceError
from app.log import get_logger
from app.services.llm import (
    HAIKU,
    ContentPart,
    Effort,
    ImagePart,
    LlmClient,
    LlmRequest,
    LlmUsage,
    ModelName,
    RejectedOutput,
    TextPart,
)
from app.services.prompts import PromptLibrary

log = get_logger(__name__)

# A check returns None when the output is fine, or a short description of the problem.
Check = Callable[[BaseModel], str | None]


@dataclass(frozen=True)
class AgentResult[OutputT: BaseModel]:
    output: OutputT | None
    usages: list[LlmUsage] = field(default_factory=list[LlmUsage])


@dataclass(frozen=True)
class AgentCall:
    task: str  # prompt file name in prompts/tasks/
    context: dict[str, object] | BaseModel
    message: str | None = None
    image: ImagePart | None = None
    model: ModelName = HAIKU
    effort: Effort = "low"
    thinking: bool = False
    max_tokens: int = 2000


class AgentRunner:
    def __init__(self, llm: LlmClient, prompts: PromptLibrary) -> None:
        self._llm = llm
        self._prompts = prompts

    async def run[OutputT: BaseModel](
        self,
        call: AgentCall,
        output_type: type[OutputT],
        check: Callable[[OutputT], str | None] | None = None,
    ) -> AgentResult[OutputT]:
        prompt = self._prompts.for_task(call.task)
        base_content = _content(call)
        usages: list[LlmUsage] = []
        problem: str | None = None
        for attempt in (1, 2):
            content = list(base_content)
            if problem is not None:
                content.append(TextPart(self._prompts.retry_note(problem)))
            request = LlmRequest(
                model=call.model,
                cached_system=prompt.cached_system,
                task_system=prompt.task_system,
                content=content,
                max_tokens=call.max_tokens,
                effort=call.effort,
                thinking=call.thinking,
            )
            try:
                output, usage = await self._llm.structured(request, output_type)
            except ContractValidationError as error:
                if isinstance(error, RejectedOutput):
                    usages.append(error.usage)
                problem = str(error)
                log.warning("agent_output_rejected", task=call.task, attempt=attempt)
                continue
            except ExternalServiceError as error:
                log.error("agent_call_failed", task=call.task, error_type=type(error).__name__)
                return AgentResult(None, usages)
            usages.append(usage)
            problem = check(output) if check is not None else None
            if problem is None:
                return AgentResult(output, usages)
            log.warning("agent_output_failed_check", task=call.task, attempt=attempt)
        return AgentResult(None, usages)


def _content(call: AgentCall) -> Sequence[ContentPart]:
    context = (
        call.context.model_dump_json(indent=None)
        if isinstance(call.context, BaseModel)
        else json.dumps(call.context, ensure_ascii=False, default=str)
    )
    parts: list[ContentPart] = []
    if call.image is not None:
        parts.append(call.image)
    text = f"## Context\n{context}"
    if call.message is not None:
        text += f"\n\n## Message\n{call.message}"
    parts.append(TextPart(text))
    return parts
