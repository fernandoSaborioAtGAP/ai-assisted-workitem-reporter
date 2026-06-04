"""Unit tests for the pbi_agent.errors exception hierarchy."""

from __future__ import annotations

import json

from pbi_agent.errors import AdoApiError, AdoAuthError, AdoNotFoundError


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


def test_ado_auth_error_403_mentions_permissions() -> None:
    """403 must read as an authorization/permission failure, not just 'authentication'."""
    msg = str(AdoAuthError(403, "Forbidden"))
    assert "<html>" not in msg
    assert "authorization failed" in msg.lower()
    assert "permission" in msg.lower()
    assert "Forbidden" not in msg  # raw response body must not leak


def test_ado_auth_error_401_mentions_scope() -> None:
    """401 message must name both the invalid-PAT and missing-write-scope causes."""
    msg = str(AdoAuthError(401)).lower()
    assert "authentication failed" in msg
    assert "scope" in msg


def test_ado_auth_error_preserves_status() -> None:
    """.status attribute must equal the HTTP status code passed in."""
    err = AdoAuthError(403, "forbidden")
    assert err.status == 403


def test_ado_auth_error_preserves_response_body() -> None:
    """.response_body attribute must hold the original response text."""
    body = "some raw body"
    err = AdoAuthError(401, body)
    assert err.response_body == body


def test_ado_api_error_extracts_json_message() -> None:
    """A JSON error body should surface only ADO's `message`, not the raw blob."""
    body = json.dumps(
        {
            "$id": "1",
            "innerException": None,
            "message": "TF51011: The specified area path does not exist.",
            "typeName": "Microsoft.VisualStudio.Services.Common.VssPropertyValidationException",
            "typeKey": "VssPropertyValidationException",
        }
    )
    msg = str(AdoApiError(400, body))
    assert "TF51011: The specified area path does not exist." in msg
    assert "{" not in msg
    assert "typeName" not in msg
    assert "typeKey" not in msg


def test_ado_api_error_falls_back_to_raw_body_when_not_json() -> None:
    """A non-JSON body must still appear in the message."""
    msg = str(AdoApiError(400, "Bad Request"))
    assert "ADO API error 400" in msg
    assert "Bad Request" in msg


def test_ado_api_error_no_body() -> None:
    """No body yields the bare status message with no trailing colon."""
    assert str(AdoApiError(400)) == "ADO API error 400"


def test_ado_api_error_preserves_status_and_body() -> None:
    """.status and .response_body retain the original raw values."""
    body = json.dumps({"message": "boom"})
    err = AdoApiError(400, body)
    assert err.status == 400
    assert err.response_body == body


def test_ado_not_found_error_extracts_json_message() -> None:
    """Subclasses inheriting AdoApiError.__init__ also get JSON message extraction."""
    body = json.dumps({"message": "The area path 'Bad\\Path' was not found."})
    msg = str(AdoNotFoundError(404, body))
    assert "The area path 'Bad\\Path' was not found." in msg
    assert "{" not in msg
