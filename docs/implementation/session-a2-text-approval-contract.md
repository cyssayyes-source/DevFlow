# A2 Text-Write Approval Contract Integration

Stable update: isolated commit `f71a24d` supersedes the candidate/open-defect
status below. The bug-fix chat delivered the original generic patch alias
compatibility repair and observation-test calibration. All 9 affected actual
text Gateway cases passed after repair (114.383s); historical patch regressions,
12 Human cases, production patch/process checks, catalogs, 161 contracts and
strict typing passed. Main production and public API selection remain pending
the explicit A1 consumers below. No paid/model/SDK matrix or normal desktop
named-tool activation is claimed.

## Current Candidate (Supersedes The Historical Proposal Below)

The user explicitly asked A2 to change the internal parameter validator.
The isolated candidate removes the six-tool lookup from the executable-call
path of `HumanWaitService.stage_approval`. New `ApprovalArguments.prepare/recheck`
binds the durable call, graph identity/epoch/worker, exact ToolRef, fixed Run
catalog membership/owner, original argument artifact/bytes, source and input
basis to the registered input schema. File/catalog reads and schema validation
happen before the business write transaction. Committed call/config/definition,
source and current availability/revision are checked again in that transaction.
Original receipt lookup precedes current availability checks, preserving exact
replay after revocation. Historical review-only Runs with no executable tools
retain the explicit legacy argument-validation path. A new named tool without
its durable original call is rejected.

Published API files are kept immutable. The candidate adds an `approval-v2`
component schema/baseline with `ApprovalReview`, `Approval`, `ApprovalResponse`.
Human and PatchJournal use it internally. Bounded generic identity/version
replaces the name enum; required/closed fields, classified display, permissions,
hashes and decision/timestamp invariants remain. Existing v1/v2 public readers
still retain their historical six-name shape. No migration checker is disabled.

New construction: `NativeTextPatchCatalog.install(created_at=...)` returns
initially-disabled `native.write_file@1`/`native.edit_file@1` in `.bindings`,
`.tools`, `.snapshot`. Pass a primary `binding=` and `additional_bindings=` to
the existing PatchJournal, then the same Gateway's `patch=`. T's original
TextWritePreflight supplies PreparedPatch; there is no new engine or journal.
Internal SQL operation stays `apply_patch`, with fixed `patch_operation` and
`patch_profile=exact-text-images-v1`; original arguments/ToolRef remain unchanged.
Manifest provenance includes the effective edit match count (default one).

A1 integration still needs two precise points before desktop exposure:

- `tool_cycle.py:_approval` consumes
  `PatchJournal.approval_details(original_request) -> (operation, tuple(paths))`
  for named review and exact permission paths, preserving original display/hash.
- A versioned public interface must consume the new component in `getRun` and
  approval responses; current published RunSnapshot/OpenAPI/readers are not
  silently changed by an internal schema. Do not activate named tools before
  producer, snapshot and response readers agree. Separate owner catalogs are
  not implicitly combined. Source-bound versions become read7/patch5/process4/
  observation2, with historical definitions retained and no old-Run switch.

Actual named writes, edit/BOM/CRLF/images, unconsumed refusal, dirty file and
post-write unknown/no-replay passed via real SQLite/native confirmation/Windows.
Twelve old Human cases passed. Contract check passed 161 cases, 29 schemas and
8 baselines against `cd4a0ea`; strict mypy passed five changed runtime modules.

The old trusted `native.test_patch@1 -> apply_patch@1` explicit binding exposed
one compatibility regression in the candidate's exact-name heuristic. Per the
user's latest all-bugs assignment, A2 handed the two precise failing patch
tests to `bug修复` (`01a25046-06f5-7410-9ea1-7eec45260b20`). That chat temporarily
owns only isolated `runtime/approval_arguments.py`; A2 does not repair it in
parallel. Final stable commit/acceptance will be recorded in the A2 handoff.

## Historical Dependency Record

