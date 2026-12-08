"""Typed exceptions for the app.

Code raises one of these instead of a bare `Exception`, so callers can catch
exactly what they expect and let everything else bubble up.
"""


class MizanError(Exception):
    """Base class for every error raised by this app."""


class ConfigError(MizanError):
    """A required setting is missing or invalid."""


class ContractValidationError(MizanError):
    """An LLM response did not match its pydantic contract."""


class DatabaseError(MizanError):
    """The database did something unexpected (e.g. returned no id after an insert)."""


class ExternalServiceError(MizanError):
    """A call to an outside API (Anthropic, OpenAI, USDA, Supabase Storage) failed."""


class LlmError(ExternalServiceError):
    """The Anthropic API call itself failed (network, rate limit after retries, 5xx)."""
