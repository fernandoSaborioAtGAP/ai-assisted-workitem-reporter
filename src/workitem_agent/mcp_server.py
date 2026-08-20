"""MCP server entry point (stdio and HTTP transports).

Exposes workitem_draft, workitem_submit, workitem_search as MCP tools over stdio
(for Claude Desktop / Claude Code) and streamable-HTTP (for remote clients).
All tool logic delegates unchanged to core.py — this module is a pure
transport adapter.  See DESIGN §8.1, IMPLEMENTATION §12.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

import anyio
from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError as PydanticValidationError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from .config import load_config
from .core import draft as core_draft
from .core import search as core_search
from .core import submit as core_submit
from .models import AgentConfig, Attachment, Draft
from .telemetry import TelemetryRecorder, resolve_telemetry_path

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(server: FastMCP) -> AsyncIterator[None]:
    try:
        config = load_config()
    except Exception as exc:
        logger.warning("Skipping embedding pre-warm: config unavailable (%s)", exc)
        yield
        return
    from workitem_agent.embeddings import make_embedding_provider

    print(
        "workitem-agent: pre-loading embedding model (first run may download ~175 MB)...",
        file=sys.stderr,
        flush=True,
    )
    embedding = make_embedding_provider(config.embedding)
    await anyio.to_thread.run_sync(lambda: embedding.embed(["warmup"]))
    print("workitem-agent: embedding model ready", file=sys.stderr, flush=True)
    yield


mcp = FastMCP("workitem-agent", lifespan=_lifespan)


def _ctx() -> tuple[AgentConfig, TelemetryRecorder]:
    config = load_config()
    tel_path = resolve_telemetry_path(config.telemetry.path, config.telemetry.enabled)
    recorder = TelemetryRecorder(str(uuid.uuid4()), tel_path)
    return config, recorder


@mcp.tool()
async def workitem_draft(
    input: str,
    type: str | None = None,
    attachments: list[str] | None = None,
    preuploaded: list[dict[str, object] | str] | None = None,
    overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    """Parse free-form input and extract a structured work item draft.

    Returns a DraftResponse (status 'needs_info' or 'ready').
    When status is 'needs_info', read missing[].prompt, collect answers
    from the user, and call workitem_draft again with the accumulated text —
    passing the previous response's `draft.attachments` back as `preuploaded`,
    and *omitting* `attachments` on that second call. Re-passing `attachments`
    would upload the same files again and orphan the first set of blobs, which
    ADO garbage-collects.
    When status is 'ready', show the draft to the user for confirmation
    before calling workitem_submit.

    `type` selects the work item type to create. Available values come from the
    shipped type specs — currently "product_backlog_item", "bug" and "feature".
    Matching is case-insensitive and each type's short label works too, so "PBI"
    means "product_backlog_item". Omit it to use the configured default.

    `attachments` is a list of local file paths to upload. `preuploaded` takes
    the `{name, url, is_image}` entries from an earlier response's
    `draft.attachments` (a bare list of ADO attachment URLs is also accepted).

    `overrides` replaces configured defaults for this call only. Currently the
    `relations` key is honored — it takes a list of {id, relation} entries, e.g.
    ``overrides={"relations": [{"id": 760879, "relation": "parent"}]}`` — and
    fully replaces [defaults].relations (an empty list clears all links).
    """
    config, recorder = _ctx()
    attachment_paths = [Path(a) for a in attachments] if attachments else None
    carried = [
        Attachment.from_url(a) if isinstance(a, str) else Attachment.model_validate(a)
        for a in preuploaded or []
    ]
    # The explicit parameter wins over the same key in `overrides`: it is the
    # documented way to pick a type, and it is what shows up in the tool schema.
    effective = dict(overrides) if overrides else {}
    if type is not None:
        effective["work_item_type"] = type
    result = await anyio.to_thread.run_sync(
        lambda: core_draft(
            text_content=[input],
            attachment_paths=attachment_paths,
            preuploaded=carried or None,
            config=config,
            recorder=recorder,
            overrides=effective or None,
        )
    )
    return result.model_dump()


@mcp.tool()
async def workitem_submit(draft: dict[str, object]) -> dict[str, object]:
    """Submit a validated draft to Azure DevOps.

    Accepts either a bare Draft dict or the full DraftResponse dict returned
    by workitem_draft (status 'ready').  Returns SubmitResponse with status
    'created', 'duplicate_appended', or 'duplicate_no_new_info'.
    """
    config, recorder = _ctx()
    if "status" in draft and "draft" in draft:
        draft = cast(dict[str, object], draft["draft"])  # unwrap DraftResponse → Draft
    try:
        draft_obj = Draft.model_validate(draft)
    except PydanticValidationError as exc:
        # `work_item_type` is required with no default, so a draft dict from an
        # older build lands here. Report it as data rather than crashing the tool.
        return {
            "status": "error",
            "error": "invalid draft",
            "detail": exc.errors(include_url=False),
        }
    result = await anyio.to_thread.run_sync(
        lambda: core_submit(draft_obj, config=config, recorder=recorder)
    )
    return result.model_dump()


@mcp.tool()
async def workitem_search(query: str, scope: str | None = None) -> dict[str, object]:
    """Search for existing work items similar to the given query text.

    Spans every configured work item type, so a Bug that resembles an existing
    Product Backlog Item still shows up. No side effects — read-only. Returns
    SearchResponse with a ranked list of candidates, each carrying the ADO type
    it belongs to.
    """
    config, recorder = _ctx()
    result = await anyio.to_thread.run_sync(
        lambda: core_search(query, config=config, recorder=recorder, scope=scope)
    )
    return result.model_dump()


# ── Deprecated aliases ────────────────────────────────────────────────────────
# The tools were pbi_* before the agent grew beyond Product Backlog Items. These
# wrappers keep an already-registered client working; they take the same
# arguments and return the same payload. Remove once no caller uses them.


@mcp.tool()
async def pbi_draft(
    input: str,
    type: str | None = None,
    attachments: list[str] | None = None,
    preuploaded: list[dict[str, object] | str] | None = None,
    overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    """Deprecated alias for workitem_draft. Prefer workitem_draft."""
    result = await workitem_draft(
        input,
        type=type,
        attachments=attachments,
        preuploaded=preuploaded,
        overrides=overrides,
    )
    return cast(dict[str, object], result)


@mcp.tool()
async def pbi_submit(draft: dict[str, object]) -> dict[str, object]:
    """Deprecated alias for workitem_submit. Prefer workitem_submit."""
    return cast(dict[str, object], await workitem_submit(draft))


@mcp.tool()
async def pbi_search(query: str, scope: str | None = None) -> dict[str, object]:
    """Deprecated alias for workitem_search. Prefer workitem_search."""
    return cast(dict[str, object], await workitem_search(query, scope=scope))


class _BearerTokenMiddleware(BaseHTTPMiddleware):
    """Reject requests that don't carry the expected bearer token."""

    def __init__(self, app: object, token: str) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._token = token

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path == "/health":
            return Response('{"status":"ok"}', status_code=200, media_type="application/json")
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] != self._token:
            return Response("Unauthorized", status_code=401)
        return await call_next(request)


