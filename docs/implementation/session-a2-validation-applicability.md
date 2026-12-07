# A2 Validation Applicability Increment

Owner: A2. New files registered before implementation:

- `backend/src/devflow/runtime/validation_applicability.py`
- `tests/integration/test_validation_applicability.py`

This increment consumes the original validation request/capture/result and
registered artifacts without changing them. It returns current applicability
for one original explicit validation scope, separately from the parsed test
outcome and the immutable historical `inconclusive` record. It performs actual
bounded manifest/environment capture with the existing C collectors, checks
original requirements/input revision and explicit rerun relationships, and
preserves every recorded uncertainty. It does not create a new journal,
migration, collector, runner, public route or execution capability.

A1 retains aggregate required-scope selection, Agent acceptance/completion,
HTTP and bootstrap integration. A2 does not infer coverage requirements from
model text or erase `CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT`. The current C
profile therefore remains inconclusive when that uncertainty is present.
Current filesystem observations are non-atomic and carry an observation time;
they cannot be used as a durable completion receipt without A1's final recheck.

B88 repair `34fce81` is complete. A65 files remain with their current writer.

## Construction

```python
service = ValidationApplicabilityService(original_scheduler, original_store)
observation = service.inspect(original_identity, validation_id,
                              requirements_ref=current_registered_requirements)
```

`requirements_ref` is a same-Run registered restricted artifact selected by
trusted composition. Missing records and foreign references refuse without
turning them into storage faults. Registered bytes that are unavailable or
inconsistent fault the original shared health gate. The method does not write
artifacts, records, receipts, Run status or claims and cannot execute a process.
An HTTP/Agent consumer must use its existing retained worker/lifecycle boundary
for this synchronous filesystem work; this increment does not add an endpoint.

The immutable result carries exact validation/call/scope/result references,
parsed `test_outcome`, `current_status`, reasons, observation time and current
input/environment fingerprints. Skipped or expected-failure cases do not become
a passed test outcome. A verified failed report remains visible even if current
applicability is inconclusive. `atomic_snapshot` is always false.

The reader rechecks request/capture/result hash links, original call arguments,
reservation, workspace/policy, registered artifact closure, report nonce/call/
argv/counts and child environments. It uses C's existing manifest/report/
environment validators, then captures current workspace bytes and environment.
Recorded uncertainty is retained. Requirements/context/input changes, pending
or ambiguous reruns, and concurrent business-state changes make applicability
inconclusive; changing immutable records is a storage fault. Explicit same-scope
supersedes relationships preserve history and prevent a pending rerun from
leaving its predecessor current. At most 128 related requests and 64 original
documents (16 MiB each, 128 MiB total) are read; current collection uses the
original bounded selection and limits.

## Verification

Four real Windows approval/process/SQLite cases passed in 103.001s, no skips:
successful report with later input/requirement change and concurrent Run-state
change; actual failed report; malformed report and unavailable registered bytes;
and explicitly registered pending rerun preserving the prior record. The first
success check also passed in 26.541s before additional source-link checks.

The earlier four-case run took 95.893s: three passed, and the attempted completed
rerun hit the old fixture's fixed `approve_process` request key. Production
correctly raised IdempotencyConflict before the second approval/execution. The
final case deliberately covers pending original rerun semantics without adding
another graph/Human fixture or weakening approvals. Completed multi-rerun graph
execution is not claimed by this increment.

Final focused skip and source-state checks passed in 51.992s, including a real
skipped test that is not labeled passed. All five new integration cases passed
in the scoped runs, without skips. Strict normal-import, nonincremental mypy
passed the final module. All test command sessions ended.

Reproduction from the repository root (only rerun for affected changes):

```powershell
.venv/Scripts/python.exe -m unittest tests.integration.test_validation_applicability -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/validation_applicability.py
```
