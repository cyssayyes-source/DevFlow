# B-BUG-004: Logical Preparation Responsiveness

## Ownership / Status

Commit update: user-requested source commit `b158353` includes this verified
worker repair and the companion replay/B005 fixes. Supervisor acquisition and
focused tests were included in shared concurrent commit `41a1cc7`.

2026-12-09 acceptance update: the original B119 five-step consumer initially
failed twice; a diagnostic captured a supervisor SQLite write-lock exception
followed by shared storage fault/model stop. The subsequent cooperative BEGIN
repair passed that unchanged isolated consumer in 278.661s, no skips, with the
same source fingerprint before/after. The original focused/control evidence
below remains distinct. [Supervisor repair and acceptance](bugfix-supervisor-writer.md)
records the 46-case regression, final 24-case checks, strict3, exact commands and
hashes; [replay evidence](bugfix-replay-validation.md) retains both earlier failures.
Other synchronous nodes still took 10-16s in the accepted run, so broader B004
latency remains open. No external busy bound or supervision/source checks were
relaxed, and no transaction body is replayed.

2026-12-08: bugfix chat owns a focused repair of the synchronous
`AgentRuntimeService.prepare_logical_model_step` entry. Scope is the preparation
methods in `runtime/agent_runtime.py`, focused tests in
`tests/runtime/test_logical_preparation.py`, and
`tests/integration/test_preparation_controls.py`. The original worker-only
candidate exposed a pause window (real HTTP/Owner failure, 18.388s): its fresh
admission during already-running preparation made the graph unknown and the Run
recovering. That candidate was replaced by the verified repair described below.

The repair therefore also owns the narrow optional preparation-check parameters
in `agent_sources.py` and `models.py`, plus `scheduler.py:_admit`'s explicit
finishing-preparation check. The B-BUG-005 forwarding method and existing model
telemetry changes belong to their original work and are preserved. No model
protocol, graph version, compactor or source-lineage validation is changed.

The intended worker remains registered in the original lifecycle and ModelGateway
task ownership before it runs. The graph call joins its actual completion through
repeated cancellation. All original SQLite transactions are opened/closed in
that worker; controls, source validation and commits remain original. New
preparation is admitted before yielding. Only that retained call can finish while
pause is requested; confirmed pause, stopping, revoked authorization, changed
identity/claim, deadline and source checks still refuse. A later model send uses
normal admission. The local completion check is invalidated after joining.
No cached authorization, enlarged timeout or fire-and-forget worker is introduced.

This targets the measured logical preparation call. Other synchronous graph
operations and later-history costs still require separate evidence; this document
does not close all B-BUG-004 responsiveness concerns in advance of verification.

## Verification

All commands have ended. The six repair paths are released for integration;
the bugfix chat did not stage or commit other chats' work. B-BUG-004 is partially
repaired: the measured logical preparation path is responsive, but the other
synchronous nodes and broader long-history latency remain open. The original
five-step full-history semantic consumer now passes with the supervisor repair.
Original B121 measurements and B119 failures remain in
[the reporter diagnosis](session-b-responsiveness.md).

### Reproduction And Regression

- The new loop-notification test failed against the old synchronous method in
  4.013s: its posted callback could not run before the builder returned.
- The first worker candidate passed 16 preparation tests in 70.524s. Its final
  cancellation hardening passed three focused tests in 9.637s. These early
  results did not cover the pause window subsequently reproduced in 18.388s.
- Final preparation/scheduler/admission suite: **35 passed, no skips, 103.867s**.
  This covers original receipts and loop limits, transaction rollback, source
  revocation, repeated caller and owned-task cancellation, capture/drain while
  a physical worker remains alive, source faults after cancellation, requested
  pause versus confirmed pause, fresh-work denial, expired completion checks,
  changed identity and missing receipts while paused.
- Actual authenticated HTTP cancel during a held original worker passed. On the
  final production source, cancel returned in **0.171s before worker release**.
  Claim and lifecycle/model ownership stayed busy until the original thread
  ended. Terminal cancellation retained its real unknown segment and exact
  terminal retirement; no segment was falsely marked settled.
- Actual HTTP pause during preparation, confirmed pause, continue into the
  original offline OpenAI SDK request, then cancel: **passed, 24.361s**.
  While paused: one original prepared step, zero model attempts, zero unknown
  segments. After continue: exactly one attempt, original HTTP close once,
  attempt retirement, cancelled/not_run terminal, one finished event, no claim,
  and identical original cancel receipt on replay. Cancel returned in 0.189s.
