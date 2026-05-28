"""ADO attachment upload helpers.

Implemented in Phase 4. See DESIGN §10.7.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pbi_agent.ado.client import AdoClient

from pbi_agent.errors import AdoApiError


async def upload_attachment(
    client: AdoClient,
    file_path: Path,
) -> str:
    """Upload a file as an ADO attachment. Returns the attachment URL."""
    body = file_path.read_bytes()
    result = await client.post_binary(
        "_apis/wit/attachments",
        body=body,
        filename=file_path.name,
    )
    url = result.get("url")
    if not url:
        raise AdoApiError(0, f"Attachment upload for {file_path.name!r} returned no URL")
    return str(url)
