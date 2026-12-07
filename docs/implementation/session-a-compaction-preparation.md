# A97 Original Context And Compaction Material Preparation

Status: internal preparation only. Based on A96 `7b7e590` and B125 `15ac50f`.
B6 remains disabled. This increment does not enable a compactor Provider request,
new graph/profile, summary ready/adopted, history replacement or successor send.

## Original Context Boundary

```python
service = CompactionPreparationService(original_agent_runtime)
context_or_limit = service.prepare_original_context(identity, original_role_request)
material = service.prepare_material(identity, original_role_request, unit_ids=(...))
```

The first call uses the original role request, settings, source producer, input
builder and artifact registration. It registers the immutable ordinary task
context before creating or counting its model step. Reentry returns that same
context. It refuses an already prepared task step, unknown/pending original
business work, changed control/sources or a competing step counted during build.
At the actual logical limit it returns the original typed ModelLoopLimit without
new context I/O, step, attempt or credential lookup. This is not a reservation
of capacity for a future compactor; later preparation must check limits again.

The caller must use the original scheduler/runtime and a settled boundary. All
work holds the shared lifecycle operation. Each transaction is closed before
artifact I/O; original control, settings, basis and count are rechecked after
build. Source SQL/artifact/registration corruption broadcasts shared fault.
Builder capacity or ordinary control/source refusals do not.

Current production graphs combine role-request preparation and model preparation
inside one graph segment. They do not call this service. The actual test uses a
small explicit graph with distinct role-request and pre-model stops, the real
GraphCoordinator/saver and runtime role-source producer. It is not a released
compaction graph. Existing roles/profiles keep their original behavior.

## Bound Whole-Source Material

`prepare_material` obtains the original A96 selection itself; it does not accept
caller text, status, origin Run, SourceVersion or parser output. The selection
still supports only contiguous, optional, selected, whole historical formal
results. It is a source observation even when read after ordinary preparation,
not authority to replace an already registered context or model input.

The service projects a selected SourceGuard from the original complete basis,
classifies loaded originals explicitly as `formal_result`, and selects each
complete byte span. B125's `prepare_formal_result_fact` receives actual A-owned
HistoricalRunResult facts: original Run and failed/cancelled/succeeded status,
formal message pointer/version/hash, Workspace/Session and full SourceVersion.
The resulting FormalResultMetadata remains separate from the unchanged prose.
The complete facts tuple accompanies B's material and deterministic data message.
An historical report is not evidence of machine validation or current success.

`PreparedCompactionSelection` returns the original selection/hash, prepared
material, facts, complete data message and material-binding hash. The existing
command receipt scope is `compaction_material:<run_id>`, keyed by the original
role request. It stores selection/material/data/context/facts hashes, data and
fact lengths and exact fact references. It does not duplicate source prose in
the receipt or publish new artifacts. Reentry reconstructs from original owners
and requires exact equality with the saved response; it cannot replace it.

Pure preparation runs outside a database transaction, while retaining lifecycle
ownership. The final transaction calls A96 `check_current` to recheck the entire
original basis, selection and receipt before saving the material binding.
Source invalidation or pause during material construction refuses publication;
the original selection receipt remains historical. A corrupt material receipt
or SQL failure faults the shared owner and does not overwrite the original.

The full existing B data codec is limited to64KiB. Selection's512KiB source bound
does not promise every selection fits that data envelope. Oversized data is
rejected whole without clipping, silently dropping a unit or changing source
selection under its key. Pure codec/capacity rejection leaves health unchanged.
The receipt is not a cached send capability: every acquisition checks freshness.

## Storage Migration40

`0040_compactor_preparation.sql` extends only the `model_steps.role` and
`agent_role_configurations.role` CHECKs to include compactor. It keeps
agent_context_snapshots, role_candidates and agent_decisions four-role. Existing
Gateway and runtime role entry points still reject compactor; storage capability
alone enables no request.

SQLite rebuilds the exact22-table reverse-FK closure with foreign keys enabled,
using the normal migration transaction. Original rowids, rows, cyclic model
step/attempt adoption links, indexes and62 triggers are retained. DDL was
generated from the actual version39 schema. Except for those two CHECK values,
all sqlite_master definitions remain byte-for-byte equal. No migration runner,
PRAGMA/constraint bypass or checkpoint migration is introduced. Verification uses
temporary databases; no user database was opened or migrated.

## Verification