- Strict nonincremental mypy passed all four changed production modules.
  Scoped `git diff --check` passed.

Test-development failures are retained: 15.952s was an overly short setup HTTP
timeout, before the tested control operation; setup uses its original 30s bound,
while control responses remain bounded at 5s. At 26.158s the test queried a
nonexistent `runs.validation_status`; it now uses the formal Run query. A later
two-case run took 43.223s: cancel passed, and pause/continue completed all business
assertions before failing on the test's nonexistent `transport.closed` member.
The corrected assertion verifies the actual retained transport's close count;
the final pause run above passed. No business timeout or SDK result was relaxed.

### Same-Baseline Measurement

Both unchanged B121 probes ran serially in the isolated worktree
`C:/Users/24586/.codex/worktrees/bugfix-b004/DevFlow`, based on
`9749245a85c5ce981ae3cd7e6ea42aa75a36c761`. The before run used the original
production method; the after run applied only the four B004 production changes.
Neither B005 nor the shared in-progress model telemetry changes were included.
Source fingerprints remained unchanged within each run. Probe SHA-256:
`352bf82ed0df8a48d8e0c80c81d5d99609bebc8bd827c578e7e8602803b39db2`.

| Role | Before Callback Delay | After Callback Delay | Before / After Preparation Wall Time |
| --- | --- | --- | --- |
| Planner | 1.233826s | 0.002377s | 1.268471s / 1.734564s |
| Actor | 4.082441s | 0.014982s | 4.109884s / 5.589945s |

Both callbacks originally ran after preparation returned; both now run before
it returns. This proves responsiveness at those preparation entries, not faster
total preparation or a universal control-latency limit. SQLite transactions,
other synchronous nodes and later history can still delay other operations.

The original probe passed before in 39.750s and after in 45.327s. Both retained
two physical fixture requests, one response, two original closes, cancelled /
not_run terminal, retired attempts and released workspace claim. Raw reports:
[before](../../.local/bugfix-b004-before/report.json) and
[after](../../.local/bugfix-b004-after/report.json). No user credentials or paid endpoint
were accessed. The separate HTTP test supplies control-response evidence.

### Commands

From the shared root:

```powershell
$env:PYTHONPATH='backend/src'
& .venv/Scripts/python.exe -m unittest tests.runtime.test_logical_preparation tests.runtime.test_scheduler tests.runtime.test_admission -v
& .venv/Scripts/python.exe -m unittest tests.integration.test_preparation_controls -v
& .venv/Scripts/python.exe -m mypy --follow-imports=silent --no-incremental backend/src/devflow/runtime/agent_runtime.py backend/src/devflow/runtime/agent_sources.py backend/src/devflow/runtime/models.py backend/src/devflow/runtime/scheduler.py
```

From the isolated worktree, use a new output directory for each probe:

```powershell
$env:PYTHONPATH='C:/Users/24586/.codex/worktrees/bugfix-b004/DevFlow/backend/src'
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m tests.agent.prepare_responsiveness_probe --output D:/Desktop/python_learn/DevFlow/.local/bugfix-b004-after
```

### Final Shared Files

Hashes include the preserved B005 facade method and pre-existing model telemetry
hunks where present. The isolated probe production diff was independently checked
against these files: only those preserved unrelated hunks and line endings differ.
The final test files were synchronized to the isolated worktree after measurement.

| File | SHA-256 |
| --- | --- |
| `runtime/agent_runtime.py` | `4c41cef2a7b196173879a9f02c1579f7e2d55220c47db53bcfa26bef313c53c7` |
| `runtime/agent_sources.py` | `d964517fb4ef56c0db5e59d494340fae59fc93cd1ee494751b5feaa79059f75b` |
| `runtime/models.py` | `16a70b3c18cf429cc65804575db227c1ac385e3e30ec147c211c44eeafeda850` |
| `runtime/scheduler.py` | `511d876a5b52ca5480baa1fe2316bae478e06e375aa5288e0692dd71b3de5376` |
| `tests/runtime/test_logical_preparation.py` | `f31b15ac8d46a85411035a30a22969ef9d2e0dbdc872076114e472e660e1cdee` |
| `tests/integration/test_preparation_controls.py` | `68af7824fa126c119475cbdb7c9924fe3c824ad44d532082bab2c65ea3d264fc` |
