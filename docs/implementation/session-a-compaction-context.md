# A98 Compaction Context Registration

This increment depends on A97 `6118ac9` and B's fixed instruction/material
producers. It registers actual immutable input and measures its actual Provider
projection; it does not create a compactor request, count a step, send a model,
publish ready or adopt a summary. B6 and the complete A goal remain open.

## Internal API

```python
service = CompactionContextService(original_agent_runtime)
result = service.prepare(original_identity, original_task_request,
                         unit_ids=original_selected_unit_ids)
# RegisteredCompactionContext(context, basis, dispatch, binding_sha256)
```

The caller supplies only the original four-role task and ordered source IDs.
The original task context must already be registered and its model step must
not be prepared. The current settled source/owner boundary is retained; this
synchronous method must be offloaded by an asynchronous owner. It holds the
same lifecycle operation across material acquisition, publication and final
checks. It is not a complete global capture or local-owner drain proof.

Settings are derived from the exact original task dispatch: Provider binding,
model/profile, output size, timeout, thinking, streaming, capacity and meter
policy remain identical. The derived `FrozenModelDispatchSpec` version2 has
role `compactor`, a separately registered empty tool exposure, and the exact
code-owned instruction version/hash/schema hash. The original version1 creator
continues to reject compactor. No secrets, HTTP or SDK clients are allocated by
preparation; the original pure Provider projector performs measurement.

The two messages are the complete fixed system instruction followed by the
complete A97 material as a user data message. Both are mandatory and have neutral
process provenance, without assistant history, input IDs, continuations or
tools. The data unit is bound to all original selected SourceVersions. Terminal
failed/cancelled metadata remains separate from unchanged historical prose.
No clipping, partial selection or reinterpretation as current task success is
allowed. Oversized data or mandatory input capacity is a healthy refusal.

## Persistence And Reentry

Migration `0041_compaction_context.sql` adds only `compaction_contexts` and its
three triggers. It references the original task/context, the distinct generic
assembly and original registered instruction; same-Run and preparation-version
checks are enforced at insert. Bindings cannot be updated or deleted. Existing
tables, indexes, triggers and historical rows are unchanged.

A seed receipt first fixes the instruction and empty exposure artifact IDs.
Reentry reloads them; it does not assume content-equal publications have equal
IDs. Concurrent preparations converge on the original committed seed and final
binding. The generic assembly/artifact registrations and independent binding
commit in one transaction. Source/material receipt, original settings, control
and model-step count are rechecked before commit and after artifact reads.

The binding retains original request/selection/basis, material/data/facts hashes,
instruction, registered input/manifest/assembly/exposure references and dispatch
hash. It does not duplicate source prose. Reads reconstruct the expected complete
input, compare every original artifact byte/hash/length, remeasure it, then
recheck the same original facts. A damaged binding or original artifact faults
the shared owner; source invalidation, pause and capacity do not.

Seed registration is a durable intermediate preparation, not an all-or-nothing
filesystem transaction. Capacity rejection can retain its seed/instruction
source. A race or later failure may leave unpublished artifact files under the
existing artifact-store policy. The test claims atomic final registration, not
zero files or zero metadata on all failures. No deletion/garbage-collection
authority or user database migration is introduced.

## Execution Boundary

No agent context snapshot/binding, role request, model step/attempt, logical
receipt, candidate or graph checkpoint is fabricated. The returned basis uses
the real new SourceGuard, with its original task basis retained independently;
ordinary AgentSourceService does not accept it as a four-role context.

Public generic registration still runs the original representation/unit checks.
Its common publication validation and private persistence helpers are reused by
the independent producer only after the exact two-message validator. No caller
`skip_units` switch or public bypass was added.

Version2 is explicitly rejected by normal registration, `check_step`,
`load_dispatch`, `GenericModelDispatch.factory` before resource factories, and
the owned Provider check. Measurement accepts it, sending does not. There is no
fake ModelAttemptRequest solely to call B's parser: full instructed-input
validation must bind the actual future request.

