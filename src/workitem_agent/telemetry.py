"""Per-invocation JSONL telemetry recorder.

See DESIGN §11.2 and IMPLEMENTATION §8.5.

Privacy invariant: record() never accepts extracted text, draft contents,
work item field values, or any string that could carry product information.
A leaked telemetry file must not be a confidentiality incident.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# USD per million tokens: {model: (input_price, output_price)}
# Prices as of 2026-05 — review on each Anthropic pricing change.
_COST_PER_MILLION: dict[str, tuple[float, float]] = {
    "claude-opus-4-7": (15.00, 75.00),
    "claude-sonnet-4-6": (3.00, 15.00),
}


def resolve_telemetry_path(config_path: str = "", enabled: bool = True) -> Path | None:
    """Return the JSONL path to write to, or None if telemetry is disabled.

    Priority: WORKITEM_AGENT_TELEMETRY_PATH env var (or the legacy
    PBI_AGENT_TELEMETRY_PATH) > config path > default.
    Empty string at any level means "use next fallback" (except env var disables
    when set to empty). Setting either to empty string disables telemetry.
    """
    if not enabled:
        return None

    env_val = os.environ.get("WORKITEM_AGENT_TELEMETRY_PATH")
    if env_val is None:
        env_val = os.environ.get("PBI_AGENT_TELEMETRY_PATH", "")
    if env_val == "":
        # Env var absent or explicitly empty — fall through to config
        pass
    else:
        return Path(env_val)

    if config_path:
        return Path(config_path)

    month = datetime.now(tz=UTC).strftime("%Y-%m")
    return Path.home() / ".local" / "state" / "workitem-agent" / "telemetry" / f"{month}.jsonl"


class TelemetryRecorder:
    """Records structured telemetry for one invocation.

    One JSON object per stage per attempt is appended to the configured JSONL file.
    Privacy invariant: never accepts extracted text, draft contents, or field values.
    """

    def __init__(self, invocation_id: str, path: Path | None) -> None:
        self._invocation_id = invocation_id
        self._path = path
        self._warned_models: set[str] = set()
        self._work_item_type: str | None = None

    def set_work_item_type(self, slug: str) -> None:
        """Stamp every subsequent record with the type this run is producing.

        Set once per invocation rather than passed to each record() call. The
        slug is structural, not content, so it respects the privacy invariant
        while answering "which types cost what".
        """
        self._work_item_type = slug

    def record(
        self,
        stage: str,
        *,
        outcome: str,
        attempt: int = 1,
        ts_start: str | None = None,
        ts_end: str | None = None,
        duration_ms: int | None = None,
        llm_model: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        embedding_count: int | None = None,
        embedding_model: str | None = None,
        ado_status: int | None = None,
        error_class: str | None = None,
    ) -> None:
        """Append one telemetry record for the given stage.

        All nullable fields are written as explicit null, not omitted.
        Privacy: no text-content fields accepted — stage, outcome, error_class
        are the only string values. Call sites must not embed work item text in these.
        """
        if self._path is None:
            return

        now = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        if ts_start is None:
            ts_start = now
        if ts_end is None:
            ts_end = now

        if duration_ms is None:
            duration_ms = int(
                (datetime.fromisoformat(ts_end) - datetime.fromisoformat(ts_start)).total_seconds()
                * 1000
            )

        usd_cost: float | None = None
        if llm_model is not None and tokens_in is not None and tokens_out is not None:
            usd_cost = self._compute_cost(llm_model, tokens_in, tokens_out)

        record: dict[str, object] = {
            "invocation_id": self._invocation_id,
            "work_item_type": self._work_item_type,
            "stage": stage,
            "ts_start": ts_start,
            "ts_end": ts_end,
            "duration_ms": duration_ms,
            "outcome": outcome,
            "attempt": attempt,
            "llm_model": llm_model,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "usd_cost": usd_cost,
            "embedding_count": embedding_count,
            "embedding_model": embedding_model,
            "ado_status": ado_status,
            "error_class": error_class,
        }

        self._append(record)

    def _compute_cost(self, model: str, tokens_in: int, tokens_out: int) -> float | None:
        prices = _COST_PER_MILLION.get(model)
        if prices is None:
            if model not in self._warned_models:
                logger.warning("No cost table entry for model %r; usd_cost will be null", model)
                self._warned_models.add(model)
            return None
        input_price, output_price = prices
        return (tokens_in * input_price + tokens_out * output_price) / 1_000_000

    def _append(self, record: dict[str, object]) -> None:
        assert self._path is not None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
