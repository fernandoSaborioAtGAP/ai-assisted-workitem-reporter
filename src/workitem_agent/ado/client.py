"""ADO HTTP client: authentication, retry policy, request dispatch.

See DESIGN §10.1-10.3, IMPLEMENTATION §9.2.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

import httpx

from workitem_agent.errors import (
    AdoApiError,
    AdoAuthError,
    AdoNotFoundError,
    AdoRateLimitError,
    AdoServerError,
)

logger = logging.getLogger(__name__)

_API_VERSION = "7.1"
_MAX_RETRIES_429 = 3
_MAX_RETRIES_5XX = 2


class AdoClient:
    """Authenticated httpx client for Azure DevOps REST API v7.1."""

    def __init__(self, org_url: str, project: str, pat: str) -> None:
        self.org_url = org_url.rstrip("/")
        self.project = project
        token = base64.b64encode(f":{pat}".encode()).decode()
        self._auth_header = f"Basic {token}"
        self._base_url = f"{self.org_url}/{project}"

    def _headers(self, content_type: str = "application/json") -> dict[str, str]:
        return {
            "Authorization": self._auth_header,
            "Content-Type": content_type,
            "Accept": "application/json",
        }

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        """GET request against the ADO API. Returns response JSON."""
        url = f"{self._base_url}/{path}"
        query: dict[str, str] = {"api-version": _API_VERSION}
        query.update({k: str(v) for k, v in params.items()})
        return await self._request("GET", url, params=query, headers=self._headers())

    async def post(
        self, path: str, body: Any, *, extra_params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """POST request against the ADO API. Returns response JSON."""
        url = f"{self._base_url}/{path}"
        params: dict[str, str] = {"api-version": _API_VERSION}
        if extra_params:
            params.update(extra_params)
        return await self._request(
            "POST",
            url,
            json=body,
            params=params,
            headers=self._headers(),
        )

    async def patch(self, path: str, body: Any) -> dict[str, Any]:
        """PATCH request against the ADO API. Returns response JSON."""
        url = f"{self._base_url}/{path}"
        return await self._request(
            "PATCH",
            url,
            json=body,
            params={"api-version": _API_VERSION},
            headers=self._headers("application/json-patch+json"),
        )

    async def post_json_patch(self, path: str, body: Any) -> dict[str, Any]:
        """POST with application/json-patch+json content type (work item creation)."""
        url = f"{self._base_url}/{path}"
        return await self._request(
            "POST",
            url,
            json=body,
            params={"api-version": _API_VERSION},
            headers=self._headers("application/json-patch+json"),
        )

    async def post_binary(
        self,
        path: str,
        body: bytes,
        filename: str,
        content_type: str = "application/octet-stream",
    ) -> dict[str, Any]:
        """POST binary body to ADO (attachment uploads). Returns response JSON."""
        url = f"{self._base_url}/{path}"
        headers = {
            "Authorization": self._auth_header,
            "Content-Type": content_type,
            "Accept": "application/json",
        }
        return await self._request(
            "POST",
            url,
            content=body,
            params={"api-version": _API_VERSION, "fileName": filename},
            headers=headers,
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        content: bytes | None = None,
        headers: dict[str, str],
    ) -> dict[str, Any]:
        attempt_429 = 0
        attempt_5xx = 0

        async with httpx.AsyncClient() as client:
            while True:
                response = await client.request(
                    method, url, headers=headers, params=params, json=json, content=content
                )
                short_path = url.split("?")[0]
                logger.info("%s %s → %d", method, short_path, response.status_code)

                status = response.status_code

                if status == 429:
                    if attempt_429 >= _MAX_RETRIES_429:
                        raise AdoRateLimitError(status, response.text)
                    retry_after = int(response.headers.get("Retry-After", "1"))
                    await asyncio.sleep(retry_after)
                    attempt_429 += 1
                    continue

                if status >= 500:
                    if attempt_5xx >= _MAX_RETRIES_5XX:
                        raise AdoServerError(status, response.text)
                    await asyncio.sleep(2**attempt_5xx)
                    attempt_5xx += 1
                    continue

                if status in (401, 403) or status in range(300, 400):
                    raise AdoAuthError(status, response.text)

                if status == 404:
                    raise AdoNotFoundError(status, response.text)

                if not response.is_success:
                    raise AdoApiError(status, response.text)

                return response.json()  # type: ignore[no-any-return]
