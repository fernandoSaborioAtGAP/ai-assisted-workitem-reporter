"""Exception hierarchy for pbi-agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pbi_agent.models import FieldError


class PbiAgentError(Exception):
    """Base class for all pbi-agent errors."""


class ConfigError(PbiAgentError):
    """Raised when configuration cannot be loaded or is invalid."""


class ValidationError(PbiAgentError):
    """Raised when draft field validation fails."""

    def __init__(self, errors: list[FieldError]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} validation error(s)")


class AdoApiError(PbiAgentError):
    """Base class for Azure DevOps API errors."""

    def __init__(self, status: int, response_body: str | None = None) -> None:
        self.status = status
        self.response_body = response_body
        msg = f"ADO API error {status}"
        if response_body:
            msg += f": {response_body}"
        super().__init__(msg)


class AdoAuthError(AdoApiError):
    """Raised on 401, 403, or redirect (3xx) responses from ADO."""

    def __init__(self, status: int, response_body: str | None = None) -> None:
        self.status = status
        self.response_body = response_body
        PbiAgentError.__init__(
            self,
            f"ADO authentication failed (HTTP {status}). "
            "Check your PAT is valid and has 'Work Items (read & write)' scope.",
        )


class AdoNotFoundError(AdoApiError):
    """Raised on 404 responses from ADO."""


class AdoRateLimitError(AdoApiError):
    """Raised on 429 responses from ADO."""


class AdoServerError(AdoApiError):
    """Raised on 5xx responses from ADO."""


class EmbeddingError(PbiAgentError):
    """Raised when an embedding provider fails."""


class LLMError(PbiAgentError):
    """Raised when an LLM call fails."""
