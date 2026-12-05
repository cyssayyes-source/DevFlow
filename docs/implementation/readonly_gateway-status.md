# Read-only Gateway status

## Parent Review Follow-up

2026-12-06 implementation and verification are complete, ready for parent review.
No commit made.
Root's two-page cursor fixture/test retained. A-owned `NotStartedResult` is now
explicit (`kind:not_started`, call_id, exact tool, status denied/cancelled,
reason_code, evidence_ref), not a forged C CompletedResult. It proves this local
owner never entered the native handler and binds the exact nullable reservation
ID. This allows pre-start pause/new-input/cancel disposition without bypassing C
output validation. It is an internal A ledger value; not a new public wire type.
Only real adapter results use AdapterResult validation. Unknown adapter execution
keeps the active slot. Result adoption now also gates the held data lease, healthy
backend, absolute deadline and no pending business wait. Completed evidence remains
durable even when adoption fails. After reservation, stop/health/environment/
identity/current hard policy can still block physical start; later pause, new
input or maintenance does not revoke the reserved call. A new input prevents
adoption of its stale observation. Manual pause and maintenance alone preserve
completion and adoption.

These rules follow design/02-runtime-state.md section 4.1, design/08-human-in-the-loop.md
section 3.1 and design/07-reliability-lifecycle.md section 5: a reservation is the
current operation, and backup's first phase must allow in-flight result settlement.
Recovered matching planned calls can be disposed after pause without running the
adapter; arbitrary storage/commit failures still leave conservative unresolved facts.

Concrete native output examples for C schema discussion:

```json
{"path":"hello.txt","start_line":1,"lines":["first"],"sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","encoding":"utf-8"}
```

Above is successful `read_file` data. A deterministic missing-file or cooperative
cancel produces a CompletedResult with outcome failed/cancelled, evidence_ref and
error_code, but its data_ref currently contains:

```json
{"error_code":"FILE_NOT_FOUND"}
```

This is not allowed by read_file's exact successful data schema. ToolExecutor
validates data_ref for every completed outcome, so it conservatively produces
unknown. Bounded nullable fields alone do not express this union without either
a new fixed envelope (`data: object|null, error_code: string|null`) per definition
or a narrow error schema on ToolDefinition. A is not selecting a wire change or
skipping validation. C/root must choose the versioned output design. Until then,
actual incompatible failures remain unknown with real stop evidence; successful
output and proven not-started A dispositions are both usable.

Files owned: 0010_tool_ledger.sql, runtime/tools.py,
tests/runtime/test_tools.py, tests/integration/test_readonly_gateway.py and this
status document. Parent's nullable fixture and two-page cursor test are preserved.

Latest verification: 26 real SQLite/ArtifactStore/Windows native tests pass on
both Python 3.12 and 3.13 (20 runtime, 6 integration), without skips. Both isolated and normal
dependency-following strict mypy pass for runtime/tools.py. Earlier C typing
diagnostics are resolved in the shared tree.
Tests cover actual reads/list/search, secret exclusion, committed start-before-read,
no UoW across external work, stable/restarted reuse, changed-call conflict, exact
preparation HMAC, stale epoch/input, revocation before/after dispatch, before-veto,
actual integrity hook, after failure, unknown retention, result transaction failure,
and repeated cancellation retaining the real worker until drain. Added parent-review
regressions cover pre-reservation pause/input disposition, recovered planned call
disposition, post-reservation pause/input/cancel/maintenance ordering, and late
health/deadline/wait-slot adoption rejection.

ToolPlanned frozen v2 permits string tool_name, so exact generic tool_id/version
is carried; full immutable ToolRef resides in tool_calls. No event schema changed.

C's bounded nullable schema support is now implemented. The parent's actual
two-page list test passes: the first page supplies a valid authenticated string
cursor, the second page accepts it and returns null. The gateway retains the same
Run native instance for C's cursor key. No production catalog is automatically
registered or enabled. Native failure-data shape remains the separate open issue
described above.

## API

`NativeReadBinding(canonical_bytes(exact_tool_ref), operation, handler_key,
implementation_digest)` is supplied by composition; operation is only list_files,
read_file or search_text. Definition origin must exactly match. No tool-name-based
authorization or arbitrary handler code registration is accepted by this Gateway.

`ReadOnlyToolGateway(scheduler, runs, metadata, store, bindings=..., hooks=...)`
uses real existing C Registry/ToolExecutor/ReadOnlyTools. `prepare(identity,
call_id, tool, arguments, based_input_seq=..., context_revision=..., source_ref=...)`
does bounded schema/path/root/source artifact I/O before transactional facts.
`await execute(prepared)` returns ToolCallResult with `result: CallResult`, an
adoption flag, redacted summary projection ID and nullable observation ID. CallResult
is `AdapterResult | NotStartedResult`; the trusted caller must branch on `kind`.
`not_started` is an A-owned internal disposition, not a published C adapter schema.
`result(identity, call_id)` reuses persisted facts without needing currently enabled
tools. `stop_all()` signals real cooperative workers; `await drain()` awaits them.

Migration 0010 creates tool_calls, tool_hook_audit and tool_observations. Stable
binding/terminal rows immutable; active/unknown tool single slot per Run;
same-Run artifact/projection/observation bindings enforced. Result data/evidence,
observation, call outcome and tool.completed event commit atomically. A raw result
envelope is registered earlier only to derive its projection through existing
ArtifactStore API; if final transaction fails it remains unadopted orphan evidence,
while call stays started and never auto-replays.

## Remaining Integration

- Bootstrap must install actual native catalog schemas/definitions/bindings.
  No automatic enabling or user-facing direct invocation route is added.
- Frozen ToolPlanned can carry generic tool_id string/version but public ToolCall
  list DTO still needs A's version mapping when generic catalog is exposed.
- Failed native results need a legitimate output-schema variant. Until supplied, unexpected
  or schema-incompatible errors become explicit unknown, retain slot, and never
  masquerade as a successful read. No false data is manufactured to pass schema.
- Fixed-plan integration provides a same-Run immutable source artifact; A/B role
  adoption and provider_call/group/plan semantic mapping must be checked by the
  trusted caller before preparation. Gateway rechecks source metadata and current
  input/context/epoch but does not invent missing plan/decision business tables.
- Sensitive/system path rules are deliberately deny-only (no sensitive approvals
  yet); root/data-directory overlap rejected. A3b may replace with published exact
  policy scope after its real approval chain exists.
- Root can add runtime/tools.py to the shared mypy list. No modifications to
  pyproject, frozen schemas or C code here.
