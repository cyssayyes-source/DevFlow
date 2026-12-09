# Formal unittest Acceptance Integration

Owner: A2 main_handoff_review. Implementation and focused verification complete
in the product integration candidate; root owns normal-entry execution assembly.
Only `runtime/finalization.py`, new `runtime/workspace_validation.py`, the new
validation-policy migration, focused tests and this document are owned here.
Root retains execution_owner, bootstrap, tool_cycle, run_driver and CLI edits.

The actual A108 migration 0045 (`499b554`) is integrated through `3b782f3`.
Migration `0046_workspace_validation_policies.sql` is now in the normal contiguous
production migration sequence. No missing-number workaround is used.

## Assembly Hooks

`WorkspaceValidationPolicies(original_scheduler, original_store)` is the trusted
configuration/freeze capability. `configure(workspace_id, tuple[UnittestScope,...],
expected_version=..., idempotency_key=...)` uses exact previous-version comparison
and an original durable command receipt. Empty scopes explicitly disable required
validation for future Runs. `current(workspace_id)` returns complete trusted
configuration. No renderer or model input should directly construct these DTOs.

`UnittestScope` mirrors the original ValidationRequest options without a
caller-supplied requirements reference. `UnittestScope.module("tests.test_example",
executable=..., selection=..., environment=..., report_directory=...)` selects one
module file through the existing unittest discovery runner; ordinary scopes use
explicit discovery directories/patterns. Input roots/exclusions and environment
coverage remain explicit and bounded.

Call `policies.freeze_run(run_id)` after original Run creation and before
`scheduler.schedule(run_id)`. It registers a restricted same-Run requirements
artifact and immutable policy selection. Replay returns the original selection;
later configuration cannot alter it. The original freeze is mandatory for a
workspace that has configured a policy. Existing Runs at migration time are
explicitly retained as no-policy compatibility Runs.

Use `policies.frozen(run_id).requests()` to obtain the exact original
`ValidationRequest` templates. Execute each through
`gateway.prepare_validation(identity, call_id, original_process_tool, request,
based_input_seq=..., context_revision=..., source_ref=original_registered_source)`
and the existing plan/HITL/execute path. Select a fresh call only for an explicit
execution/rerun. An original result retry uses original journal settlement and
never creates another process. A deliberate rerun uses `dataclasses.replace` on
the frozen template with its exact `supersedes_id`.

Important assembly boundary: the existing `ToolCallVerifier` also requires the
original role mapping's exact arguments to match Gateway arguments. The trusted
validation request generates its nonce/argv during `prepare_validation`, so root
must register that exact original generated mapping before consuming its approval.
A model-supplied `process.execute` string or a copied source reference cannot
stand in for this mapping. This increment does not bypass that verifier or create
an alternate process execution route.

`RunFinalizer(..., validation=policies)` consumes the original service. Omitting
the optional parameter constructs it from the exact finalizer scheduler/store,
so existing RunDriver construction also enforces persisted policies. The finalizer
retains/joins its bounded collection worker on cancellation, checks the original
receipt before any collection, and rechecks Run/configuration plus original
validation request/call/result metadata in its terminal transaction. Required
scopes must aggregate to `passed`; `failed`, `inconclusive` and `not_run` refuse
with `COMPLETION_VALIDATION_<STATUS>` and preserve Run/claim. It never launches a
test or resolves approvals while completing.

The same terminal transaction registers the complete restricted assessment
artifact, inserts immutable `run_validation_assessments`, writes Run
`validation_status`, publishes `run.finished`, stores the original completion
receipt and releases the claim. The terminal evidence links that assessment.
Later applicability queries remain separate observations. Old/no-policy Runs
complete with `not_run`. Reconfiguration cannot overwrite a frozen selection.

The C uncertainty `CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT` is preserved, and the
original `ValidationRequirementsService`/`ValidationJournal` are unchanged. A
normal current-environment successful unittest report may therefore remain
inconclusive and cannot satisfy required acceptance. Synthetic passed fixtures
only verify policy and transactions; no machine passed result is claimed.

## Verification

Normal bundled migration initialization (including actual 0045) passed the
combined 14 tests in 468.636s without skips: eight policy/worker tests, three
new actual graph/finalization tests and three original finalization regressions.
The actual schema-45-to-46 upgrade compatibility test passed separately in
1.985s. After the final scope bounds change, all eight policy/worker tests
passed again in 11.824s. No unaffected historical long matrix was rerun.

