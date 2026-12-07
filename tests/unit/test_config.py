"""Settings load with the agreed defaults and can be overridden by env vars."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from tests.conftest import make_test_settings


def test_defaults_match_confirmed_decisions() -> None:
    settings = make_test_settings()

    assert settings.default_timezone == "America/Los_Angeles"
    assert settings.default_language == "en"
    assert settings.default_display_units == "us"
    assert settings.daily_cost_alert_usd == 1.0


def test_env_vars_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEFAULT_LANGUAGE", "fa")
    monkeypatch.setenv("DAILY_COST_ALERT_USD", "2.5")

    settings = make_test_settings()

    assert settings.default_language == "fa"
    assert settings.daily_cost_alert_usd == 2.5


def test_invalid_language_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEFAULT_LANGUAGE", "de")

    with pytest.raises(ValidationError):
        make_test_settings()


def test_secrets_are_masked_when_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")

    settings = make_test_settings()

    assert "sk-test-not-real" not in repr(settings)
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-test-not-real"


def test_blank_values_in_env_file_count_as_unset(tmp_path: Path) -> None:
    # Mirrors copying env.example to .env without filling in the secrets.
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAM_BOT_TOKEN=\nSUPABASE_URL=\nDEFAULT_LANGUAGE=fa\n")

    settings = Settings(_env_file=env_file)  # pyright: ignore[reportCallIssue]

    assert settings.telegram_bot_token is None
    assert settings.supabase_url is None
    assert settings.default_language == "fa"
