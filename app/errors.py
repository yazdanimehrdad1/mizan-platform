"""Typed exceptions for the app.

Code raises one of these instead of a bare `Exception`, so callers can catch
exactly what they expect and let everything else bubble up.
"""


class MizanError(Exception):
    """Base class for every error raised by this app."""


class ConfigError(MizanError):
    """A required setting is missing or invalid."""


class ContractValidationError(MizanError):
    """An LLM response did not match its pydantic contract (after the retry)."""


class DatabaseError(MizanError):
    """The database did something unexpected (e.g. returned no id after an insert)."""