```powershell
python -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in ("tests.runtime.test_workspace_validation","tests.integration.test_validation_finalization","tests.integration.test_run_finalization")); result=unittest.TextTestRunner(verbosity=2).run(suite); sys.exit(not result.wasSuccessful())'
python -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/workspace_validation.py backend/src/devflow/runtime/finalization.py
```

Strict normal-import/nonincremental typing passed both production modules.
Focused whitespace checks passed. All command sessions and test workers ended.
No file was staged or committed by this subtask. Root must retain the original
Run/source/ToolCallVerifier mapping, expose trusted configuration through its
owned normal CLI/bootstrap path, freeze before schedule, attach the original
ValidationJournal to ProcessJournal and perform a real normal-entry approved
validation Run. Those product execution steps are not claimed by these tests.

## Workspace Settings API

The follow-up adds `contracts/workspace_validation_v1.py` and
`schemas/workspace-validation-v1/settings.schema.json`, plus
`api/workspace_validation.py`. Root owns HTTP mounting and capability publication:

```python
from devflow.api.workspace_validation import (
    CAPABILITY, WorkspaceValidationApi, is_workspace_validation_path,
    workspace_validation_error,
)
api = WorkspaceValidationApi(original_session, execution_owner.validation_policies,
                             owner=execution_owner)
# Advertise CAPABILITY (workspace-validation.v1) on the original desktop session.
# Route is_workspace_validation_path(path) to api.response(...).
# Encode errors with workspace_validation_error(error).
```

Both paths require the original Bearer session and current instance ID, a POST,
no query and no Last-Event-ID. `POST /workspace-validation/v1/get` consumes
`GetRequest {instance_id, workspace_id}`. `POST /workspace-validation/v1/configure`
consumes `ConfigureRequest {instance_id, workspace_id, expected_version,
idempotency_key, scopes}`. The first expected version is null; later edits must
name the exact previous version. All nested scope/environment/limit fields are
explicit and reject unknown keys. A module file is represented by its explicit
discovery directory and exact filename pattern, e.g. `start_directory=tests`,
`pattern=test_example.py`, `top_level_directory=.`. The executable must be an
absolute trusted local interpreter path. No source/artifact reference, argv,
approval or execution flag is accepted by this settings route.

The codec accepts at most 1 MiB request bytes and 1 MiB + 8 KiB response bytes;
the server must use `MAX_REQUEST_BYTES` for this path's body read bound.
The optional original Owner retains control work, and the API always joins its
own worker before propagating cancellation. Authentication, capability, instance
and route shape are checked before any settings access. Storage failures fault
the original health gate; version/idempotency conflicts remain ordinary 409s.

`SettingsResult` contains contract/instance/workspace IDs and `record`, which is
null for an unconfigured workspace. An existing record contains immutable
`workspace_id`, `version`, canonical policy `sha256`, complete `scopes` and
`created_at`. A save replay returns its original historical record even after a
newer version exists. Empty scopes explicitly disable required validation for
future Runs. Unconfigured/no-policy Runs still report `not_run` through the
existing Run projection; settings do not fabricate a Run validation status.

`AgentExecutionOwner` now constructs `validation_policies` from its original
scheduler/store and calls `validation_policies.freeze_run(run_id)` immediately
before the unchanged `scheduler.schedule(run_id)`. Other Owner hunks belong to
root. Root still owns attaching `ValidationJournal` and exact original process
mapping/approval; the settings API does not supply execution authority.

Follow-up verification: all 14 contract/API/original-owner-start tests passed
in 19.580s without skips. They cover duplicate JSON/byte/numeric bounds, complete
DTO parsing, immutable record hashes, original authentication/instance/data domain,
no execution side effects, ordinary 409 conflicts, stopped admission, joined
cancellation, storage fault projection, exact freeze-before-schedule ordering and
freeze refusal without scheduling/model dispatch. The final artifact-store-domain
guard passed its focused test in 1.958s. Strict normal-import/nonincremental mypy
passed the API, codec and complete current execution_owner (3 production files).
The first 14-test run exposed an API exception classification bug: idempotency
conflict was treated as storage failure. It was fixed with an explicit exception
branch; the regression now asserts the original health remains healthy.
