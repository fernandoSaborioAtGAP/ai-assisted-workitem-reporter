"""The three architecture invariants from CLAUDE.md, enforced.

These are the guardrails that keep per-type behaviour out of the pipeline. They
are cheap, they run every phase, and a failure here means the seam is wrong —
not that the test needs relaxing.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).parents[2] / "src" / "workitem_agent"
ENGINE = SRC / "engine"
WITYPES = SRC / "witypes"

ENGINE_MODULES = sorted(p for p in ENGINE.glob("*.py") if p.name != "__init__.py")
WITYPES_MODULES = sorted(WITYPES.rglob("*.py"))


# ── Invariant 1: engine/ must never name a work item type ─────────────────────

# Word-boundary patterns for the type names and their field vocabulary. `Bug` and
# `Feature` are matched case-sensitively as whole words so ordinary prose
# ("debugging", "feature flag") does not trip them.
_TYPE_NAME_PATTERNS = [
    re.compile(r"Product Backlog Item"),
    re.compile(r"\bPBI\b"),
    re.compile(r"\bpbi\b"),
    re.compile(r"\bBug\b"),
    re.compile(r"\bFeature\b"),
    re.compile(r"\brepro_steps\b"),
    re.compile(r"ReproSteps"),
    re.compile(r"AcceptanceCriteria"),
]


# Empty since Phase 3B: every engine module is type-blind. Kept as the documented
# place to park a module mid-refactor. Entries are strict xfails, so finishing the
# work turns the test green and forces the marker out rather than letting an
# exemption linger.
_NOT_YET_TYPE_BLIND: dict[str, str] = {}

_ENGINE_PARAMS = [
    pytest.param(
        module,
        id=module.name,
        marks=(
            [pytest.mark.xfail(strict=True, reason=_NOT_YET_TYPE_BLIND[module.name])]
            if module.name in _NOT_YET_TYPE_BLIND
            else []
        ),
    )
    for module in ENGINE_MODULES
]


@pytest.mark.parametrize("module", _ENGINE_PARAMS)
def test_engine_never_names_a_work_item_type(module: Path) -> None:
    """Per-type behaviour must arrive as a spec argument, never be hardcoded here."""
    text = module.read_text(encoding="utf-8")
    hits = [
        f"{module.name}:{text[: m.start()].count(chr(10)) + 1}: {m.group(0)!r}"
        for pattern in _TYPE_NAME_PATTERNS
        for m in pattern.finditer(text)
    ]
    assert not hits, "engine/ must stay type-blind; found:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize("module", ENGINE_MODULES, ids=lambda p: p.name)
def test_engine_does_not_import_witypes_data(module: Path) -> None:
    """engine/ may depend on the spec *vocabulary*, never on a concrete type's data."""
    tree = ast.parse(module.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not re.match(r"workitem_agent\.witypes\.(?!spec$)", node.module), (
                f"{module.name} imports {node.module}; only witypes.spec is allowed"
            )


# ── Invariant 2: witypes/ holds data, not behaviour ───────────────────────────


def test_witypes_contains_only_loaders_and_data() -> None:
    """Any new .py under witypes/ is a smell: types are data, not code."""
    assert {p.name for p in WITYPES_MODULES} == {"__init__.py", "spec.py"}


@pytest.mark.parametrize("module", WITYPES_MODULES, ids=lambda p: p.name)
def test_witypes_does_not_import_network_or_llm_libraries(module: Path) -> None:
    """Keeps the whole type layer unit-testable with no network and no mocks."""
    tree = ast.parse(module.read_text(encoding="utf-8"))
    banned = {"anthropic", "httpx", "openai", "voyageai"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names = {node.module.split(".")[0]} if node.module else set()
        else:
            continue
        offending = names & banned
        assert not offending, f"{module.name} imports {sorted(offending)}"


def test_importing_witypes_pulls_in_no_llm_or_http_library() -> None:
    """Import-time check, so a transitive dependency cannot sneak one in."""
    probe = (
        "import sys;"
        "import workitem_agent.witypes as w;"
        "w.load_spec('product_backlog_item');"
        "bad=[m for m in ('anthropic','httpx','openai','voyageai') if m in sys.modules];"
        "print(','.join(bad))"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(SRC.parents[1]),
    )
    assert out.stdout.strip() == "", f"witypes import pulled in: {out.stdout.strip()}"


def test_witypes_does_not_import_the_engine() -> None:
    """Dependency runs engine -> witypes.spec, never the other way, so there is no cycle."""
    for module in WITYPES_MODULES:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("workitem_agent.engine"), (
                    f"{module.name} imports {node.module}"
                )


# ── Invariant 3: adding a type touches witypes/<slug>/ and fixtures only ──────


def test_adding_a_type_needs_no_code_change() -> None:
    """A type is discovered from disk, so no registry list needs editing."""
    from workitem_agent.witypes import available_types

    on_disk = {
        p.name
        for p in WITYPES.iterdir()
        if p.is_dir() and p.name != "common" and (p / "spec.toml").is_file()
    }
    assert set(available_types()) == on_disk


def test_the_ado_layer_stays_free_of_the_type_registry() -> None:
    """ado/ speaks HTTP and JSON-patch; which type it is writing is the caller's business.

    (Phase 1's "nothing is wired yet" check retired here — Phase 2 deliberately
    wires config/cli/core to the registry.)
    """
    importers = []
    for module in sorted((SRC / "ado").glob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            # witypes.spec is vocabulary: a WorkItemTypeSpec annotation on a
            # parameter is the seam working as intended — the caller still chooses
            # the type. The registry itself (the witypes root, i.e. load_spec /
            # available_types) is what ado/ must never reach for.
            if (
                isinstance(node, ast.ImportFrom)
                and (node.module or "").startswith("workitem_agent.witypes")
                and node.module != "workitem_agent.witypes.spec"
            ):
                importers.append(f"{module.name} -> {node.module}")
    assert not importers, "ado/ must stay registry-free: " + ", ".join(importers)


def test_only_config_resolves_a_type() -> None:
    """resolve_type() is the single entry point, so precedence lives in one place.

    Stages receive a ResolvedTypeConfig; they must not re-resolve one themselves,
    which would let two call sites disagree about the effective settings.
    """
    callers = []
    for module in sorted(SRC.rglob("*.py")):
        if module.name in {"config.py", "__init__.py"}:
            continue
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "workitem_agent.witypes":
                names = {a.name for a in node.names}
                if "load_spec" in names:
                    callers.append(f"{module.name} imports load_spec")
    assert not callers, "load_spec belongs behind config.resolve_type: " + ", ".join(callers)
