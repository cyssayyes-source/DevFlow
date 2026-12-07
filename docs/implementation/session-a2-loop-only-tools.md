# A2 Loop-Only Tool Deadline Integration

Date: 2026-12-08. Base: A88 `f7bc5fb`. Candidate branch:
`codex/a2-loop-only-tools`, checkout
`C:/Users/24586/.codex/worktrees/a2-loop-only-tools/DevFlow`.

## Stable Consumer

The five released consumers are `ReadOnlyToolGateway._basis`, `_execute_call`,
`_finish`, `PatchJournal._running` and `ProcessJournal.verify_reservation`.
They use A1's `read_run_limits(reader, run_id)` against original configuration
hash/projections. `require_time(now)` applies only the original optional Run
deadline. Invocation construction uses
`invocation_deadline(now=clock(), timeout_ms=definition["limits"]["timeout_ms"])`.
Budget mode retains the original timestamp string, including its formatting;
loop-only mode derives the technical deadline for that single frozen invocation.
The Run still has NULL deadline/budget. Settlement never admits a model step.

Storage errors from the new readers fault the original shared health gate.
The Gateway also signals its original owned calls to stop. No synthetic result
or ownership release is committed when original limit facts cannot be verified.
Existing approvals, source/current-input checks, original reservation/claim,
per-operation timeout/output limits, unknown effects and cleanup rules apply.

## A1 Assembly

Construction remains `NativeReadCatalog.install`, `NativePatchCatalog.install`
and `NativeProcessCatalog.install`; installation is disabled by default.
The exact new versions are read8, patch6 and process5. Bind only returned
ToolRefs/bindings into the explicitly selected new profile, original Gateway,
PatchJournal and ProcessJournal. Patch/process creation still requires their
exact trusted RunService allowlists. No schema, contract, migration, dependency,
AgentLedger, Owner, bootstrap or profile selection is changed in this candidate.

The shared main checkout retains read5/patch3/process2. New bindings reject old
ToolRefs before Run/workspace access; old catalog facts remain readable and
unchanged. This is not execution of historical code under a new binding.
`cd4a0ea`/`f71a24d` are not merged into this candidate. A later combination must
resolve their Gateway changes and assign new observation/text catalog versions
and fresh versions for any already-installed source-bound definitions.

Every new native implementation digest includes `runtime/run_limits.py`.
The tested Windows checkout uses CRLF source bytes; these are SHA256 hashes of
the resources actually read, not normalized Git blobs:

| Resource | SHA256 |
| --- | --- |
| `runtime/tools.py` | `6f4a6c95442be89f903cff3c182e495c1bcabb43b8c3442d0a2bd2d47b6fc533` |
| `runtime/patches.py` | `576a4d5d90e8c3bfa15c78e33fede154770192d9cd5a6a70ae844a3fbe242a2c` |
| `runtime/processes.py` | `f4225483240c2d9367041139c29dd67c847af29ad25a375eeef9b2766e426dd8` |
| `runtime/run_limits.py` (A1, unchanged) | `a78b68ce5a3c3a0722c058c896f266e8a739136e07c2acdbd596f75554a64538` |

Changed helper or package bytes must not reuse an installed version. Verify
the actual packaged resources before installation; do not substitute historical
ToolRefs or assume an automatic profile upgrade.

## Verification

All commands used the shared `.venv/Scripts/python.exe`, with candidate
`backend/src` and candidate repository root first in `PYTHONPATH`.

| Scope | Result |
| --- | --- |
| New `tests.integration.test_logical_tool_gateway`, first eight tests | 8 passed, 135.266s, no skips |
| Added technical expiry, corrupt limit commit, legacy timestamp byte cases in that module | 3 passed, 35.988s, no skips |
| `tests.runtime.test_native_catalog`, `test_native_patch_catalog`, first three `test_native_catalog_upgrade` cases and the three legacy consumers below | 17 passed, 137.191s, no skips |
| Additional main-version upgrade cases: read5 to8, patch3 to6, process2 to5 | 3 passed, 30.199s, no skips |
| `mypy --no-incremental` on tools/patches/processes and their three catalogs | Success, strict, six production modules |

The three legacy consumers are
`ToolGatewayTests.test_late_deadline_retains_success_without_adoption`,
`PatchGatewayTests.test_deadline_after_first_file_stops_remaining_work` and
`ProcessGatewayTests.test_real_approval_spec_reservation_stop_and_restart_reuse`.
The other three catalog transitions are read7 to8, patch5 to6 and process4 to5.
Upgrade fixtures use deliberately different source-resource bytes to prove
immutability, default-disabled installation, old-state retention, exact
reinstallation and old-ref rejection. They do not reconstruct historical builds
or run historical implementations. No repeated SDK matrix was needed.

The new Gateway fixture creates its Run through real `create_profiled` /
`prepare_profiled`, the original trusted profile, native catalog, Windows
workspace, SQLite and scheduler. No successful Run is synthesized with SQL or
fake unlimited budgets. Native reads, patch writes and supervised process trees
execute through the actual Gateway/Executor. Original HumanWaitService and the
actual logical graph consume approvals; decision without consumption cannot
start the process. Process timeout verifies stopped trees, drained writers and
disposal. Unknown retains the active slot and claim; revoked results remain
facts without adoption. Replaying original results does not execute again.

The explicit corrupt-storage test alone drops the immutable-configuration
trigger after actual native dispatch and corrupts a duplicated limit projection.
Result commit raises `RUN_LIMITS_CORRUPT`, faults health and retains the original
started call/claim without an observation. This is fault injection, not creation.

First run: three fixture failures in 26.544s. The read asserted a nonexistent
`logical_model_steps` table instead of `model_steps`; the deterministic approval
model retained the example Run ID and was correctly rejected by the graph.
Only fixture identity/counting/cleanup were corrected. All later tests passed.

## Remaining Integration

The graph's model decisions and preparation receipts are deterministic test
fixtures in a separate store. The production model-step/attempt tables remain
empty; this does not establish full Agent role adoption, last-model-loop tool
completion, Owner/profile/CLI activation, desktop acceptance or G3/G4. A1 owns
those assemblies and the AgentLedger observation boundary. No actual provider
credential or paid request was accessed. All command sessions ended; no other
chat's files or shared main source were edited.
