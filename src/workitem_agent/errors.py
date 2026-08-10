"""Exception hierarchy for workitem-agent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from workitem_agent.models import FieldError


def _extract_ado_message(response_body: str | None) -> str | None:
    """Return ADO's human-readable `message` field if the body is JSON, else None."""
    if not response_body:
        return None
    try:
        data = json.loads(response_body)
    except ValueError:
        return None
    if isinstance(data, dict):
        message = data.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    return None


def _extract_llm_message(exc: object, *, context: str = "") -> str:
    """Return a human-readable message for an Anthropic SDK error (no raw JSON dump)."""
    status = getattr(exc, "status_code", None)
    suffix = f" ({context})" if context else ""
    if status == 401:
        return (
            f"LLM API authentication failed (HTTP 401){suffix}. The Anthropic API key "
            "is invalid or expired. Check the ANTHROPIC_API_KEY environment variable."
        )
    if status == 403:
        return (
            f"LLM API authorization failed (HTTP 403){suffix}. The Anthropic API key "
            "lacks permission for this request."
        )
    if status == 429:
        return f"LLM API rate limit exceeded (HTTP 429){suffix}. Retry later."
    if isinstance(status, int) and status >= 500:
        return (
            f"LLM API server error (HTTP {status}){suffix}. The Anthropic service is "
            "unavailable; retry later."
        )
    # Connection/timeout or unknown: surface the SDK's short message, never the JSON dump.
    detail = getattr(exc, "message", None) or exc.__class__.__name__
    return f"LLM API error{suffix}: {detail}"


class WorkItemAgentError(Exception):
    """Base class for all workitem-agent errors."""


# Deprecated alias kept for callers written against the pre-rename name.
PbiAgentError = WorkItemAgentError


class ConfigError(WorkItemAgentError):
    """Raised when configuration cannot be loaded or is invalid."""


class ValidationError(WorkItemAgentError):
    """Raised when draft field validation fails."""

    def __init__(self, errors: list[FieldError]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} validation error(s)")


class AdoApiError(WorkItemAgentError):
    """Base class for Azure DevOps API errors."""

    def __init__(self, status: int, response_body: str | None = None) -> None:
        self.status = status
        self.response_body = response_body
        detail = _extract_ado_message(response_body) or response_body
        msg = f"ADO API error {status}"
        if detail:
            msg += f": {detail}"
        super().__init__(msg)


class AdoAuthError(AdoApiError):
    """Raised on 401, 403, or redirect (3xx) responses from ADO."""

    def __init__(self, status: int, response_body: str | None = None) -> None:
        self.status = status
        self.response_body = response_body
        if status == 403:
            message = (
                "ADO authorization failed (HTTP 403). Your PAT is valid but lacks "
                "permission to create work items. Ensure it has the 'Work Items "
                "(Read & Write)' scope and that your account has contribute rights "
                "to the project."
            )
        else:
            message = (
                f"ADO authentication failed (HTTP {status}). The PAT is invalid/expired, "
                "or it lacks the 'Work Items (Read & Write)' scope (a missing write scope "
                "can surface as 401). Verify both and retry."
            )
        WorkItemAgentError.__init__(self, message)


class AdoNotFoundError(AdoApiError):
    """Raised on 404 responses from ADO."""


class AdoRateLimitError(AdoApiError):
    """Raised on 429 responses from ADO."""


class AdoServerError(AdoApiError):
    """Raised on 5xx responses from ADO."""


class EmbeddingError(WorkItemAgentError):
    """Raised when an embedding provider fails."""


class LLMError(WorkItemAgentError):
    """Raised when an LLM call fails."""


class IncompleteExtractionError(LLMError):
    """Raised when the extractor LLM returns a work item missing required fields.

    Distinct from a transport/auth/rate LLMError: this is a recoverable
    model-output problem (often a truncated reply), so core.draft() retries it
    within the extraction budget and, if still unresolved, surfaces it to the
    user via a needs_info DraftResponse. Subclasses LLMError so existing
    `except LLMError` sites keep catching it.
    """

    def __init__(
        self,
        *,
        missing: set[str],
        present: list[str],
        truncated: bool,
    ) -> None:
        self.missing = missing
        self.present = present
        self.truncated = truncated
        missing_str = ", ".join(sorted(missing)) or "(none)"
        present_str = ", ".join(present) or "(none)"
        if truncated:
            message = (
                "The model returned an incomplete work item: its response was cut off at "
                f"the output-token limit. Got: {present_str}. Missing: {missing_str}."
            )
        else:
            message = (
                "The model returned an incomplete work item: it omitted required fields. "
                f"Got: {present_str}. Missing: {missing_str}."
            )
        super().__init__(message)
