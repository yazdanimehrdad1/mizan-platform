"""Shared test setup."""

import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def isolate_from_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every app setting from the OS environment for each test.

    Without this, a developer who exported e.g. DEFAULT_LANGUAGE would see tests
    fail for reasons unrelated to the code. Tests that need a value set it themselves.
    """
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)


def make_test_settings(**overrides: object) -> Settings:
    """Settings with defaults only: no `.env` file, no OS env (see fixture above)."""
    return Settings(_env_file=None, **overrides)  # pyright: ignore[reportCallIssue]
