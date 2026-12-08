# A100 Original Compactor Request

Status: internal immutable registration under A99's retained stopped owner.
No compactor step, logical count, attempt, send, ready or adopted summary is
enabled. B6 and production profile selection remain closed.

## Entry Point

```python
registration = await StoppedCompactionPreparation(
    original_coordinator, CompactionContextService(original_runtime)
).prepare_request(original_position, unit_ids=original_whole_unit_ids)
# CompactionRequest | ModelLoopLimit
```

Only the explicit B127 role-preparation graph/state8 is supported by the
existing coordinator. Its original stopped adapter, direct prepare_role chain,
latest settled segment, role request and input cursor are checked before and
after the retained synchronous worker. No new compiler or CLI switch is selected.

The original task context is prepared first. The actual N+1 limit returns its
original ModelLoopLimit before selection, compaction context or request work.
This registration consumes zero loops; a future summary model step will count
once, and its same-step retries will count zero. It does not reserve a remaining
slot for either summary or successor.

## Plain Binding

`runtime/ports/compaction_request.py` defines six immutable fields:

| Field | Original fact |
| --- | --- |
| identity | Complete original GraphIdentity |
| original_request | Original ordinary ModelRoleRequest, unchanged |
| summary_request | request_id equals the compaction assembly ID, role compactor, purpose_ref equals the original selection ID |
| context_ref | Complete original input ArtifactRef, including restricted_raw classification, hash and byte length |
| binding_sha256 | Original compaction_contexts.binding_hash |
| decision_ref | compaction_request_ followed by the new complete request binding hash |

`binding_sha256` and the digest in `decision_ref` bind different documents. The
first identifies A98's material/context binding; the latter includes the actual
stopped position, direct original role origin, complete request, input reference,
context binding, derived dispatch hash, original role row hash and limits hash.
Neither reference is an artifact ID or permission to execute. Constructing the
plain value cannot substitute for original-ledger or live graph checks.

The plain `CompactionRuntime` protocol fixes the upcoming B interface:

```python
async def load_compaction_request(identity, original_request) -> CompactionRequest | None: ...
async def prepare_compaction_step(identity, request) -> PreparedLogicalModel | ModelLoopLimit: ...
```

A100 does not implement either active method. B's new graph candidate may use
the protocol in isolated tests; production must wait for A's actual active
origin/source/receipt checks. Exceptions must not turn into a missing selection.

## Persistence And Ownership

Migration42 adds only `compaction_model_requests`. Its primary key references
the original compaction context; the unique Run/task pair prevents replacement.
The insertion trigger binds the same Run, task identity, actual context and
compactor request envelope. UPDATE and DELETE are rejected. Existing schemas,
rows, foreign keys and original command receipts are preserved.

The per-task dispatch stays in the original generic assembly. It is not inserted
into the immutable per-Run ordinary role configuration. No ordinary role request,
role snapshot or model step is manufactured to satisfy their existing foreign
keys. The new row's `origin` is the stopped position; its binding also preserves
the distinct direct prepare_role parent from the actual B proof.

The final transaction rechecks the original material, current sources, Run
admission, frozen settings and unchanged model count before inserting. Reentry
reloads and revalidates the original registered context and compares the entire
original request row. No new input artifacts or replacement selection are
created. Source corruption faults the shared owner; changed selection remains
an ordinary idempotency refusal. Invalid selection and whole-material capacity
refusal preserve health. Prior source registrations may already be committed;
failure is not claimed to have made zero writes.

The original A99 worker/inspection ownership covers this registration. Cancelling
a passive caller or repeatedly cancelling the retained read owner does not
release lifecycle/capture exclusion before the SQLite worker finishes. A request
can commit before a pending cancellation is returned; reentry reads that original
row. Storage failure rolls back the new request and closes the shared owner.
The preparation-only version2 dispatch remains unsendable.

## Verification

All commands use `$env:PYTHONPATH='backend/src'` and `.venv/Scripts/python.exe`.

```text
python -m unittest tests.storage.test_compaction_request_migration
  tests.storage.test_compaction_context_migration
  tests.runtime.test_compaction_requests.CompactionRequestTests.test_original_request_is_durable_reentrant_and_keeps_task_and_step_ledgers -v
  7 executions, 26.101s, OK. The new module initially imported a TestCase name,
  causing the two old migration cases to execute twice; changed to a module
  import. There were five distinct cases in that initial command.

python -m unittest tests.runtime.test_compaction_requests -v
  Initial 8 distinct request cases, 145.385s, OK, no skip.

python -m unittest tests.storage.test_compaction_request_migration
  tests.storage.test_compaction_context_migration tests.integration.test_architecture -v
  8 tests, 4.674s, OK, no skip, with corrected discovery.

python -m unittest
  tests.runtime.test_compaction_requests.CompactionRequestCapacityTests
  tests.runtime.test_compaction_requests.CompactionRequestTests.test_invalid_unit_selection_is_not_a_storage_fault
  tests.runtime.test_compaction_requests.CompactionRequestTests.test_registration_abort_rolls_back_only_new_request_and_faults_source_owner -v
  3 tests, 38.507s: invalid-selection and actual SQL-abort cases passed;
  capacity fixture setup failed because a long body exceeded the original
  inline message event limit. No production capacity assertion ran in that case.

python -m unittest tests.runtime.test_compaction_requests.CompactionRequestCapacityTests -v
  Long original messages now use actual registered projection artifacts.
  1 test, 12.900s, OK, no skip: valid whole material exceeds the existing
  64 KiB compaction-data bound, refuses intact and keeps original health/owner.

python -m unittest
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_actual_role_boundary_registers_and_reenters_without_graph_or_model_writes
  tests.runtime.test_stopped_compaction.StoppedCompactionTests.test_passive_and_repeated_owner_cancellation_keep_actual_worker_and_ingress -v
  2 existing owner/context cases, 33.906s, OK, no skip.

python -m mypy --no-incremental
  backend/src/devflow/runtime/compaction_requests.py
  backend/src/devflow/runtime/ports/compaction_request.py
  backend/src/devflow/runtime/stopped_compaction.py
  Initial and final checks: no issues in 3 source files.
```

Independent static review found a caller/material ValueError classification
window when prepare_material was inside the storage-corruption wrapper. It now
runs before that wrapper, matching A98. The two genuine refusal cases and the
actual SQL source-failure contrast above cover that correction. No SDK, HTTP,
credential read, step or attempt occurs in this suite.

The fixture uses an explicit SQL-created state8 Run and original registered
historical results, then the real B graph, coordinator, both SQLite stores,
sources, artifacts and context producer. It is not public profile/creation,
cross-epoch recovery, original-owner model execution or installed acceptance.

## Next

B and A agreed a separate state9 compaction-route candidate: retain the original
ordinary request, load an optional registered compaction, prepare/count the
actual summary through the original Gateway, then use actual active prepared
and retry proofs. Accepted summary stops separately from normal role dispatch.
That runtime step/source implementation, full result validation, ready,
replacement measurement, successor link and adopted publication remain open.

A-BUG-012 now cross-references C-BUG-006's exact installed readonly startup
diagnostic. Their common root cause is unproven; the original 20-second gate and
separate installed consumers remain required. This round does not repair that
complex performance issue or publish a combined CLI mode.
