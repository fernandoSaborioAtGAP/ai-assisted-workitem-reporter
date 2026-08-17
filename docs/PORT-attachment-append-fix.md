# Port: attach evidence when appending to a duplicate

**Status: done.** All five changes landed, plus two decisions taken beyond the work order:
`mcp_server.workitem_draft` gained a `preuploaded` argument rather than being left with the
round-trip gap (§3.4 left this open), and `novelty_judge.md` was made type-neutral while it was
being edited (§4's "adjacent nit"). The frozen prompt fixtures were re-captured as §4 directs —
recorded in `tests/fixtures/prompts/README.md` under "Deliberate supersedes".

The one thing **not** done: the live check that ADO's `System.History` sanitizer preserves an
inline `<img>` (§5, "Open question"). Everything else in §5 was verified. If a real append shows
the images stripped, the fallback is to render links instead — a one-line change in
`core._build_append_comment`.

Kept as the record of what the defects were and why the fix has the shape it does.

**Origin:** `ai-assisted-pbi-reporter` commit `138feac`, "Attach evidence to the PBI when
appending to a duplicate". This repo was forked from that one at `48f2805` — the commit
immediately *before* the fix — so nothing from it is here. It is the only unmerged divergence
between the two repos.

Parent repo on disk: `S:\Elekta-Mosaiq\Lab\Tools\AI Assisted PBI Reporter`

---

## 1. What went wrong

A user ran a batch of four evidence directories against the parent tool: two created new PBIs,
one appended to PBI #797216, and one failed as `needs_info`. Re-running that fourth directory on
its own also appended to #797216. Both appended discussion notes named their screenshots:

> New evidence screenshots (3. Report Navigator - Screenshot 2026-08-12 144256.png and
> 3. Report Navigator- Screenshot 2026-08-12 144459.png) document these issues.

None of those images was ever on #797216. Three defects combined to produce that.

**Defect 1 — the append path never links attachments.** Evidence files are uploaded to the ADO
attachment store during `draft()`, but on a strong duplicate match the only write is a
`System.History` patch. `draft.attachments` is read exclusively by the create path. The
uploaded blobs are therefore never referenced by any work item, and **ADO garbage-collects
unreferenced attachments** — so the note does not merely point at the wrong place, it decays
into pointing at nothing.

**Defect 2 — attachment file names leak into LLM prose.** `draft()` injects
`[Image attached: <name>]` markers into the extractor input and appends
`<img … alt="<name>" />` to the description. That description is handed verbatim to the novelty
judge, which reasonably treats "new screenshots" as a novel fact and writes the file names into
the comment.

**Defect 3 — evidence is dropped after a `needs_info` round-trip.** Attachments upload on the
first `draft()` pass only. A second pass produces a fresh `Draft` with an empty attachment list,
so any report that needed clarification loses its evidence on *both* the create and append
paths. In the original incident one of the four directories failed as `needs_info`, so this
fired in the same run.

### Why this is worse here than in the parent

`witypes/bug/spec.toml` defines a non-extracted `bug_body` field that composes `description`
into `Microsoft.VSTS.TCM.ReproSteps`, because this project's Bug form has no Description
control. Its own comment says so:

```toml
# `description` brings its own <h3>In plain terms</h3>, and by this point has the
# evidence screenshots appended to it, so it needs no heading here.
```

So on a Bug, any file name the LLM wrote into the narrative lands in **the field a human
actually reads**. In the parent, `System.Description` was at least the only casualty.

---

## 2. Confirmed present in this repo

I verified each of these directly. Re-confirm the anchors before editing — this repo moves fast
and line numbers drift.

| Defect | Where |
|---|---|
| 1 — append links nothing | `src/workitem_agent/ado/workitems.py:164-171` — `append_to_discussion` emits a single `System.History` op and takes no attachments. `draft.attachments` is consumed only by `create_work_item` (`workitems.py:119-130`). |
| 2 — names leak | `src/workitem_agent/core.py:393-396` passes `draft_obj.description` into `judge_novelty`; the `<img … alt="<name>" />` markup is put there by `_apply_attachments` (`core.py:52-67`) and the `[Image attached: …]` markers by the upload loop (`core.py:145-162`). |
| 2 — nothing constrains it | A case-insensitive grep for `attach\|screenshot\|image` across every `.md` under `src/` returns **zero matches**. No prompt says anything about attachments. |
| 3 — round-trip loss | `src/workitem_agent/cli.py:639-654` — `attachment_paths=pending_attachments if first_pass else None`, with no carry-forward. `src/workitem_agent/mcp_server.py:94-103` has the same gap. |

**The encouraging part:** there is no per-type create or append path. `create_work_item` is
spec-driven and serves all three types; `append_to_discussion` is type-agnostic. The fix lands
**once** in each of `models.py`, `ado/workitems.py`, `core.py`, `cli.py`, and one prompt file.
Do not build a per-type branch — see §4.

---

## 3. The fix

Five changes. The parent's implementation is quoted as reference, not as a patch to apply — see
§8 for reading the original commit directly.

### 3.1 `src/workitem_agent/models.py` — give attachments an identity

`Draft.attachments` is `list[str]` (bare ADO URLs, line 100). A URL alone cannot tell the append
path whether to render an inline image or a link, nor what to call the file. Add:

```python
class Attachment(BaseModel):
    name: str
    url: str
    is_image: bool = False

    @classmethod
    def from_url(cls, url: str) -> Attachment:
        """Recover an Attachment from a bare ADO attachment URL."""
        query = urllib.parse.urlparse(url).query
        name = (urllib.parse.parse_qs(query).get("fileName") or [""])[0]
        if not name:
            name = urllib.parse.unquote(url.rsplit("/", 1)[-1].split("?", 1)[0])
        suffix = ("." + name.rsplit(".", 1)[-1]).lower() if "." in name else ""
        return cls(name=name, url=url, is_image=suffix in _IMAGE_EXTS)
```

`_IMAGE_EXTS` comes from `workitem_agent.input_parser`, which imports nothing from the package,
so there is no cycle. `field_validator` is already imported in `models.py`; `urllib.parse` is
not, so add it.

Change `Draft.attachments` to `list[Attachment]` and add a coercing validator so drafts
serialized in the old shape still load:

```python
@field_validator("attachments", mode="before")
@classmethod
def _coerce_attachments(cls, value: object) -> object:
    if isinstance(value, list):
        return [Attachment.from_url(v) if isinstance(v, str) else v for v in value]
    return value
```

Three things about `Draft` in this repo that the parent did not have:

- `model_config = ConfigDict(extra="forbid")` with a `_absorb_unknown_keys`
  `model_validator(mode="before")` at line 103. It keys off `known = set(cls.model_fields)`, and
  `attachments` is a declared field, so it is never absorbed into `extras`. The field validator
  runs after it regardless.
- `attachments` is deliberately excluded from `_UNIVERSAL_VALUE_FIELDS` (line 72-77), so
  `Draft.get()` never sees it and the spec/shaper machinery is untouched by this shape change.
  Good — keep it that way.
- `SubmitResponseAppended` inherits `_WorkItemRef` (line 197), not `BaseModel`. Add
  `attachments_added: int = 0` to the subclass so the CLI can report the count.

### 3.2 `src/workitem_agent/ado/workitems.py` — link the evidence on append

Extract the `AttachedFile` op currently inlined at `workitems.py:119-130`:

```python
def _attached_file_op(url: str) -> dict[str, object]:
    """Patch op linking an already-uploaded attachment to a work item."""
    return {
        "op": "add",
        "path": "/relations/-",
        "value": {"rel": "AttachedFile", "url": url, "attributes": {"comment": ""}},
    }
```

Use it in `create_work_item` (`for att in draft.attachments: patch_doc.append(_attached_file_op(att.url))`)
and give `append_to_discussion` an attachments parameter that appends the same ops to the
**same** PATCH, so the comment and its evidence land in one work-item revision:

```python
async def append_to_discussion(
    client: AdoClient,
    work_item_id: int,
    comment: str,
    attachments: list[Attachment] | None = None,
) -> None:
    patch_doc: list[dict[str, object]] = [
        {"op": "add", "path": "/fields/System.History", "value": comment}
    ]
    for att in attachments or []:
        patch_doc.append(_attached_file_op(att.url))
    await client.patch(f"_apis/wit/workitems/{work_item_id}", patch_doc)
```

`add_relations` (`workitems.py:138-161`) is the existing precedent in this file for a
post-create PATCH built from `/relations/-` ops; the shape matches.

### 3.3 `src/workitem_agent/core.py` — build the comment, stop feeding the judge file names

Replace the three-argument `_apply_attachments` with an `Attachment`-based version and add two
helpers:

```python
def _img_tags(attachments: list[Attachment]) -> str:
    return "\n".join(f'<img src="{a.url}" alt="{a.name}" />' for a in attachments if a.is_image)


_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)


def _strip_img_tags(description: str) -> str:
    """The alt text is the raw file name — noise to a text model, and exactly
    what we do not want echoed back into prose."""
    return _IMG_TAG_RE.sub("", description).strip()


def _build_append_comment(summary: str, attachments: list[Attachment]) -> str:
    """System.History body: the judge's prose plus the new evidence."""
    parts = [f"<p>{html.escape(summary)}</p>"]
    img_html = _img_tags(attachments)
    if img_html:
        parts.append(img_html)
    parts.extend(
        f'<p><a href="{a.url}">{html.escape(a.name)}</a></p>'
        for a in attachments
        if not a.is_image
    )
    return "\n".join(parts)
```

Add a `preuploaded: list[Attachment] | None = None` kwarg to `draft()`; when set, skip the
upload block and seed the attachment list from it. The upload loop accumulates `Attachment`
objects instead of the parallel `image_attachments` / `all_attachment_urls` lists.

In the append branch — here it sits inside `if same_type:` after `_partition_by_type`
(`core.py:386-421`), which the parent did not have — make two edits:

```python
new_report: dict[str, object] = {
    "title": draft_obj.title,
    "description": _strip_img_tags(draft_obj.description),   # was: draft_obj.description
}
...
comment = _build_append_comment(summary, draft_obj.attachments)
asyncio.run(append_to_discussion(client, top.id, comment, draft_obj.attachments))
```

Keep `comment_added=summary` — the **plain** prose, not the HTML — so the terminal line and the
Markdown run report stay readable. Set `attachments_added=len(draft_obj.attachments)`.

Note `_strip_img_tags` is applied to what the judge is *given*, never to the stored
`description`. The stored description must keep its `<img>` tags: that is how the screenshots
reach a Bug reader through `bug_body` → `ReproSteps`.

### 3.4 `src/workitem_agent/cli.py` — carry attachments across `needs_info`

In `_process_one` (`cli.py:639-654`), hold the uploaded attachments and hand them back:

```python
uploaded: list[Attachment] = []
first_pass = True

while True:
    try:
        draft_response = core.draft(
            accumulated_text,
            attachment_paths=pending_attachments if first_pass else None,
            preuploaded=None if first_pass else uploaded,
            ...
        )
    ...
    finally:
        first_pass = False

    if draft_response.draft is not None and draft_response.draft.attachments:
        uploaded = list(draft_response.draft.attachments)
```

In `_print_submit_result`, the appended branch (`cli.py:257-260`) should report the count:

```python
n_attached = resp.get("attachments_added", 0)
if n_attached:
    print(f"  Evidence attached: {n_attached} file(s)")
```

`mcp_server.py:94-103` has the same round-trip gap, but its surface is single-shot rather than a
loop — decide whether it warrants the same treatment rather than assuming it does.

### 3.5 Prompts — two files

**`src/workitem_agent/witypes/common/prompts/field_description.md`** — insert between the
*Primary narrative* and *Supporting evidence* bullets. This repo decomposed the parent's
duplicated `extract.md` / `extract_retry.md` into a shared shell plus field partials, and
neither `bug/` nor `feature/` overrides `field_description.md` — so this **one** edit covers all
three types and both the initial and retry prompts. Verbatim from `138feac`:

```markdown
- **Attachments** — the input may contain `[Image attached: <name>]` or `[Attachment: <name>](<url>)` markers. Refer to what they show in generic terms ("a screenshot of the Report Navigator shows the overlapping label"), and **never write the file name, the URL, or an image/link tag** — the system embeds the images itself after extraction. Do not add a "Screenshots" or "Evidence" section listing them.
```

**`src/workitem_agent/prompts/novelty_judge.md`** — append to the `## Rules` list. Verbatim:

```markdown
- Never write a file name, path, or URL in `new_info_summary`. New screenshots or logs still count toward `adds_new_info`, but describe what they show ("a screenshot shows the label overlapping the button"), not what they are called — the files themselves are attached alongside this summary.
```

Note the intent: new evidence must still count toward `adds_new_info`. Only its *naming*
changes. A report whose novelty is purely visual should still append — and now it carries the
images.

---

## 4. Traps specific to this repo

**The prompt parity gate will fail, and that is correct.**
`tests/unit/test_prompt_composition.py:69` asserts

```python
assert _compose("product_backlog_item") == _frozen("frozen_extract.md")
```

— strict equality against `tests/fixtures/prompts/frozen_extract.md`, a capture of the parent's
**pre-fix** prompt. Adding a bullet breaks it. (Line 72, the retry variant, is a subset check —
"keeps every frozen instruction" — and will still pass.)

`tests/fixtures/prompts/README.md` says: *"Do not edit them to make a test pass — a diff here
means the composed prompt drifted, which is the thing the fixture exists to catch."* Respect
that. The right resolution is not to weaken the assertion but to **re-capture the fixtures from
the parent's post-fix `extract.md` / `extract_retry.md`** (at `138feac`), so the oracle keeps
meaning "we still match the parent" and the two repos converge again. Record it in the commit
message as a deliberate supersede of the baseline, and update the fixture README's provenance
table. Note its current header says `@ v1.1.1` while the body predates the Attachments bullet —
the version label is unreliable, so go by content.

**Do not trust `novelty_judge.md`'s version number.** It currently reads `version: 1.0.2` —
coincidentally the same number the parent's *fixed* file carries — but the body is pre-fix and
lacks the rule. Diff the content, not the header. (Adjacent nit, fix it or not: line 9 still
says "an existing Product Backlog Item (PBI)" although this tool now files Bugs and Features.
The judge prompt is the one prompt that never got the type treatment — it still lives in the
legacy top-level `prompts/` dir, loaded via `prompts.load_prompt` rather than
`witypes.resolve_prompt`.)

**The golden parity gate should survive, but verify.**
`tests/unit/test_parity_baseline.py:134` builds its draft with a bare URL string:

```python
attachments=["https://dev.azure.com/test/_apis/wit/attachments/abc"],
```

and the golden's last op expects that exact URL in an `AttachedFile` relation. The coercing
validator keeps this green because only `.url` reaches the patch — but that URL has no
`fileName` query param, so `from_url` falls back to the basename `"abc"` with `is_image=False`.
Harmless here; confirm rather than assume. That file's docstring is emphatic: *"A failure here
is a behaviour regression, not a stale fixture."*

**Architecture invariants** (`tests/unit/test_architecture_invariants.py`, and CLAUDE.md):
`src/workitem_agent/engine/` may never name a work item type. `core.py` and `ado/workitems.py`
are *not* under `engine/`, so the new helpers are safe where this document puts them — but do
not drift them into `engine/`, and do not branch on Bug vs PBI when building the comment body.
`ado/*.py` importing `Attachment` from `models` is fine; `workitems.py` already imports `Draft`.

**Renames from the parent**, if you read the original commit: `pbi_agent` → `workitem_agent`,
`create_pbi` → `create_work_item(client, draft, spec)`, `PbiAgentError` → `WorkItemAgentError`,
`pbi_id` → `work_item_id` on responses, and the top-level `novelty_judge.py` / `extractor.py` /
`linter.py` / `validator.py` / `dup_detector.py` all now live under `engine/`.

---

## 5. Verification

```
uv run pytest
uv run ruff check
uv run ruff format --check src tests
uv run mypy src
```

Most likely to fail, in order: `test_prompt_composition.py` (expected — see §4),
`test_parity_baseline.py`, `test_architecture_invariants.py`.

**Tests to add.** There is no `tests/unit/test_attachments.py` in this repo, and attachment
upload, the `AttachedFile` relation on create, and the append patch body have **zero** direct
coverage. Build every `Draft` / `AgentConfig` through the `make_draft` / `make_config` /
`make_tcfg` factories in `tests/conftest.py` — that is a stated convention here, precisely so
model reshaping stays a one-file change. Cover:

- append with attachments → the single PATCH body carries the `System.History` op **and** one
  `AttachedFile` op per attachment, and the history value contains `<img src=` for each image
- append with no attachments → history-only, no regression
- the judge receives a description with no `<img>` and no file name
- `create_work_item` still emits `AttachedFile` (untested today)
- `Draft.attachments` back-compat: a bare URL list deserializes, name recovered from `fileName`
- `preuploaded` skips upload and still applies the `<img>` tags
- `_strip_img_tags` removes tags and leaves surrounding HTML intact

Follow the existing style in `tests/integration/test_phase6_novelty.py` (respx-mocked PATCH,
`judge_novelty` patched) — it currently asserts only status/id/similarity/comment and never
inspects the patch body.

**End-to-end.** Dry-run a real evidence directory and confirm the description prose no longer
names any `.png`:

```
uv run workitem-report --dry-run --no-report --json "<path to an evidence dir>"
uv run workitem-report --dry-run --no-report --json --type bug "<path to an evidence dir>"
```

Do the Bug run as well as the PBI one — `bug_body` composition is this repo's own path and the
field a reader sees. In the parent, the equivalent run produced *"A screenshot of the Report
Navigator shows the overlapping label at the bottom of the screen"* with the only `.png` strings
left inside the `<img>` tags.

**Open question inherited from the parent:** whether ADO's `System.History` sanitizer preserves
an inline `<img>`. It is how pasted screenshots render in the Discussion, so it should, but it
was never confirmed against a live instance. If it strips them, the attachments still land in
the Attachments tab and the fallback is to render links — a one-line change in
`_build_append_comment`. Verify on a scratch work item before declaring done.

---

## 6. Docs to update

`docs/DESIGN.md`, all still at pre-fix text:

- **§10.6 Append-to-Discussion body** (~line 1014) — currently a single history op. Show the
  combined `System.History` + `AttachedFile` relations patch, and note that `comment_added`
  returns the plain summary rather than the HTML.
- **§8.2 draft contract** (~line 681) — currently `"attachments": ["path1.png", "path2.txt"]`,
  which was already wrong (they are ADO URLs, not local paths). Replace with the
  `{name, url, is_image}` object shape and say a bare URL list is still accepted on input.
- **§9.3** (~line 836) — note that the appended comment carries the new evidence, and why.
- **§10.5** (~line 952) — the `AttachedFile` bullet, if the op description needs adjusting.
- **Scope exclusions** (~line 56) — still reads "No editing of existing PBIs beyond appending to
  the Discussion section"; widen it to include linking the new report's attachments (and note it
  says *PBIs* in a tool that now files three types).

---

## 7. Commit ritual

Per CLAUDE.md, before every commit:

1. `python scripts/bump_patch.py`
2. `python scripts/bump_prompts.py`
3. Stage every file either script reports as `  updated: <path>`.

Minor and major bumps are manual only. `bump_prompts.py` here scans
`PROMPT_ROOTS = [prompts/, witypes/]` recursively, so both edited prompt files are picked up
automatically. The frozen fixtures live outside `src/` specifically so they are *not*
version-stamped — re-capturing them is a manual edit, and should be called out in the commit
message.

---

## 8. Reading the original

Both repos share full git history — same root commits — so rather than working from the
snippets above you can read the real commit:

```
git remote add pbi "S:/Elekta-Mosaiq/Lab/Tools/AI Assisted PBI Reporter"
git fetch pbi
git show 138feac
```

Do **not** cherry-pick it. `models.py`, `core.py`, `cli.py`, `config.py` and `ado/workitems.py`
were all heavily restructured after the fork; every one of them would conflict. Read it for
intent and reference, then write the equivalent against this repo's shapes.
