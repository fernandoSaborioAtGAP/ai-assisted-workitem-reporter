"""Unit tests for the pbi_agent.errors exception hierarchy."""

from __future__ import annotations

from pbi_agent.errors import AdoAuthError


def test_ado_auth_error_message_is_human_readable() -> None:
    """str(AdoAuthError) must not expose raw HTML or response body."""
    html = "<html><body>Object moved</body></html>"
    msg = str(AdoAuthError(302, html))
    assert "<html>" not in msg
    assert "authentication failed" in msg.lower()


def test_ado_auth_error_message_human_readable_on_401() -> None:
    """Same check for a plain 401 with no body."""
    msg = str(AdoAuthError(401))
    assert "<html>" not in msg
    assert "authentication failed" in msg.lower()


def test_ado_auth_error_preserves_status() -> None:
    """.status attribute must equal the HTTP status code passed in."""
    err = AdoAuthError(403, "forbidden")
    assert err.status == 403


def test_ado_auth_error_preserves_response_body() -> None:
    """.response_body attribute must hold the original response text."""
    body = "some raw body"
    err = AdoAuthError(401, body)
    assert err.response_body == body
