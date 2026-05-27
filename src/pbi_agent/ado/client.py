"""ADO HTTP client: authentication, retry policy, request dispatch.

Stub for Phase 0. Implemented in Phase 1. See DESIGN §10.1-10.3, IMPLEMENTATION §9.2.
"""

from __future__ import annotations


class AdoClient:
    """Authenticated httpx client for Azure DevOps REST API v7.1."""

    def __init__(self, org_url: str, project: str, pat: str) -> None:
        self.org_url = org_url
        self.project = project
        self._pat = pat

    async def get(self, path: str, **params: object) -> dict[str, object]:
        """GET request against the ADO API. Returns response JSON."""
        raise NotImplementedError

    async def post(self, path: str, body: object) -> dict[str, object]:
        """POST request against the ADO API. Returns response JSON."""
        raise NotImplementedError

    async def patch(self, path: str, body: object) -> dict[str, object]:
        """PATCH request against the ADO API. Returns response JSON."""
        raise NotImplementedError
