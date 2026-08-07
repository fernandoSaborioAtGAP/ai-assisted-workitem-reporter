"""Unit tests for AdoClient retry logic — Phase 8 coverage.

Complements tests/integration/test_ado_client.py. Focuses on:
- 5xx retry success (recovery case)
- Retry-After header value passed to sleep
- Exponential backoff progression for 5xx
- AdoApiError for unrecognised non-success status codes
"""

from __future__ import annotations

import pytest
import respx
from httpx import Response

from workitem_agent.ado.client import _MAX_RETRIES_5XX, _MAX_RETRIES_429, AdoClient
from workitem_agent.errors import AdoApiError

ORG = "https://dev.azure.com/testorg"
PROJECT = "TestProject"
PAT = "fake-pat"


def make_client() -> AdoClient:
    return AdoClient(ORG, PROJECT, PAT)


# ── 5xx: retry succeeds on second attempt ────────────────────────────────────


@respx.mock
@pytest.mark.asyncio
async def test_retry_5xx_succeeds_on_second_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    import workitem_agent.ado.client as ado_client_mod

    async def _noop_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _noop_sleep)

    route = respx.get(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(503, text="Service Unavailable"),
        Response(200, json={"recovered": True}),
    ]

    client = make_client()
    result = await client.get("_apis/wit/workitems")
    assert result == {"recovered": True}


# ── 429: Retry-After header value is passed to asyncio.sleep ─────────────────


@respx.mock
@pytest.mark.asyncio
async def test_retry_429_uses_retry_after_header_value(monkeypatch: pytest.MonkeyPatch) -> None:
    import workitem_agent.ado.client as ado_client_mod

    sleep_calls: list[float] = []

    async def _capture_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _capture_sleep)

    route = respx.get(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(429, headers={"Retry-After": "5"}, text="Too Many Requests"),
        Response(200, json={"ok": True}),
    ]

    client = make_client()
    await client.get("_apis/wit/workitems")

    assert sleep_calls == [5]


@respx.mock
@pytest.mark.asyncio
async def test_retry_429_defaults_to_1s_when_no_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import workitem_agent.ado.client as ado_client_mod

    sleep_calls: list[float] = []

    async def _capture_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _capture_sleep)

    route = respx.get(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(429, text="Too Many Requests"),  # no Retry-After header
        Response(200, json={"ok": True}),
    ]

    client = make_client()
    await client.get("_apis/wit/workitems")

    assert sleep_calls == [1]


# ── 5xx: backoff progression is exponential ──────────────────────────────────


@respx.mock
@pytest.mark.asyncio
async def test_retry_5xx_exponential_backoff_progression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import workitem_agent.ado.client as ado_client_mod

    sleep_calls: list[float] = []

    async def _capture_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _capture_sleep)

    # Two 5xx failures then success (uses both retry slots)
    route = respx.get(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(500, text="Internal Server Error"),  # sleep(2^0 = 1)
        Response(502, text="Bad Gateway"),  # sleep(2^1 = 2)
        Response(200, json={"ok": True}),
    ]

    client = make_client()
    result = await client.get("_apis/wit/workitems")

    assert result == {"ok": True}
    assert sleep_calls == [1.0, 2.0]


# ── Non-mapped status raises AdoApiError ─────────────────────────────────────


@respx.mock
@pytest.mark.asyncio
async def test_unrecognised_error_status_raises_ado_api_error() -> None:
    respx.get(url__startswith=f"{ORG}/{PROJECT}").mock(
        return_value=Response(422, text="Unprocessable Entity")
    )
    client = make_client()
    with pytest.raises(AdoApiError) as exc_info:
        await client.get("_apis/wit/workitems")
    assert exc_info.value.status == 422


# ── Constants sanity check ────────────────────────────────────────────────────


def test_retry_constants() -> None:
    assert _MAX_RETRIES_429 == 3
    assert _MAX_RETRIES_5XX == 2


# ── post / patch / post_json_patch go through _request ───────────────────────


@respx.mock
@pytest.mark.asyncio
async def test_post_propagates_429_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    import workitem_agent.ado.client as ado_client_mod

    async def _noop_sleep(_: float) -> None:
        pass

    monkeypatch.setattr(ado_client_mod.asyncio, "sleep", _noop_sleep)

    route = respx.post(url__startswith=f"{ORG}/{PROJECT}")
    route.side_effect = [
        Response(429, headers={"Retry-After": "0"}, text="Rate limited"),
        Response(200, json={"id": 42}),
    ]

    client = make_client()
    result = await client.post("_apis/wit/workitems", body={"x": 1})
    assert result == {"id": 42}
