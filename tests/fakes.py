"""Fakes of OUR small interfaces (LlmClient, Transcriber, NutritionLookup, Sender...).

We never fake the Anthropic/OpenAI SDKs themselves; we fake the wrappers around
them, so tests run free and offline while the real wrappers stay thin.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.errors import ContractValidationError, ExternalServiceError
from app.services.llm import HAIKU, LlmRequest, LlmUsage, TextPart
from app.services.prompts import TASK_MODULES, PromptLibrary
from app.services.speech import Transcript
from app.services.usda import UsdaFood
from app.telegram.replies import Reply

FAKE_USAGE = LlmUsage(
    model=HAIKU, input_tokens=1000, output_tokens=100, cache_write_tokens=0, cache_read_tokens=0
)

# A scripted answer: a model output, an exception to raise, or a function of the request.
Answer = BaseModel | Exception | Callable[[LlmRequest], BaseModel]


@dataclass
class LlmCall:
    task: str
    text: str  # the context + message the agent sent
    has_image: bool


class FakeLlm:
    """Answers each task from a script. `script[task]` is a list used in order;
    its last answer repeats. A task with no script raises (the test forgot one)."""

    def __init__(self, script: dict[str, list[Answer]] | None = None) -> None:
        self.script: dict[str, list[Answer]] = script or {}
        self.calls: list[LlmCall] = []
        library = PromptLibrary.load()
        self._task_by_prompt = {library.for_task(task).task_system: task for task in TASK_MODULES}

    def answer(self, task: str, *answers: Answer) -> None:
        self.script[task] = list(answers)

    def tasks(self) -> list[str]:
        return [call.task for call in self.calls]

    async def structured[OutputT: BaseModel](
        self, request: LlmRequest, output_type: type[OutputT]
    ) -> tuple[OutputT, LlmUsage]:
        task = self._task_by_prompt[request.task_system]
        text = "\n".join(part.text for part in request.content if isinstance(part, TextPart))
        has_image = any(not isinstance(part, TextPart) for part in request.content)
        self.calls.append(LlmCall(task, text, has_image))
        answers = self.script.get(task)
        if not answers:
            raise AssertionError(f"FakeLlm has no answer for task {task!r}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        output = answer(request) if callable(answer) else answer
        if not isinstance(output, output_type):
            raise ContractValidationError(f"expected {output_type.__name__}")
        return output, FAKE_USAGE


@dataclass
class FakeTranscriber:
    text: str | None = "two eggs and toast"
    calls: int = 0

    async def transcribe(self, audio: bytes, *, seconds: float, language: str | None) -> Transcript:
        self.calls += 1
        if self.text is None:
            raise ExternalServiceError("transcription failed")
        return Transcript(text=self.text, seconds=seconds, cost_usd=0.001)


@dataclass
class FakeSynthesizer:
    async def synthesize(self, text: str) -> tuple[bytes, float]:
        return b"OggS-fake", 0.002


@dataclass
class FakeUsda:
    foods: dict[str, UsdaFood] = field(default_factory=dict[str, UsdaFood])
    queries: list[str] = field(default_factory=list[str])

    async def search(self, query: str) -> UsdaFood | None:
        self.queries.append(query)
        return self.foods.get(query.lower())


@dataclass
class FakeSender:
    sent: list[tuple[int, list[Reply]]] = field(default_factory=list[tuple[int, list[Reply]]])

    async def send(self, telegram_id: int, replies: list[Reply]) -> None:
        self.sent.append((telegram_id, replies))

    def texts(self) -> list[str]:
        return [reply.text for _, replies in self.sent for reply in replies]