The seven migration cases cover populated original retry/adoption/usage/unknown
history, plan acceptance/completion, role context/checkpoint, attempt101 and
candidate replay, tool-group mappings, immutable constraints and original
runtime refusal. Four injected rebuild failures require full rollback. All
table rows/rowids and schema are compared before/after, migration replay adds
nothing, and foreign_key_check/integrity_check plus backup schema validation pass.

The14 preparation cases cover original context/count/reentry, actual typed
limit, competing preparation, pause/pending segment/source refusal, corrupt
registration, actual builder capacity, real role origin, B125 formal metadata,
material reconstruction, lifecycle retention, source invalidation, corrupt
material receipt, SQL rollback and real multibyte64KiB overflow. Source terminal
results are explicit SQLite fixture facts; no model generated those originals.
No Provider request/credential read occurs in preparation tests. Migration tests
reuse offline Provider fixtures; no paid/network Provider execution occurs.

All commands use `$env:PYTHONPATH='backend/src'` and `.venv/Scripts/python.exe`:

```text
python -m unittest tests.storage.test_compactor_migration -v
  7 tests51.790s:6 passed,1 fixture error (inspect(identity) vs inspect()).
python -m unittest tests.runtime.test_compaction_preparation
  tests.storage.test_compactor_migration.OriginalRoleContextMigrationTests -v
  7 tests42.874s:5 passed,2 preparation fixture errors; corrected migration passed.
python -m unittest tests.runtime.test_compaction_preparation -v
  7 tests34.279s:6 passed,1 newly added historical-origin fixture error.
python -m unittest tests.runtime.test_compaction_preparation.HistoricalContextPreparationTests
  tests.runtime.test_compaction_preparation.CapacityPreparationTests -v
  2 tests9.889s, OK.
python -m unittest tests.runtime.test_compaction_preparation.MaterialPreparationTests
  tests.runtime.test_compaction_preparation.MaterialCapacityTests -v
  6 tests41.958s:5 passed,1 capacity fixture rejected at old message-event limit.
python -m unittest tests.runtime.test_compaction_preparation.MaterialCapacityTests
  tests.runtime.test_compaction_preparation.HistoricalContextPreparationTests -v
  2 tests14.088s, OK.
python -m unittest tests.storage.test_sqlite tests.integration.test_architecture -v
  27 tests20.343s, OK.
Three existing disabled-compactor/role/exposure cases
  3 tests2.674s, OK.
Three A96 reentry/concurrent-reader/corrupt-receipt cases plus architecture
  7 tests33.050s, OK.
python -m mypy --no-incremental backend/src/devflow/runtime/compaction_preparation.py
  backend/src/devflow/runtime/compaction_selection.py
  backend/src/devflow/runtime/ports/compaction_selection.py
  Success: no issues found in3 source files.
```

All21 distinct new cases pass across those corrected runs, without skips. Initial
fixture fixes used the real `input_sha256`, `pause_status='active'`, complete
encoded GraphPosition, and legal multibyte text below the message-event character
limit. No production constraint was weakened to make a fixture pass. Existing
runtime/storage discovery includes both new test modules; strict configuration
includes the new production service.

Independent migration review found no concrete blocker and also executed an
empty-memory SQLite schema/FK-closure comparison. It did not independently run
the populated migration suite or test process-kill/power-loss. No single fixture
claims every dependent table has populated rows simultaneously.
The follow-up read-only service/material review found no concrete blocker in
original context/limit reentry, terminal/source binding, lifecycle retention,
final receipt checks or source/codec error classification. It read the new tests
and B125 producer without independently running them or editing files.

## Remaining Production Work

Next is a distinct compaction-context binding and trusted compactor request,
using B's fixed system instruction plus one whole data message. That input
cannot masquerade as an ordinary four-role context snapshot. New profile,
dispatch, graph/state and active prepared/retry proofs must select it explicitly.
Compactor and successor each consume their own logical step; retry consumes none.
The original accepted-compactor exchange must be excluded from ordinary replay.

Only an actual accepted/retired request/result and B input/exchange/history
validation may create ready. Original source authority, full facts hash, actual
replacement measurement, successor checkpoint link, adopted transaction and
send barrier remain required. Summary output does not enter four-role candidate
or decision tables. Initial context overflow before registration also remains
outside this increment. Full A, B6 and installed combined startup remain open;
A-BUG-012 retains its original20-second startup blocker without weaker checks.
