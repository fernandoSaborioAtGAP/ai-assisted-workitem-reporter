# Work order: tag the evidence directory with the work item ID

**Status: done.** Delivered as specified. `docs/DESIGN.md` §5.3.1 is the spec; this document is the
record of *why* the feature has the shape it has, and of the decisions that would otherwise be
re-litigated from scratch.

This is post-phase work — `IMPLEMENTATION.md` §6's phase plan closed with Phase 7, so this follows
the shape of `docs/PORT-attachment-append-fix.md` rather than inventing a "Phase 8".

---

## 1. Why

A run read an evidence directory, created a work item, and left the directory exactly as it found
it. Nothing on disk recorded which work item came out of which folder — the only trace was the
Markdown report under `results/`, which lives somewhere else entirely. After a batch of a dozen
folders the correlation was gone, and a re-run had no local signal that a folder had already been
reported.

The convention already existed by hand: issue folders in this project are named
`794654 - [Elekta-Mosaiq] Fix raw Clarion datetime serials …`. The tool now does it automatically.

## 2. The locked decisions

Taken with the user before implementation, and the part most worth reading in six months.

1. **Trigger on `created` and `appended` only.** Both consumed the evidence and both own an ID worth
   stamping on the folder. `no-op` (a duplicate with no new information) reports a pre-existing item
   the run did not write to; `--dry-run` and every failure leave the folder alone. A single-*file*
   input is never renamed — the extension is load-bearing to `input_parser._classify_file`, and
   mangling a filename the user typed on the command line is more surprising than helpful.
2. **Idempotent re-runs.** A name already beginning with `<digits> - ` is left alone when the ID
   matches, and has its prefix *replaced* when the ID differs. Prefixes never stack.
3. **On by default**, suppressed per run with `--no-rename` or globally with
   `[evidence].rename_on_success = false`. The flag can only ever *disable*, mirroring `--no-report`
   / `[report].enabled` — adding a `--rename` to re-enable against a `false` config would create an
   asymmetry with the report flag that invites the question of why the other one is missing.

## 3. Best effort, and why that is the overriding constraint

By the time the rename runs, the work item **already exists in Azure DevOps and cannot be
un-created**. So a folder rename may never change the outcome of the run:

- `evidence_dir.rename_for_work_item` returns a `RenameOutcome` on every path and never raises.
- The call site in `cli._process_one` wraps it in a bare `except Exception` anyway. That catch-all is
  deliberate and is the one place in this codebase where it is the right call: the helper handles
  every *anticipated* failure itself, and this exists so an unanticipated one — an encoding surprise
  on an exotic folder name, `rglob` tripping over a reparse point — still cannot destroy a
  successful create. It swallows rather than re-raising after logging; that is the intent.
- `WorkItemAgentError` is deliberately not used. The point is that this never becomes an error.
- One warning line goes to **stderr**, never through `logging`: `cli._setup_logging` attaches a
  `NullHandler` with `propagate = False` outside `--debug`, so anything logged would be invisible in
  a normal run. That is why the helper *returns* its reason instead of logging it.
- **No telemetry.** The only facts worth recording are a path and a folder name, both forbidden by
  the §11.2 privacy invariant, and a bare `stage="rename", outcome="ok"` would tell an operator
  nothing they could act on.

The worst case of any failure is therefore: *the work item was created, the folder kept its old
name, and stderr said why*.

## 4. Why the rename is safe only after `core.submit()`

This is the load-bearing safety argument, and it will rot silently if it is not written down. Four
call sites were verified:

- `input_parser.parse_input` materializes `sorted(path.rglob("*"))` up front and reads every text
  file eagerly with `read_text`. No handle survives the call.
- Images and binaries keep only their `Path`, and are read later at `core.py:186` →
  `ado/attachments.py` `file_path.read_bytes()`, which opens and closes.
- `core.submit()`'s create and append paths both work exclusively from `Draft.attachments` —
  `Attachment` objects carrying a name and an ADO blob URL, never a filesystem path.
- Nothing re-reads the directory afterwards.

Renaming **before** the upload loop would invalidate the pending `attachment_paths`, and
`core.py:202-210` *swallows* upload failures — so the run would report success while silently losing
its evidence. That is the failure mode this ordering exists to prevent. A rename before submit would
also have to be rolled back when the submit failed.

## 5. The naming algorithm

`evidence_dir.prefixed_dir_name` is pure and unit-tested without touching the filesystem.

```python
_ID_PREFIX_RE = re.compile(r"(?P<id>\d+) - (?P<rest>.+)")
```

Byte-exact to what the tool writes: digits, one ASCII space, U+002D, one ASCII space, a non-empty
remainder. No `\s*`, no en-dash. Three consequences, all deliberate:

- **`794654-name` and `794654 – name` are not prefixes.** They are hand-made names, so they get a
  fresh prefix rather than losing their leading text. Matching only our own format keeps the blast
  radius small.
- **`2024 - Q1 findings` *is* a prefix**, because it is genuinely indistinguishable from our output,
  and becomes `800001 - Q1 findings`. Accepted: `\d+` rather than `\d{5,}` is what guarantees
  idempotence for *any* ID width — narrowing it to spare 4-digit years would let prefixes stack on a
  project whose work item IDs are short. **The one-token hardening if this ever bites is `\d{5,}`**,
  and `test_a_year_prefixed_name_is_a_known_false_positive` pins the current behaviour so changing
  it is a visible decision. The original name stays recoverable from `path` in `--json` and from the
  persisted report.
