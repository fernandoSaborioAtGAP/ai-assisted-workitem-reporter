"""Core library functions: draft(), submit(), search().

Phase 2 implements draft() and submit() for single-file input with existence-only
validation and direct PBI creation (no dup detection, no validation loop).
Phases 3-6 extend these functions progressively.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime

from pbi_agent import extractor as _ext
from pbi_agent import validator as _val
from pbi_agent.ado.client import AdoClient
from pbi_agent.ado.workitems import create_pbi
from pbi_agent.errors import LLMError, ValidationError
from pbi_agent.models import (
    AgentConfig,
    Draft,
    DraftResponse,
    SearchResponse,
    SubmitResponseCreated,
)
from pbi_agent.telemetry import TelemetryRecorder


def draft(
    input_text: str,
    *,
    config: AgentConfig,
    recorder: TelemetryRecorder,
    attachments: list[str] | None = None,
    overrides: dict[str, object] | None = None,
) -> DraftResponse:
    """Extract fields from input text, validate existence, return a ready draft.

    Phase 2: no re-extraction loop, no linter, no ADO path resolution.
    """
    api_key = os.environ[config.llm.api_key_env_var]
    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    try:
        draft_obj, tok_in, tok_out = _ext.extract(
            [input_text],
            llm_model=config.llm.extractor_model,
            api_key=api_key,
            area_path=config.defaults.area_path,
            iteration_path=config.defaults.iteration_path,
            parent_id=config.defaults.parent_id,
            related_ids=list(config.defaults.related_ids),
            require_subtype_tag=config.title.require_subtype_tag,
        )
        draft_obj.title = f"{config.title.prepend} {draft_obj.title}".strip()
        ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        recorder.record(
            "extract",
            outcome="ok",
            ts_start=ts_start,
            ts_end=ts_end,
            llm_model=config.llm.extractor_model,
            tokens_in=tok_in,
            tokens_out=tok_out,
        )
    except LLMError as exc:
        ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        recorder.record(
            "extract",
            outcome="failed",
            ts_start=ts_start,
            ts_end=ts_end,
            error_class=type(exc).__name__,
        )
        raise

    val_result = _val.validate(draft_obj)
    if not val_result.ok:
        raise ValidationError(val_result.errors)

    return DraftResponse(status="ready", draft=draft_obj)


def submit(
    draft_obj: Draft,
    *,
    config: AgentConfig,
    recorder: TelemetryRecorder,
) -> SubmitResponseCreated:
    """Create a PBI in ADO. Phase 2: no duplicate detection.

    Phases 5-6 extend this to run dup detection and the novelty judge.
    """
    pat = os.environ[config.azure_devops.pat_env_var]
    client = AdoClient(config.azure_devops.org_url, config.azure_devops.project, pat)
    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    result = asyncio.run(create_pbi(client, draft_obj))
    ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    pbi_id = int(str(result["id"]))
    url = (
        f"{config.azure_devops.org_url}/{config.azure_devops.project}" f"/_workitems/edit/{pbi_id}"
    )
    recorder.record("create", outcome="ok", ts_start=ts_start, ts_end=ts_end, ado_status=200)
    return SubmitResponseCreated(status="created", pbi_id=pbi_id, url=url, title=draft_obj.title)


def search(query: str, scope: str | None = None) -> SearchResponse:
    """Standalone duplicate search. Phase 5."""
    raise NotImplementedError
