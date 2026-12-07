"""Settings load with the agreed defaults and can be overridden by env vars."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings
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


def test_env_example_parses_to_the_defaults() -> None:
    # Copying env.example to .env must work as-is: inline comments are not values,
    # and blank secrets stay unset.
    settings = Settings(_env_file=PROJECT_ROOT / "env.example")  # pyright: ignore[reportCallIssue]

    assert settings.telegram_mode == "polling"
    assert settings.owner_telegram_id is None
    assert settings.database_url is None
    assert settings.default_timezone == "America/Los_Angeles"


def test_http_libraries_never_log_request_urls() -> None:
    # Telegram request URLs contain the bot token; INFO logs would leak it.
    import logging

    from app.log import configure_logging

    configure_logging(make_test_settings(log_level="DEBUG"))

    for library in ("httpx", "httpcore", "telegram"):
        assert not logging.getLogger(library).isEnabledFor(logging.INFO)