- **Compared by value, not by string.** `int(match["id"]) == work_item_id`, so `0800001 - foo` with
  ID `800001` is left alone rather than canonicalised.

Trailing dots and spaces are stripped from the base before the prefix is applied. Not cosmetic:
Windows' `MoveFile` silently strips them from a rename *target*, so without doing it ourselves we
would land on a name we did not compute and fail to recognise it as ours on the next run. A
directory named `...` falls back to the bare ID.

## 6. Windows hazards, and the two that need no code

| Hazard | Disposition |
|---|---|
| **MAX_PATH (260)** | Real, and the worst of them: `MoveFileEx` validates only the source and target *directory* paths, not descendants. An over-long rename therefore "succeeds" while making the files inside unreachable to every tool that is not long-path aware. The helper measures the deepest existing descendant and refuses, with a note. Conservative on long-path-enabled systems, which is the right side to err on. |
| **Trailing dots / spaces** | Stripped by `prefixed_dir_name` — see §5. |
| **Collision** | Never clobber. `target.exists()` is checked explicitly, and `Path.exists()` is case-insensitive on Windows, so a target differing only in case is caught too. A case-only rename of the folder onto itself cannot arise: the only way the new name differs from the old is in the digits or by prefix presence, never by case alone, and the equality check short-circuits first. |
| **Locked directory / permission denied** | Explorer or a shell with the folder as its cwd, an open image viewer on a screenshot, an AV scan mid-flight → `ERROR_SHARING_VIOLATION` → `PermissionError`. Caught, reported, run still succeeds. |
| **Reserved device names** (`CON`, `NUL`, `COM1`…) | **No code needed.** Every name we produce begins with a digit followed by `" - "`, so its stem is never reserved — and a directory literally named `CON` cannot exist on Windows to be renamed in the first place. Noted here so nobody adds a check for it. |
| **Cross-device (`EXDEV`)** | **Impossible.** The target is always `dir_path.parent / new_name` — same directory, same volume. This is also why `shutil.move` is not used. |

## 7. `Path.rename`, not `os.replace`

`os.replace` silently clobbers wherever the OS permits, and plain `os.rename` on POSIX will silently
replace an empty target directory. Destroying an unrelated folder to satisfy a *cosmetic* rename is
not a trade anyone would take. The explicit `exists()` pre-check makes both platforms behave
identically and yields a readable message instead of an exception; `Path.rename` is then the atomic
backstop for the microsecond race between the check and the move, and that race lands in the
`except OSError`, where the worst case is a note.

This is the decision most likely to be "simplified" by a future reader. It should not be.

## 8. Surfaces

- **Result dict** gains `renamed_to` (absolute path, or `None`); `path` is left as the input *as
  given*. `path` answers "what was I asked to process?" — the value a caller correlates against its
  own input list — and `renamed_to` answers "where is it now?". Conflating them would make the JSON
  claim we were handed a path that did not exist at the time, and would needlessly change the
  `--json` failure payload too. The key is present on every result dict, including the failure
  template and the dry-run return, so no consumer needs `.get()`.
- **`_row_fields`** prefers `renamed_to`, so the terminal table and the persisted report both name
  the folder as it exists on disk *after* the run — the only version of the name that lets a reader
  go find it. `800001 - issue-a` still contains `issue-a`, so the pre-existing Source assertions keep
  testing what they were written to test.
- **The report filename** is still derived from the input name as given. A report should stay
  matchable to the invocation that produced it;
  `test_single_run_renames_and_keeps_the_report_named_for_the_input` fails loudly if anyone later
  derives it from `renamed_to` or mutates `args.input`.
- **Single-item `--json`** prints the raw `SubmitResponse`, which has no `renamed_to`. That
  asymmetry with batch `--json` is pre-existing (DESIGN §11); the rename is announced on stderr in
  both modes, so nothing is unobservable.

## 9. Unreachable by construction — no guards added

- **`--search`** dispatches before the report and batch branches, never calls `_process_one`, and
  never obtains a work item ID. Its read-only guarantee (DESIGN §5.2) holds by construction. No
  guard was added, because one would imply the possibility exists — but a future refactor that
  routes `--search` through `_process_one` inherits a new obligation.
- **MCP.** `workitem_submit(draft)` receives a dict; no evidence path exists at that point in the
  protocol. This is also why the rename lives in the CLI layer and not in `core`.
- **`--dry-run`** returns from `_process_one` before the submit, and every failure returns earlier
  still, so neither can reach the rename. Only `no-op` can, and the explicit
  `outcome in ("created", "appended")` tuple is what excludes it.

## 10. Decided against

- **Renaming single-file inputs** to `800001 - issue.md`. Out of scope by the user's framing, and a
  worse idea besides — see §2.1.
- **Teaching MCP about it.** See §9.
- **A `template` config key** (`"{id} - {name}"`). The `[evidence]` block leaves room for it without
  a migration if it is ever wanted; shipping it now would be a knob with one setting.
