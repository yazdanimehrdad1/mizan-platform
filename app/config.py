"""Application settings, loaded from environment variables.

This is the ONLY place the app reads configuration. Everything else receives a
`Settings` object (via FastAPI `Depends(get_settings)` or as a function argument),
so tests can build their own `Settings(...)` without touching the real environment.

Secrets are typed as `SecretStr`: printing or logging them shows `**********`
instead of the value. Call `.get_secret_value()` only at the point of use.
Secrets are optional here because Phase 0 needs none of them; each phase that
starts using one will make it required (and fail fast at startup if missing).
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The repo root (this file is app/config.py, so two levels up).
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    """All runtime configuration. Field names map to UPPER_CASE env vars."""

    model_config = SettingsConfigDict(
        # A local `.env` at the project root is read if present (never committed;
        # see .gitignore). Anchored to the root so it works from any working dir.
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        # `KEY=` (blank) counts as "not set" → the default (None for secrets),
        # so a half-filled copy of env.example can't look configured.
        env_ignore_empty=True,
        extra="ignore",
    )

    # --- General -------------------------------------------------------------
    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # "json" for Railway (machine-readable), "console" for readable local output.
    log_format: Literal["json", "console"] = "console"

    # --- Per-user defaults (each user can change these in /settings) ---------
    default_timezone: str = "America/Los_Angeles"
    default_language: Literal["en", "fa", "mixed"] = "en"
    default_display_units: Literal["us", "metric"] = "us"

    # --- Cost guardrail ------------------------------------------------------
    # Owner gets a Telegram alert when one day's LLM/API spend passes this.
    daily_cost_alert_usd: float = Field(default=1.0, gt=0)

    # --- Telegram -------------------------------------------------------------
    # "polling" on a laptop (`make bot`), "webhook" on Railway (D-016).
    telegram_mode: Literal["polling", "webhook"] = "polling"
    # The owner's numeric Telegram id; the only user allowed in before invites (D-018).
    owner_telegram_id: int | None = None

    # --- Database (D-013, D-015) ---------------------------------------------
    # Admin connection: used ONLY by `make migrate` to change the schema.
    database_url: SecretStr | None = None
    # Limited `mizan_app` role: used by the running app; RLS applies to it.
    app_database_url: SecretStr | None = None

    # --- Web (Phase 6-7) ------------------------------------------------------
    # The app's public https address on Railway, e.g. https://mizan.up.railway.app.
    # Needed for the Apple Health webhook address and the /charts links.
    public_base_url: str | None = None
    # Signs /charts links (any long random string). Unset = /charts is switched off.
    chart_link_secret: SecretStr | None = None
    health_guide_url: str = (
        "https://github.com/yazdanimehrdad1/mizan-platform/blob/main/docs/APPLE_HEALTH_SETUP.md"
    )

    # --- Secrets (used from Phase 1 onward) ----------------------------------
    telegram_bot_token: SecretStr | None = None
    telegram_webhook_secret: SecretStr | None = None
    supabase_url: str | None = None
    supabase_service_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    usda_api_key: SecretStr | None = None

    @field_validator("chart_link_secret")
    @classmethod
    def _long_enough(cls, secret: SecretStr | None) -> SecretStr | None:
        # It signs /charts links: a short one could be guessed. 32+ random characters.
        if secret is not None and len(secret.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"CHART_LINK_SECRET must be at least {MIN_SECRET_LENGTH} characters")
        return secret


@lru_cache
def get_settings() -> Settings:
    """Return the settings, built once per process and then reused.

    `lru_cache` makes this behave like a lazy singleton without a module-level
    global. Tests override it with `app.dependency_overrides[get_settings]`.
    """
    return Settings()
