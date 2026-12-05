# A domain contract consumer review

Reviewed on 2026-12-06 against B `dc9e8cf`, C `0610872`, A `c787679`,
and the current shared working tree. This review changes no implementation,
schema, manifest or baseline. B's uncommitted `role-output.schema.json` and
`role_output.py` are not included in the freeze recommendation.

## Findings

1. **[P2] Desktop projection integer fields pass validation as floats and fail
   in the content service.** `contracts/desktop_v1.py:20` delegates numeric types
   to JSON Schema, which considers `0.0` and `1.0` integers. It does not require
   exact Python integers or normalize them. Consequently an otherwise valid
   `ProjectionReadRequest` with `offset=0.0` or `limit=1.0` passes
   `validate_desktop`, but `backend/src/devflow/api/content.py:56` raises
   `TypeError: slice indices must be integers or None or have an __index__ method`.
   This was reproduced using the real SQLite registry and LocalArtifactStore
   setup in `tests/api/test_content.py`, with a committed same-Run projection.
   The public validator must either reject these values with `ContractError`
   before content lookup or return normalized integer values consumed by the
   service. Exact integer rejection matches the graph/agent/context codecs.
   Add regression cases for both fields, including the JSON decode boundary.

2. **[P2] Execution codec accepts numeric types that its actual executor
   rejects.** `contracts/execution_v2.py:89` accepts integral floats for integer
   fields, and `_from_wire` at line 116 leaves those values as floats. For
   example, `ExecutionSpec.run_epoch=1.0` and `max_output_bytes=1024.0` both
   round-trip through `execution_to_wire` and `execution_from_wire`. Constructing
   `ExecutionSpec` from each decoded value and passing it with its matching
   reservation to the actual Windows backend produces respectively
   `INVALID_EXECUTION_BINDING` and `INVALID_EXECUTION_LIMIT` at
   `backend/src/devflow/infrastructure/execution/windows.py:154`. No process was
   launched by either reproduction. This makes the published codec's accepted
   input wider than the consuming port's usable input and can reject work after
   its reservation has already been prepared. Enforce exact integers for count,
   epoch, PID, exit-code and size fields, or explicitly normalize them before
   digest generation and DTO construction. Preserve fractional
   `timeout_seconds`, which is intentionally a number. Add codec-to-executor
   regressions for both examples.

## Validation evidence

The following focused command passed all 71 tests with no skips:

```text
uv run python -m unittest tests.agent.test_graph_documents tests.agent.test_agent_documents tests.models.test_documents tests.context.test_documents tests.tools.test_contract_v2 tests.execution.test_contract_v2 contracts.tests.test_desktop_v1 tests.api.test_desktop tests.api.test_content
```

Additional read-only probes confirmed that execution paths reject NUL/control
characters and path aliases while accepting ordinary `src/update.py`, `x0`, and
`foo`; no path-regex defect was reproduced. The two findings above were separate
negative probes beyond the passing suites.

## Reviewed boundaries

- Graph documents bind wait targets to task namespace/checkpoint/identity and
  retain separate driver/writer drain evidence. The prior Optional narrowing
  issue is already corrected in the current shared file and is not outstanding.
- Model documents explicitly reuse frozen v2 attempt/input/output/continuation
  payloads. Generic ToolRef requests remain outside that boundary, as documented;
  this is not an unnoticed mixed-version change.
- Context prepared-document validation binds canonical bytes, manifest,
  source guard, exposure, profile, unit digests and capacity. Current source
  freshness and artifact ownership remain explicit runtime responsibilities.
- Agent documents preserve typed nested DTOs, explicit decision role, source
  basis and original plan requirements. Decoding alone does not authorize a
  decision or execute a tool.
- Tool and execution facts preserve raw artifact hashes separately from
  canonical definition/spec digests. Uint64 identities and FILETIME round-trip
  as decimal strings, and byte evidence round-trips as canonical base64.
- Desktop authentication uses the private startup secret and constant-time
  verification. Readiness and shutdown require explicit runtime facts; content
  reads verify same-Run registered projections, integrity and access again
  after the read. The entry point's EOF enforcement and HTTP success/error
  mapping are already assigned integration work, not additional review findings.

Aside from the two numeric boundary defects above, this scoped review found no
additional concrete schema/codec blocker. Do not freeze the in-progress role
output schema until B reports its final validation and commit.

## Resolution

Both P2 findings are resolved before release 2.1.0. Desktop validation now rejects
all float numerics before service use, including decoded offset/limit and nested
versions. C commit 5ebf86c rejects noninteger execution counters and retains
fractional timeouts. Actual codec-to-Windows execution tests passed. B finalized
role-output in 8415cbf; A reviewed source/request/response binding, role restriction,
and candidate publication boundaries. The 12 role-output tests pass; business
registration and provider-call mapping remain explicit A responsibilities.

Final scoped checks: 132 aggregate contract tests and 68 graph/agent/role/model/
context/tools/execution domain tests passed. No remaining schema blocker found in
this scope. Runtime integration gaps remain recorded in session-a-progress.md.
