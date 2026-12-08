"""Load the prompt files from /prompts (the only place prompt text lives).

A call's system prompt = master.md + modules/<module>.md (cached prefix) and
tasks/<task>.md. Files are read once at startup; a missing file stops startup.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.config import PROJECT_ROOT
from app.errors import ConfigError

PROMPTS_DIR = PROJECT_ROOT / "prompts"

Module = Literal["profile", "intake", "scheduler", "analysis", "reports"]

# task -> the module whose rules it inherits (FEATURE_SPEC Module 7).
TASK_MODULES: dict[str, Module] = {
    "profile_from_voice": "profile",
    "settings_help": "profile",
    "route": "intake",
    "food_from_text": "intake",
    "food_from_photo": "intake",
    "food_correction": "intake",
    "activity_parse": "intake",
    "morning": "scheduler",
    "midday_nudge": "scheduler",
    "afternoon": "scheduler",
    "night_wrapup": "scheduler",
    "question": "scheduler",
    "menu_pick": "scheduler",
    "weekly_analysis": "analysis",
    "plateau_explainer": "analysis",
    "weight_spike_explainer": "analysis",
    "weekly_report": "reports",
}


@dataclass(frozen=True)
class PromptPair:
    cached_system: str
    task_system: str


class PromptLibrary:
    def __init__(
        self,
        master: str,
        modules: dict[str, str],
        tasks: dict[str, str],
        *,
        retry: str,
        voice: str,
    ) -> None:
        self._master = master
        self._modules = modules
        self._tasks = tasks
        self._retry = retry
        self.voice_style = voice  # prompts/voice.md: how voice replies should sound

    @classmethod
    def load(cls, root: Path = PROMPTS_DIR) -> "PromptLibrary":
        def read(path: Path) -> str:
            if not path.is_file():
                raise ConfigError(f"prompt file missing: {path.relative_to(root.parent)}")
            return path.read_text(encoding="utf-8").strip()

        master = read(root / "master.md")
        modules = {
            module: read(root / "modules" / f"{module}.md") for module in set(TASK_MODULES.values())
        }
        tasks = {task: read(root / "tasks" / f"{task}.md") for task in TASK_MODULES}
        return cls(
            master, modules, tasks, retry=read(root / "retry.md"), voice=read(root / "voice.md")
        )

    def retry_note(self, problem: str) -> str:
        """prompts/retry.md: appended when an answer broke its contract (one retry)."""
        return self._retry.replace("{problem}", problem)

    def for_task(self, task: str) -> PromptPair:
        module = TASK_MODULES[task]
        return PromptPair(
            cached_system=f"{self._master}\n\n{self._modules[module]}",
            task_system=self._tasks[task],
        )