## Verification

Commands use `$env:PYTHONPATH='backend/src'` and `.venv/Scripts/python.exe`.

```text
python -m unittest tests.runtime.test_compaction_context -v
  11 tests, 118.290s: 10 passed; capacity test asserted code as exception text.
  Corrected that test to inspect ContextError.code; production behavior unchanged.

python -m unittest
  tests.runtime.test_compaction_context.CompactionContextTests.test_mandatory_capacity_refuses_without_clipping_or_counting
  tests.runtime.test_compaction_context.CompactionDataCapacityTests
  tests.storage.test_compaction_context_migration -v
  27 tests, 33.544s, OK, no skip.
  Includes corrected capacity, real multibyte >64KiB data and two migration cases.
  An imported SqliteTests class also caused its 23 existing cases to run; changed
  the test import to a module alias to avoid future duplicate discovery.

python -m unittest
  tests.runtime.test_sources_v2.GenericSourceTests.test_real_meter_context_register_restart_exact_reuse_and_tool_material
  tests.runtime.test_sources_v2.GenericSourceTests.test_generic_registration_rechecks_data_trust_and_candidate_body
  tests.runtime.test_sources_v2.GenericSourceTests.test_partial_exposure_or_assembly_failure_rolls_back_all_registrations
  tests.runtime.test_sources_v2.GenericSourceTests.test_factory_validation_precedes_http_allocation_and_owned_failure_closes
  tests.runtime.test_agent_runtime.AgentRuntimeTests.test_real_preparation_rebuild_keeps_original_request_context_and_instructions
  tests.runtime.test_compaction_preparation.MaterialPreparationTests
  tests.integration.test_architecture -v
  14 tests, 92.984s, OK, no skip.

python -m mypy --no-incremental
  backend/src/devflow/runtime/compaction_context.py
  backend/src/devflow/runtime/compaction_preparation.py
  backend/src/devflow/runtime/model_dispatch.py
  backend/src/devflow/runtime/sources_v2.py
  Success: no issues found in 4 source files.
```

The 14 distinct new cases cover complete source/input/measurement preservation,
no-publication reentry, two real concurrent callers, same-Run/immutable storage,
SQL final-registration rollback, source invalidation and pause across I/O,
binding/artifact corruption, both capacity limits and explicit send/role gates.
The historical-result fixture seeds terminal SQLite records and uses an actual
role-origin/coordinator/saver boundary. It is not execution of those old Runs or
a new logical compactor step. Run/claim, ordinary snapshots/bindings, model
steps/attempts and graph position remain unchanged. No paid/model calls occur.

Migration tests compare every old schema definition and every old row (the
populated fixture contains workspaces/sessions, queued Run and receipt), inject
failure after table creation and before the final trigger, and check replay,
foreign keys and integrity. They do not claim process-kill or power-loss proof.

Independent static review found one initial exception-classification defect:
the new outer storage wrapper misclassified legal material overflow as a source
fault. The material phase now holds lifecycle only and retains A97's narrow
classification. The real >64KiB regression passes. Final read-only review found
no remaining concrete blocker in the declared scope; it did not run tests.

## Next Integration

B127 owns the new pre-model graph boundary/proof. Follow that stable exact graph
and profile rather than altering old checkpoints. Actual compactor preparation
still needs a trusted request/origin, logical receipt and explicit Gateway
schema/source branch. Its source check must validate original receipts/basis
without calling the settled-only scope during its own active attempt.

Accepted compactor exchange must be excluded from ordinary role replay. Real
accepted/retired result plus B input/exchange/history validation must precede
ready. Actual replacement measurement, successor checkpoint link, adopted
transaction and send barrier remain outstanding. Full A/B6 and installed
combined startup remain open; A-BUG-012 retains the unchanged20-second gate.
