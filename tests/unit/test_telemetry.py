"""Unit tests for TelemetryRecorder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workitem_agent.telemetry import TelemetryRecorder, resolve_telemetry_path


def test_record_writes_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record("check", outcome="ok", ado_status=200)

    lines = path.read_text().strip().splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["invocation_id"] == "inv-1"
    assert data["stage"] == "check"
    assert data["outcome"] == "ok"
    assert data["ado_status"] == 200


def test_null_fields_explicit(tmp_path: Path) -> None:
    path = tmp_path / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record("check", outcome="ok")

    data = json.loads(path.read_text().strip())
    # All optional fields must be present as null, not absent
    for field in (
        "llm_model",
        "tokens_in",
        "tokens_out",
        "usd_cost",
        "embedding_count",
        "embedding_model",
        "ado_status",
        "error_class",
    ):
        assert field in data, f"field {field!r} missing from record"
        assert data[field] is None, f"field {field!r} should be null"


def test_multiple_records_appended(tmp_path: Path) -> None:
    path = tmp_path / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record("check", outcome="ok")
    rec.record("extract", outcome="ok", llm_model="claude-opus-4-7", tokens_in=100, tokens_out=50)

    lines = path.read_text().strip().splitlines()
    assert len(lines) == 2


def test_disabled_is_noop(tmp_path: Path) -> None:
    rec = TelemetryRecorder("inv-1", None)
    rec.record("check", outcome="ok")
    # Nothing should be written anywhere — no exception either


def test_cost_computed_for_known_model(tmp_path: Path) -> None:
    path = tmp_path / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record(
        "extract",
        outcome="ok",
        llm_model="claude-sonnet-4-6",
        tokens_in=1_000_000,
        tokens_out=1_000_000,
    )

    data = json.loads(path.read_text().strip())
    # 1M input @ $3 + 1M output @ $15 = $18
    assert data["usd_cost"] == pytest.approx(18.0)


def test_cost_null_for_unknown_model(tmp_path: Path) -> None:
    path = tmp_path / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record("extract", outcome="ok", llm_model="unknown-model-x", tokens_in=100, tokens_out=50)

    data = json.loads(path.read_text().strip())
    assert data["usd_cost"] is None


def test_parent_dir_created(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "deep" / "tel.jsonl"
    rec = TelemetryRecorder("inv-1", path)
    rec.record("check", outcome="ok")
    assert path.exists()


def test_resolve_path_default_contains_month(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PBI_AGENT_TELEMETRY_PATH", raising=False)
    path = resolve_telemetry_path(config_path="", enabled=True)
    assert path is not None
    import re

    assert re.search(r"\d{4}-\d{2}\.jsonl$", str(path))


def test_resolve_path_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PBI_AGENT_TELEMETRY_PATH", raising=False)
    assert resolve_telemetry_path(enabled=False) is None


def test_resolve_path_env_var(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    custom = str(tmp_path / "custom.jsonl")
    monkeypatch.setenv("PBI_AGENT_TELEMETRY_PATH", custom)
    path = resolve_telemetry_path(enabled=True)
    assert path == Path(custom)


def test_resolve_path_config_fallback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PBI_AGENT_TELEMETRY_PATH", raising=False)
    custom = str(tmp_path / "from_config.jsonl")
    path = resolve_telemetry_path(config_path=custom, enabled=True)
    assert path == Path(custom)
