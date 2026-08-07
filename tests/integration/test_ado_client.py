"""Integration tests for AdoClient using respx to mock httpx."""

from __future__ import annotations

import pytest
import respx
from httpx import Response

from workitem_agent.ado.client import AdoClient
from workitem_agent.errors import (
    AdoAuthError,
    AdoNotFoundError,
    AdoRateLimitError,
    AdoServerError,
)

ORG = "https://dev.azure.com/testorg"
PROJECT = "TestProject"
PAT = "fake-pat"


def make_client() -> AdoClient:
    return AdoClient(ORG, PROJECT, PAT)


@respx.mock
@pytest.mark.asyncio
async def test_get_success() -> None:
    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(
        return_value=Response(200, json={"value": [{"id": 1}]})
    )
    client = make_client()
    result = await client.get("_apis/wit/workitems", ids="1")
    assert result == {"value": [{"id": 1}]}


@respx.mock
@pytest.mark.asyncio
async def test_auth_error_401() -> None:
    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(
        return_value=Response(401, text="Unauthorized")
    )
    client = make_client()
    with pytest.raises(AdoAuthError) as exc_info:
        await client.get("_apis/wit/workitems")
    assert exc_info.value.status == 401


@respx.mock
@pytest.mark.asyncio
async def test_auth_error_403() -> None:
    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(return_value=Response(403, text="Forbidden"))
    client = make_client()
    with pytest.raises(AdoAuthError) as exc_info:
        await client.get("_apis/wit/workitems")
    assert exc_info.value.status == 403


@respx.mock
@pytest.mark.asyncio
async def test_not_found_404() -> None:
    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(return_value=Response(404, text="Not Found"))
    client = make_client()
    with pytest.raises(AdoNotFoundError) as exc_info:
        await client.get("_apis/wit/classificationnodes/Areas/Bad")
    assert exc_info.value.status == 404


@respx.mock
@pytest.mark.asyncio
async def test_retry_429_eventually_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """After MAX_RETRIES_429 retries all returning 429, raises AdoRateLimitError."""
    import workitem_agent.ado.client as ado_client_mod

    async def _noop_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _noop_sleep)

    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(
        return_value=Response(429, headers={"Retry-After": "0"}, text="Too Many Requests")
    )
    client = make_client()
    with pytest.raises(AdoRateLimitError):
        await client.get("_apis/wit/workitems")


@respx.mock
@pytest.mark.asyncio
async def test_retry_429_succeeds_on_second_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    import workitem_agent.ado.client as ado_client_mod

    async def _noop_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _noop_sleep)

    route = respx.get(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(429, headers={"Retry-After": "0"}, text="Too Many Requests"),
        Response(200, json={"ok": True}),
    ]
    client = make_client()
    result = await client.get("_apis/wit/workitems")
    assert result == {"ok": True}


@respx.mock
@pytest.mark.asyncio
async def test_retry_5xx_eventually_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    import workitem_agent.ado.client as ado_client_mod

    async def _noop_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _noop_sleep)

    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(
        return_value=Response(503, text="Service Unavailable")
    )
    client = make_client()
    with pytest.raises(AdoServerError):
        await client.get("_apis/wit/workitems")


@respx.mock
@pytest.mark.asyncio
async def test_patch_uses_json_patch_content_type() -> None:
    captured: dict[str, str] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["content_type"] = request.headers.get("content-type", "")
        return Response(200, json={"id": 1})

    respx.patch(url__startswith=f"{ORG}/{PROJECT}").mock(side_effect=capture)
    client = make_client()
    body = [{"op": "add", "path": "/fields/x", "value": "y"}]
    await client.patch("_apis/wit/workitems/1", body=body)
    assert "json-patch+json" in captured["content_type"]
