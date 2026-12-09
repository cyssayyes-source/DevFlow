# Internal A Validation Integration Task

Implement one coherent A-owned request/capture/record increment consuming C
dbc08c7, with real approved ProcessJournal/Gateway integration. No machine passed,
Agent acceptance, public route, bootstrap activation or dependency changes.

Owner: a7_audit subagent. Allowed paths: new runtime validation modules,
backend/migrations/0030_validation_records.sql, runtime/processes.py,
runtime/tools.py, new tests/integration/test_process_validation.py and a new
docs/implementation/validation-status.md. Do not edit C files, shared release
manifest, pyproject, A progress or other tests. Root handles metadata and review.
Do not commit. Share concrete API early; implement and verify within this scope.

Use your just-completed read-only review and design04 section7. Three immutable
append tables (requests, precaptures, records) plus exact same-Run raw artifact
closure. Keep original spec/source/input/context/policy and explicit scope/rerun
binding. Pre-generated report request/nonce/path and exact argv must be fixed
before Process.prepare/approval; repeated original request reuses the same bytes.
Never silently expand ordinary ToolDefinition artifact limits.

Root decision: precapture occurs AFTER the original reservation/authorization
transaction and BEFORE ToolExecutor/physical handler. This matches C's proposed
ownership path and current not_started cleanup. Begin and artifact I/O are outside
transactions; a second transaction rechecks original reservation/authorization
and sources, persists pre artifacts, then allows execution. Physical process
reservation verification must reject validation calls without that exact pre
record. Sampling is not an atomic workspace snapshot.

Retain physical ProcessFacts before dispose, separately from effective facts and
disposed. Post-capture is AFTER executor returns but BEFORE Gateway._finish, in
the same original Gateway task. Join background workers on cancellation. Bounded
cleanup-read authority is restricted to original root/selection/report, cannot
launch/write or bypass path safety, and is distinct from cancelled control.check.
Unknown tree/writers must not cause a report read. Do not fabricate identity.

Use separately bounded trusted validation artifact publishing with fixed count,
per-document and total-byte limits. Preserve C uncertainty including child vs
parent environment. Cache single-use finish candidate and immutable publications
until final tx succeeds; retrying persistence must not repeat sampling, regenerate
nonce or rerun execution. At minimum failed publication preserves original
candidate/owner and prevents normal execute replay; expose only a narrow original
owner settlement retry if needed. Same final tx registers result artifacts and
record alongside process/tool result and event. No source/adoption permission is
inferred from report contents; maintain physical result if post-capture fails.

Meaningful tests: actual Windows Job and consumed HITL approval, pre record before
backend start, exact approved argv/nonce, incomplete child environment stays
inconclusive, malformed/unknown report, cancellation drains original worker,
result tx rollback and original-candidate retry without process/finish replay,
independent artifact limits, foreign mapping/source rejection. Preserve broader
old process tests. State exact scope and any limitation in validation-status.md.
