"""Core library functions: draft(), submit(), search()."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from workitem_agent.ado.attachments import upload_attachment
from workitem_agent.ado.client import AdoClient
from workitem_agent.ado.workitems import (
    add_relations,
    append_to_discussion,
    create_work_item,
    fetch_work_items,
)
from workitem_agent.config import resolve_type
from workitem_agent.embeddings import make_embedding_provider
from workitem_agent.engine import extractor as _ext
from workitem_agent.engine import linter as _lint
from workitem_agent.engine import validator as _val
from workitem_agent.engine.dup_detector import find_duplicates
from workitem_agent.engine.novelty_judge import judge_novelty
from workitem_agent.errors import IncompleteExtractionError, LLMError, WorkItemAgentError
from workitem_agent.input_parser import _IMAGE_EXTS
from workitem_agent.models import (
    AgentConfig,
    Attachment,
    CrossTypeMatch,
    Draft,
    DraftResponse,
    FieldError,
    LinterFinding,
    MissingField,
    Relation,
    ResolvedTypeConfig,
    SearchCandidate,
    SearchResponse,
    SubmitResponseAppended,
    SubmitResponseCreated,
    SubmitResponseNoAction,
    WeakMatch,
)
from workitem_agent.relations import coerce_relations
from workitem_agent.telemetry import TelemetryRecorder
from workitem_agent.witypes.spec import WorkItemTypeSpec

logger = logging.getLogger(__name__)


def _img_tags(attachments: list[Attachment]) -> str:
    """Render the image attachments as <img> tags, one per line."""
    return "\n".join(f'<img src="{a.url}" alt="{a.name}" />' for a in attachments if a.is_image)


def _apply_attachments(draft_obj: Draft, attachments: list[Attachment]) -> None:
    """Append <img> tags to description and set attachments on the draft.

    Called after extraction so image embedding is guaranteed regardless of
    what the LLM produced. Mutates draft_obj in place.
    """
    img_html = _img_tags(attachments)
    if img_html:
        draft_obj.description += "\n" + img_html
    draft_obj.attachments = list(attachments)


_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)


def _strip_img_tags(description: str) -> str:
    """Remove <img> tags from a description.

    The tags carry the attachment file name in `alt`, which is noise to a text
    model and is exactly what we do not want echoed back into prose. Applied
    only to what the novelty judge is *given* — the stored description keeps its
    tags, since that is how the screenshots reach a reader of the created item.
    """
    return _IMG_TAG_RE.sub("", description).strip()


def _build_append_comment(summary: str, attachments: list[Attachment]) -> str:
    """Build the System.History body: the judge's prose plus the new evidence.

    Images render inline; anything else becomes a link. Attaching the files is
    what makes these references resolve — see append_to_discussion.
    """
    parts = [f"<p>{html.escape(summary)}</p>"]
    img_html = _img_tags(attachments)
    if img_html:
        parts.append(img_html)
    parts.extend(
        f'<p><a href="{a.url}">{html.escape(a.name)}</a></p>' for a in attachments if not a.is_image
    )
    return "\n".join(parts)


def _format_findings_for_feedback(
    linter_findings: list[LinterFinding],
    validator_errors: list[FieldError],
) -> str:
    """Format linter findings + validator errors into a numbered list for the retry prompt."""
    lines: list[str] = []
    for i, f in enumerate(linter_findings, 1):
        lines.append(f"{i}. [field: {f.field}] Rule: {f.rule} — snippet: {f.snippet!r}")
    offset = len(linter_findings)
    for i, e in enumerate(validator_errors, offset + 1):
        lines.append(f"{i}. [field: {e.field}] Validation error: {e.message}")
    return "\n".join(lines)


def _format_extraction_error_feedback(
    exc: IncompleteExtractionError, spec: WorkItemTypeSpec
) -> str:
    """Build retry-prompt feedback when the previous extraction was incomplete.

    The field list comes from the spec: telling a Bug to return acceptance
    criteria, or omitting repro steps, is exactly the failure this avoids.
    """
    missing_str = ", ".join(sorted(exc.missing)) or "(none)"
    all_fields = ", ".join(f.name for f in spec.extract_fields())
    note = (
        "Your previous response was cut off before all fields were produced."
        if exc.truncated
        else "Your previous response omitted required fields."
    )
    return (
        f"{note} Missing: {missing_str}. Return ALL of: {all_fields}. "
        "Keep the description focused and concise so the complete JSON fits "
        "within the response limit."
    )


def draft(
    text_content: list[str],
    *,
    attachment_paths: list[Path] | None = None,
    preuploaded: list[Attachment] | None = None,
    config: AgentConfig,
    recorder: TelemetryRecorder,
    overrides: dict[str, object] | None = None,
) -> DraftResponse:
    """Extract fields from input, lint, validate, and return a DraftResponse.

    Uploads attachment_paths before the retry loop (once only) and injects
    URLs into text_content. Runs up to config.retry.extraction_max_attempts
    total extraction attempts, shared across linter and validator failures.
    See DESIGN §7, §10.7.

    `preuploaded` carries attachments already uploaded by an earlier call — a
    caller re-running draft() after a `needs_info` round-trip passes them back
    so the evidence survives onto the new Draft without a second upload.
    """
    # ── Resolve the work item type and its settings (DESIGN §4.3) ───────────
    # One call collapses CLI/MCP overrides, [types.<slug>], the global blocks and
    # the spec's own defaults into a single object, so every stage below reads
    # `tcfg` instead of reaching into `config`.
    tcfg = resolve_type(config, overrides=overrides)
    recorder.set_work_item_type(tcfg.slug)

    api_key = os.environ[config.llm.api_key_env_var]
    max_attempts = config.retry.extraction_max_attempts

    # `is not None` — not truthiness — so an explicit `--relations ""` clears all
    # links rather than falling back to the configured defaults.
    if overrides is not None and overrides.get("relations") is not None:
        effective_relations = coerce_relations(overrides["relations"])
    else:
        effective_relations = list(tcfg.relations)

    # ── Upload attachments (once, before the retry loop) ─────────────────────
    # These are applied to draft_obj after extraction (not via the LLM) so the
    # <img> tags are guaranteed present regardless of LLM output. Anything the
    # caller already uploaded on an earlier pass arrives via `preuploaded`.
    attachments: list[Attachment] = list(preuploaded or [])
    if attachment_paths:
        pat = os.environ[config.azure_devops.pat_env_var]
        ado_client = AdoClient(config.azure_devops.org_url, config.azure_devops.project, pat)
        for file_path in attachment_paths:
            ts_att = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
            try:
                url = asyncio.run(upload_attachment(ado_client, file_path))
                is_image = file_path.suffix.lower() in _IMAGE_EXTS
                attachments.append(Attachment(name=file_path.name, url=url, is_image=is_image))
                if is_image:
                    # Inject a plain-text note so the LLM knows an image exists.
                    # The actual <img> tag is appended to the description in Python
                    # after extraction — not left to the LLM to produce.
                    text_content = [*text_content, f"[Image attached: {file_path.name}]"]
                else:
                    text_content = [*text_content, f"[Attachment: {file_path.name}]({url})"]
                recorder.record(
                    "attachment_upload",
                    outcome="ok",
                    ts_start=ts_att,
                    ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
                )
            except Exception as exc:
                text_content = [*text_content, f"[attachment upload failed: {file_path.name}]"]
                recorder.record(
                    "attachment_upload",
                    outcome="failed",
                    ts_start=ts_att,
                    ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
                    error_class=type(exc).__name__,
                )

    last_linter_findings: list[LinterFinding] = []
    last_val_errors: list[FieldError] = []
    last_extraction_error: IncompleteExtractionError | None = None

    for attempt in range(1, max_attempts + 1):
        # ── Extract ───────────────────────────────────────────────────────────
        ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        try:
            # `feedback is None` is what makes this the first attempt's prompt;
            # any later attempt injects the retry preamble plus the findings.
            feedback: str | None = None
            if attempt > 1:
                feedback = (
                    _format_extraction_error_feedback(last_extraction_error, tcfg.spec)
                    if last_extraction_error is not None
                    else _format_findings_for_feedback(last_linter_findings, last_val_errors)
                )
            draft_obj, tok_in, tok_out = _ext.extract(
                text_content,
                spec=tcfg.spec,
                llm_model=tcfg.llm.extractor_model,
                api_key=api_key,
                area_path=tcfg.area_path,
                iteration_path=tcfg.iteration_path,
                relations=effective_relations,
                require_subtype_tag=tcfg.title.require_subtype_tag,
                subtype_examples=tcfg.title.subtype_examples,
                infer_tags=tcfg.extraction.infer_tags,
                max_tokens=tcfg.llm.extractor_max_tokens,
                feedback=feedback,
            )
            # A typo'd extras key would otherwise be stored silently and vanish at
            # create time; the resolved spec is the only place that can catch it.
            tcfg.spec.validate_extras(draft_obj.extras)
            # Extraction succeeded — clear any prior incomplete-extraction state so
            # a subsequent lint/validator retry uses the right feedback.
            last_extraction_error = None
            # Apply title prepend before linting so linter sees the final title
            draft_obj.title = f"{tcfg.title.prepend} {draft_obj.title}".strip()
            ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
            recorder.record(
                "extract",
                outcome="ok",
                attempt=attempt,
                ts_start=ts_start,
                ts_end=ts_end,
                # tcfg, not config: a [types.<slug>.llm] override changes which
                # model actually ran, and telemetry must report the one used.
                llm_model=tcfg.llm.extractor_model,
                tokens_in=tok_in,
                tokens_out=tok_out,
            )
        except IncompleteExtractionError as exc:
            ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
            recorder.record(
                "extract",
                outcome="failed",
                attempt=attempt,
                ts_start=ts_start,
                ts_end=ts_end,
                error_class=type(exc).__name__,
            )
            # Recoverable model-output problem (often a truncated reply). Retry
            # within the budget; only after it's exhausted surface needs_info so
            # the caller (CLI/MCP) can ask the user for a hand. See DESIGN §7.4.
            last_extraction_error = exc
            last_linter_findings = []
            last_val_errors = []
            if attempt < max_attempts:
                continue
            cut_off = " (the model's reply was cut off)" if exc.truncated else ""
            missing_str = ", ".join(sorted(exc.missing))
            return DraftResponse(
                status="needs_info",
                draft=None,
                missing=[
                    MissingField(
                        field="input",
                        reason=str(exc),
                        prompt=(
                            f"Automatic extraction couldn't complete this {tcfg.spec.label}"
                            f"{cut_off}. "
                            f"It still needs: {missing_str}. Paste a short summary or the key "
                            "details to help it, then press Enter — or Ctrl-C to cancel."
                        ),
                    )
                ],
            )
        except LLMError as exc:
            ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
            recorder.record(
                "extract",
                outcome="failed",
                attempt=attempt,
                ts_start=ts_start,
                ts_end=ts_end,
                error_class=type(exc).__name__,
            )
            raise

        # ── Lint ──────────────────────────────────────────────────────────────
        lint_ts = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        lint_result = _lint.lint(draft_obj, tcfg.spec)
        recorder.record(
            "lint",
            outcome="ok" if lint_result.ok else "retry",
            attempt=attempt,
            ts_start=lint_ts,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
        )

        if not lint_result.ok:
            last_linter_findings = lint_result.findings
            last_val_errors = []
            if attempt < max_attempts:
                continue
            _apply_attachments(draft_obj, attachments)
            return DraftResponse(
                status="needs_info",
                draft=draft_obj,
                missing=[
                    MissingField(
                        field=f.field,
                        reason=f"Linter rule violated: {f.rule}",
                        prompt=(
                            f"The extracted {f.field} has a quality problem ({f.rule}). "
                            "Please clarify or rephrase the input."
                        ),
                    )
                    for f in lint_result.findings
                ],
            )

        # ── Validate ──────────────────────────────────────────────────────────
        val_result = _val.validate(
            draft_obj,
            tcfg=tcfg,
            api_key=api_key,
            attempt=attempt,
            recorder=recorder,
        )

        if not val_result.ok:
            last_linter_findings = []
            last_val_errors = val_result.errors
            if attempt < max_attempts:
                continue
            _apply_attachments(draft_obj, attachments)
            return DraftResponse(
                status="needs_info",
                draft=draft_obj,
                missing=[
                    MissingField(
                        field=e.field,
                        reason=e.message,
                        prompt=e.suggestion or f"Please provide a valid {e.field}.",
                    )
                    for e in val_result.errors
                ],
                warnings=val_result.warnings,
            )

        # ── All checks passed ─────────────────────────────────────────────────
        _apply_attachments(draft_obj, attachments)
        return DraftResponse(status="ready", draft=draft_obj, warnings=val_result.warnings)

    # Should never reach here, but satisfies the type checker
    raise RuntimeError("Unreachable: retry loop exited without returning")


def submit(
    draft_obj: Draft,
    *,
    config: AgentConfig,
    recorder: TelemetryRecorder,
) -> SubmitResponseCreated | SubmitResponseAppended | SubmitResponseNoAction:
    """Create a work item in ADO with duplicate detection and novelty judgment.

    The type comes from the draft, not from config: MCP is stateless, so a
    submit call must be self-describing.

    Weak matches are surfaced in SubmitResponseCreated.weak_matches. Strong
    matches route through the novelty judge: append, no-action, or create on
    judge failure (DESIGN §9.3, §12).
    """
    tcfg = resolve_type(config, draft_obj.work_item_type)
    tcfg.spec.validate_extras(draft_obj.extras)
    recorder.set_work_item_type(tcfg.slug)

    pat = os.environ[config.azure_devops.pat_env_var]
    client = AdoClient(config.azure_devops.org_url, config.azure_devops.project, pat)

    embedding = make_embedding_provider(config.embedding)
    dup_result = find_duplicates(
        draft_obj.title,
        draft_obj.description,
        client=client,
        embedding=embedding,
        config=tcfg.duplicate_detection,
        area_path=tcfg.area_path,
        org_url=config.azure_devops.org_url,
        project=config.azure_devops.project,
        recorder=recorder,
        work_item_types=tcfg.search_types,
    )

    # The search may span types; appending never does. A Bug appended into a
    # PBI's discussion is buried under the wrong type, and dropping it as
    # "no new info" loses it outright — so only a match of the *same* type can
    # take over this submission. Everything else is reported after the create.
    same_type, cross_type = _partition_by_type(dup_result.strong_matches, tcfg.ado_name)

    if same_type:
        top = same_type[0]
        try:
            existing_items = asyncio.run(fetch_work_items(client, [top.id]))
            existing_item: dict[str, object] = existing_items[0] if existing_items else {}
            # Strip the <img> tags before judging: their alt text is the raw
            # file name, and the judge used to echo it into the comment.
            new_report: dict[str, object] = {
                "title": draft_obj.title,
                "description": _strip_img_tags(draft_obj.description),
            }
            api_key = os.environ[config.llm.api_key_env_var]

            ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
            adds_new_info, summary = judge_novelty(
                existing_item,
                new_report,
                llm_model=config.llm.novelty_judge_model,
                api_key=api_key,
                recorder=recorder,
            )
            ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")

            if adds_new_info and summary:
                comment = _build_append_comment(summary, draft_obj.attachments)
                asyncio.run(append_to_discussion(client, top.id, comment, draft_obj.attachments))
                recorder.record(
                    "append", outcome="ok", ts_start=ts_start, ts_end=ts_end, ado_status=200
                )
                return SubmitResponseAppended(
                    status="duplicate_appended",
                    work_item_id=top.id,
                    work_item_type=tcfg.slug,
                    url=top.url,
                    similarity=top.similarity,
                    comment_added=summary,
                    attachments_added=len(draft_obj.attachments),
                )
            else:
                recorder.record("no_action", outcome="ok", ts_start=ts_start, ts_end=ts_end)
                return SubmitResponseNoAction(
                    status="duplicate_no_new_info",
                    work_item_id=top.id,
                    work_item_type=tcfg.slug,
                    url=top.url,
                    similarity=top.similarity,
                    reason=f"Existing {tcfg.spec.label} already covers the new report.",
                )
        except LLMError as exc:
            logger.warning("Novelty judge failed (%s); falling through to create a new item.", exc)
            # Fall through to create below (DESIGN §12 graceful degradation)

    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    result = asyncio.run(create_work_item(client, draft_obj, tcfg.spec))
    ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    work_item_id = int(str(result["id"]))
    url = (
        f"{config.azure_devops.org_url}/{config.azure_devops.project}"
        f"/_workitems/edit/{work_item_id}"
    )
    recorder.record("create", outcome="ok", ts_start=ts_start, ts_end=ts_end, ado_status=200)

    weak_matches = [
        WeakMatch(
            id=c.id,
            title=c.title,
            similarity=c.similarity,
            url=c.url,
            work_item_type=c.work_item_type,
        )
        for c in dup_result.weak_matches
    ]
    linked = _link_cross_type_matches(client, work_item_id, cross_type, tcfg)
    return SubmitResponseCreated(
        status="created",
        work_item_id=work_item_id,
        work_item_type=tcfg.slug,
        url=url,
        title=draft_obj.title,
        weak_matches=weak_matches,
        cross_type_matches=[
            CrossTypeMatch(
                id=c.id,
                title=c.title,
                similarity=c.similarity,
                url=c.url,
                work_item_type=c.work_item_type,
                linked=linked,
            )
            for c in cross_type
        ],
    )


def _partition_by_type(
    candidates: list[SearchCandidate], ado_name: str
) -> tuple[list[SearchCandidate], list[SearchCandidate]]:
    """Split matches into (same ADO type, everything else).

    A candidate whose type ADO did not report counts as same-type, preserving
    the pre-Phase-6 behaviour for anything the search cannot classify.
    """
    same = [c for c in candidates if not c.work_item_type or c.work_item_type == ado_name]
    cross = [c for c in candidates if c.work_item_type and c.work_item_type != ado_name]
    return same, cross


def _link_cross_type_matches(
    client: AdoClient,
    work_item_id: int,
    cross_type: list[SearchCandidate],
    tcfg: ResolvedTypeConfig,
) -> bool:
    """Add a `related` link to each cross-type match, if configured to.

    Returns whether the links were actually written. A failure here is logged
    and swallowed: the item exists, and losing an advisory link is not worth
    turning a successful create into an error.
    """
    if not cross_type or not tcfg.duplicate_detection.link_cross_type_matches:
        return False
    try:
        asyncio.run(add_relations(client, work_item_id, [Relation(id=c.id) for c in cross_type]))
    except WorkItemAgentError as exc:
        logger.warning("Could not link cross-type match(es) to #%s: %s", work_item_id, exc)
        return False
    return True


# Floor similarity for standalone workitem_search.  Below this score the candidate is
# a WIQL keyword-coincidence (e.g. "patient" inside "SetPatientBarheight"), not a
# real semantic match.  0.3 sits between observed noise (0.18) and the weakest
# legitimate hit (0.62) seen in testing.
_SEARCH_MIN_SIMILARITY = 0.3


def search(
    query: str,
    *,
    config: AgentConfig,
    recorder: TelemetryRecorder,
    scope: str | None = None,
) -> SearchResponse:
    """Standalone duplicate search without creating a work item."""
    pat = os.environ[config.azure_devops.pat_env_var]
    client = AdoClient(config.azure_devops.org_url, config.azure_devops.project, pat)
    embedding = make_embedding_provider(config.embedding)

    area_path = scope or config.defaults.area_path
    # Read-only and cross-type by default: a standalone search is for a human
    # deciding whether to file at all, and hiding a near-identical Bug because
    # they happened to be thinking in PBIs is the wrong default.
    tcfg = resolve_type(config)

    # For standalone search, use _SEARCH_MIN_SIMILARITY (0.3) instead of the
    # 0.65 dup-detection threshold: captures borderline semantic matches while
    # filtering pure WIQL keyword-coincidence noise.
    search_dup_config = config.duplicate_detection.model_copy(
        update={"weak_match_threshold": _SEARCH_MIN_SIMILARITY}
    )

    dup_result = find_duplicates(
        query,
        "",
        client=client,
        embedding=embedding,
        config=search_dup_config,
        area_path=area_path,
        org_url=config.azure_devops.org_url,
        project=config.azure_devops.project,
        recorder=recorder,
        work_item_types=tcfg.search_types,
    )

    candidates = [*dup_result.strong_matches, *dup_result.weak_matches]
    candidates.sort(key=lambda c: -c.similarity)
    return SearchResponse(query=query, candidates=candidates)