async def _run_http_async(port: int, token: str) -> None:  # pragma: no cover
    import uvicorn

    base_app = mcp.streamable_http_app()
    app = _BearerTokenMiddleware(base_app, token)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


def main() -> None:
    """Launch the MCP server (--transport stdio or --transport http)."""
    parser = argparse.ArgumentParser(
        prog="workitem-agent-mcp",
        description="Work Item Agent MCP server",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        required=True,
        help="Transport to use: stdio (for Claude Desktop) or http (long-lived server)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=3000,
        help="Port for HTTP transport (default: 3000)",
    )
    parser.add_argument(
        "--auth-token-env-var",
        default="MCP_AUTH_TOKEN",
        dest="auth_token_env_var",
        help="Name of env var holding the HTTP bearer token (default: MCP_AUTH_TOKEN)",
    )
    args = parser.parse_args()

    logging.basicConfig(stream=sys.stderr, level=logging.INFO)

    if args.transport == "stdio":
        print("workitem-agent MCP server ready (stdio)", file=sys.stderr, flush=True)
        mcp.run(transport="stdio")
    else:
        token = os.environ.get(args.auth_token_env_var)
        if not token:
            sys.exit(f"Error: env var {args.auth_token_env_var!r} is not set")
        anyio.run(_run_http_async, args.port, token)
