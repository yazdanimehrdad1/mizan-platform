"""Load the fixed user-facing texts from `strings/<language>.toml` (D-019).

Usage: `catalog.for_language("fa").text("onb.height")`, or with placeholders
`.text("common.refusal", telegram_id=123)`.
"""

import tomllib
from pathlib import Path
from typing import Self

from app.contracts.user import Language
from app.errors import ConfigError

STRINGS_DIR = Path(__file__).resolve().parent / "strings"

# Fixed texts exist in English and Persian; "mixed" users get the Persian ones.
_FILE_FOR_LANGUAGE: dict[Language, str] = {"en": "en", "fa": "fa", "mixed": "fa"}


class Strings:
    """All texts for one language, addressed by dotted keys like "onb.height"."""

    def __init__(self, texts: dict[str, str]) -> None:
        self._texts = texts

    def text(self, key: str, **placeholders: object) -> str:
        try:
            template = self._texts[key]
        except KeyError:
            raise ConfigError(f"missing UI text: {key}") from None
        return template.format(**placeholders) if placeholders else template

    def all_keys(self) -> set[str]:
        return set(self._texts)


class StringCatalog:
    """Texts for every supported language, loaded once at startup."""

    def __init__(self, by_file: dict[str, Strings]) -> None:
        self._by_file = by_file

    @classmethod
    def load(cls, directory: Path = STRINGS_DIR) -> Self:
        by_file = {
            file_name: Strings(_flatten(tomllib.loads(path.read_text(encoding="utf-8"))))
            for file_name in set(_FILE_FOR_LANGUAGE.values())
            for path in [directory / f"{file_name}.toml"]
        }
        return cls(by_file)

    def for_language(self, language: Language) -> Strings:
        return self._by_file[_FILE_FOR_LANGUAGE[language]]

    def files(self) -> dict[str, Strings]:
        return dict(self._by_file)


def _flatten(table: dict[str, object], prefix: str = "") -> dict[str, str]:
    """{"onb": {"height": "..."}} -> {"onb.height": "..."}."""
    flat: dict[str, str] = {}
    for key, value in table.items():
        dotted = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{dotted}."))  # pyright: ignore[reportUnknownArgumentType]
        elif isinstance(value, str):
            flat[dotted] = value
        else:
            raise ConfigError(f"UI text {dotted} must be a string")
    return flat
