"""Attachment handling across the draft → submit pipeline.

Covers the ``Attachment`` model and its legacy-URL coercion, the <img> helpers
in ``core``, the append-comment body, and ``core.draft()``'s ``preuploaded``
hand-back. Before this file, attachment upload and the ``AttachedFile`` relation
had no direct coverage at all. See DESIGN §8.2, §9.3, §10.6, §10.7.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from tests.conftest import make_config, make_draft
from workitem_agent import core
from workitem_agent.models import (
    Attachment,
    Draft,
    LinterResult,
    ValidationResult,
)
from workitem_agent.telemetry import TelemetryRecorder

ORG = "https://dev.azure.com/test"
PNG_URL = f"{ORG}/_apis/wit/attachments/abc-123?fileName=shot%201.png"
TXT_URL = f"{ORG}/_apis/wit/attachments/def-456?fileName=trace.txt"


def _recorder() -> TelemetryRecorder:
    return TelemetryRecorder("test", None)


# ── Attachment model ──────────────────────────────────────────────────────────


def test_attachment_from_url_recovers_name_and_image_flag() -> None:
    att = Attachment.from_url(PNG_URL)
    assert att.name == "shot 1.png"
    assert att.url == PNG_URL
    assert att.is_image is True


def test_attachment_from_url_non_image() -> None:
    assert Attachment.from_url(TXT_URL).is_image is False


def test_attachment_from_url_without_filename_param() -> None:
    """Falls back to the last URL segment when there is no fileName query."""
    att = Attachment.from_url(f"{ORG}/_apis/wit/attachments/report%20one.gif")
    assert att.name == "report one.gif"
    assert att.is_image is True


def test_attachment_from_url_with_no_extension() -> None:
    """A URL with neither fileName nor a suffix must not be taken for an image."""
    att = Attachment.from_url(f"{ORG}/_apis/wit/attachments/abc")
    assert att.name == "abc"
    assert att.is_image is False


def test_draft_coerces_legacy_url_list() -> None:
    """A draft serialized before Attachment existed carried bare URLs."""
    coerced = Draft.model_validate({**make_draft().model_dump(), "attachments": [PNG_URL, TXT_URL]})
    assert [a.name for a in coerced.attachments] == ["shot 1.png", "trace.txt"]
    assert [a.is_image for a in coerced.attachments] == [True, False]


def test_draft_accepts_attachment_objects() -> None:
    att = Attachment(name="shot.png", url=PNG_URL, is_image=True)
    coerced = Draft.model_validate({**make_draft().model_dump(), "attachments": [att]})
    assert coerced.attachments == [att]


def test_draft_round_trips_through_model_dump() -> None:
    """MCP submit dumps a draft and re-validates it; the object shape must survive."""
    draft_obj = make_draft(attachments=[Attachment(name="shot.png", url=PNG_URL, is_image=True)])
    assert Draft.model_validate(draft_obj.model_dump()).attachments == draft_obj.attachments


def test_attachments_never_land_in_extras() -> None:
    """``attachments`` is a declared field, so ``_absorb_unknown_keys`` leaves it alone."""
    draft_obj = make_draft(attachments=[PNG_URL])
    assert "attachments" not in draft_obj.extras
    assert draft_obj.get("attachments") is None


# ── <img> helpers ─────────────────────────────────────────────────────────────


def test_img_tags_only_renders_images() -> None:
    tags = core._img_tags(
        [
            Attachment(name="shot.png", url=PNG_URL, is_image=True),
            Attachment(name="trace.txt", url=TXT_URL, is_image=False),
        ]
    )
    assert tags == f'<img src="{PNG_URL}" alt="shot.png" />'


def test_strip_img_tags_leaves_surrounding_html() -> None:
    stripped = core._strip_img_tags(
        f'<p>Before.</p>\n<img src="{PNG_URL}" alt="shot.png" />\n<p>After.</p>'
    )
    assert "<img" not in stripped
    assert "<p>Before.</p>" in stripped
    assert "<p>After.</p>" in stripped


def test_strip_img_tags_removes_filename_from_alt() -> None:
    """The alt text is the file name — the thing we do not want the judge to see."""
    assert "shot.png" not in core._strip_img_tags(f'<img src="{PNG_URL}" alt="shot.png">')


# ── Append comment body ───────────────────────────────────────────────────────


def test_build_append_comment_embeds_images_and_links_others() -> None:
    comment = core._build_append_comment(
        "The label overlaps the button.",
        [
            Attachment(name="shot.png", url=PNG_URL, is_image=True),
            Attachment(name="trace.txt", url=TXT_URL, is_image=False),
        ],
    )
    assert "<p>The label overlaps the button.</p>" in comment
    assert f'<img src="{PNG_URL}"' in comment
    assert f'<a href="{TXT_URL}">trace.txt</a>' in comment


def test_build_append_comment_escapes_summary() -> None:
    comment = core._build_append_comment("Fails when a < b & c > d", [])
    assert "&lt; b &amp; c &gt;" in comment


def test_build_append_comment_without_attachments_is_prose_only() -> None:
    assert core._build_append_comment("Just prose.", []) == "<p>Just prose.</p>"


# ── core.draft() attachment plumbing ──────────────────────────────────────────


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ADO_PAT", "fake-pat")


def _draft_with(
    *,
    attachment_paths: list[Path] | None = None,
    preuploaded: list[Attachment] | None = None,
) -> Draft:
    with (
        patch.object(core._ext, "extract", return_value=(make_draft(), 10, 20)),
        patch.object(core._lint, "lint", return_value=LinterResult(ok=True)),
        patch.object(core._val, "validate", return_value=ValidationResult(ok=True)),
    ):
        resp = core.draft(
            [],
            attachment_paths=attachment_paths,
            preuploaded=preuploaded,
            config=make_config(),
            recorder=_recorder(),
        )
    assert resp.status == "ready"
    assert resp.draft is not None
    return resp.draft


def test_upload_populates_attachments_and_embeds_images(tmp_path: Path) -> None:
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG")
    pdf = tmp_path / "notes.pdf"
    pdf.write_bytes(b"%PDF")

    with patch.object(core, "upload_attachment", side_effect=[PNG_URL, TXT_URL]):
        draft_obj = _draft_with(attachment_paths=[png, pdf])

    assert [(a.name, a.is_image) for a in draft_obj.attachments] == [
        ("shot.png", True),
        ("notes.pdf", False),
    ]
    assert f'<img src="{PNG_URL}" alt="shot.png" />' in draft_obj.description
    # Non-images are attached but not embedded in the narrative.
    assert TXT_URL not in draft_obj.description


def test_preuploaded_survives_without_re_uploading() -> None:
    """A needs_info round-trip hands attachments back instead of re-uploading."""
    carried = [Attachment(name="shot.png", url=PNG_URL, is_image=True)]

    with patch.object(core, "upload_attachment") as mock_upload:
        draft_obj = _draft_with(preuploaded=carried)

    mock_upload.assert_not_called()
    assert draft_obj.attachments == carried
    assert f'<img src="{PNG_URL}" alt="shot.png" />' in draft_obj.description


def test_failed_upload_leaves_attachment_off_the_draft(tmp_path: Path) -> None:
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG")

    with patch.object(core, "upload_attachment", side_effect=RuntimeError("boom")):
        draft_obj = _draft_with(attachment_paths=[png])

    assert draft_obj.attachments == []
    assert "<img" not in draft_obj.description