Date: 2026-12-07. Candidate only; no shared contract has been edited by A2.

## Observed Blocker

`codex/a2-text-write-journal` extends the original PatchJournal with exact
`native.write_file` / `native.edit_file` bindings. Original arguments, named
operation/profile, before/after images and journal identity are retained. The
shared internal operation remains `apply_patch`, the existing journal class;
it does not substitute the old ToolRef or translate text into an ad hoc diff.

The actual native-confirmation / consumed-approval test reaches
`PatchJournal._review -> validate(api.schema.json, ApprovalReview, version=2)`
and fails with `Contract rejected by enum`. The source is
`contracts/schemas/v2/api.schema.json:$defs.ApprovalReview`, which aliases v1;
the v1 `tool_name` references the frozen six-tool registry name enum. `write_file`
and `edit_file` are absent. Five dispatch tests are blocked before any write;
the original preconditions/path/idempotency refusal test passes (6 cases,
26.597s, one pass / five contract errors). This is not accepted execution proof.

## Generic A1 Integration Proposal

The user questioned retaining a frozen six-name tool enum. It is an unnecessary
extension gate: use the current exact ToolRef/catalog definition as authority,
with a bounded tool identifier and positive version in the current v2 review.
This avoids another shared enum edit for each future trusted tool. Historical v1
records retain their original schema; the current interface can evolve without
globally disabling validation or changing old record interpretation.

Affected shared definitions:

- `contracts/schemas/v2/api.schema.json:$defs.ApprovalReview`: replace only the
  old alias with the existing complete review object, bounded `tool_name` Id and
  positive `tool_version`. Preserve all existing bounded field definitions,
  required fields and `additionalProperties=false`.
- `$defs.Approval`: its v1 alias must also be made v2-local for `review` to refer
  to the new review; retain original approval status/revision/decision rules.
- `runtime/human.py:HumanWaitService.stage_approval` also calls the legacy
  `validate_tool_arguments(review["tool_name"], review["tool_version"], arguments)`
  at line 116. Replacing only the schema enum cannot enable the new tools. Its
  current fixed-name dispatch must validate the actual original `tool_calls`
  exact ToolRef and arguments against the fixed Run catalog schema, current
  original authority, availability and source. Legacy direct human tests without
  a durable tool call need an explicit supported path, not a permissive fallback.
- Publish the normal A1-owned compatibility baseline/release and focused tests.
  A syntactically valid tool identifier alone never grants an execution binding.

Required shared validation: old v1 approvals remain unchanged; v2 bounded
old/new review and Approval response shapes accepted; v1 new names refused;
wrong/missing fields, foreign capabilities, unbounded identifiers/paths and
invalid versions refused. Human staging refuses absent/foreign ToolRefs,
unregistered versions, schema mismatch, changed arguments, unavailable tools
and wrong Run original call even when their review shape is otherwise valid.
Then A2 consumes the exact published source in its isolated candidate and runs
the pending actual Gateway tests without mocks/validator replacement.

`runtime/tool_cycle.py:_approval` currently hardcodes apply_patch name and
`arguments.operations` paths. A2 exposes
`PatchJournal.approval_details(request) -> (named_operation, tuple(paths))`.
A1 must consume this trusted prepared request helper at that existing producer
before enabling named tools in Agent. Original arguments hash and classified
display remain produced by the same service. No graph tool-name branch is needed.

## Current Isolation

A2-1 `cd4a0ea` is stable and unchanged. The new candidate is uncommitted on
`codex/a2-text-write-journal`, in the same A2 isolated checkout. Only A2-owned
production files and registered tests are edited. The new catalog file is
`backend/src/devflow/runtime/text_patch_catalog.py`; original patch/write engine,
shared migration, A1 production contract and normal desktop are untouched.

No product exposure, schema bypass, fake approval or production success is
claimed. A2 continues catalog/binding/replay preparation while this A1-owned
contract publication is pending.
