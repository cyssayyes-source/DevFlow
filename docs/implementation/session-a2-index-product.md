# A2 Local Index Product Consumer

Date: 2026-12-08. New owned module: `runtime/local_index_service.py`.
Tests: `tests/runtime/test_local_index_service.py`. No existing engine,
bootstrap, API router, contract, dependency or other chat file is edited here.

## Root Assembly

Construct one `LocalIndexService(original_database, original_artifact_store)`.
Its initial semantic state is disabled. `status()` returns separate enable
intent, model readiness/error and the pinned T provisioning metadata, including
the 252139978-byte download size and explicit confirmation requirement. It does
not return the local model path. `configure(SemanticSearchSettings(...))` is a
trusted settings operation; execute it in the original retained worker because
model verification reads the pinned local files. Disabled settings do not open
model files or load optional libraries. Enabling without a verified model keeps
the user intent while reporting model-not-ready. There is no hosted fallback,
environment lookup, model download or automatic later provisioning.

An explicitly admitted original index job calls:

```python
prepared = await service.prepare_build(
    original_graph_identity, original_call_id, original_workspace,
    original_index_workspace,
    paths=exact_authorized_paths, scope=original_scope,
    access_guard=current_original_read_and_ignore_guard,
    control=original_execution_control,
    authorize=original_call_recheck,
)
```

`IndexWorkspace` is T's existing workspace id/root identity/execution-workspace
SHA256 DTO. The exact selected paths are caller-owned and bounded to 128 files
and 8 MiB total. The service does not scan a directory or read repository ignore
files. The original trusted access guard applies current ignore policy; the
service additionally applies A's current sensitive-path filter. It reads only
original WorkspacePort snapshots, verifies actual bytes/hash/root/path and
checks the same snapshots again after inference, before artifact publication.
Cancellation joins its original source/publication worker and T joins the
original native inference worker; no file worker is abandoned.

The method returns an immutable, locally signed preparation with snapshot and
manifest artifacts. Neither artifact is readable through the trusted store
until the original result transaction calls:

```python
record = service.register(
    original_uow, prepared,
    recheck=original_gateway_reservation_recheck,
    created_at=original_now,
)
# Commit belongs to the original Gateway/job owner, together with its receipt.
```

The service never commits its own transaction and never creates a scheduler,
authorization table, reservation, result receipt, model step or retry. The
original owner must validate the original Run/call/ToolRef/request/reservation
and current native authorization in both injected rechecks. It must persist
`asdict(record)` in its original result/receipt. A public HTTP request or
serialized callback name cannot confer this capability. The original Gateway
must reuse its result on replay instead of calling build again. Publication
rollback may leave only ordinary unregistered blobs, handled by existing GC.

For each actual query, call `service.query_tools(run_id, workspace,
index_workspace, access_guard=original_guard, control=original_control,
record=committed_record, symbols=True_or_false)`. It reconstructs only the
registered original hash-bound LanceDB snapshot, checks manifest/identity/
profile/revision and invokes T's ordinary `IndexQueryTools`. Symbols can be
enabled independently with no semantic snapshot or model. Query neither builds
nor downloads. Semantic results always mark directory coverage incomplete
because a caller's explicit list is not proof of exhaustive directory scanning.
T still checks every returned hit's current source hash/permission before
returning any source text. Derived index objects hold only bounded in-memory
snapshot bytes between calls; native workers are invocation-owned and drained.

`configure(False)` fences outstanding prepared registrations and future semantic
admission. Availability management and removing future semantic ToolRef exposure
remain the original root's responsibility. Already committed result facts remain
original facts; no old Run or ToolRef is upgraded.

## Verification

Default test module uses real SQLite creation, artifacts and rollback. Its model
and index build return are explicit fixtures; it proves assembly policy and is
not an engine/graph authorization acceptance claim. Eight cases passed in
8.517s, and the added original-reader cancellation case passed in 1.824s, all
without skips. Strict nonincremental mypy passed the new production module.
An initial fixture-only run10.645s had two assertion failures because a
WorkspaceError message was compared with its separate code; code assertions
were corrected and the targeted case passed2.442s.

The explicit optional-engine suite uses actual pinned offline model, Windows
WorkspacePort, LanceDB, SQLite artifact commit/restore and Tree-sitter symbols.
It passed once31.702s and again30.525s after retained file workers and explicit
selection coverage were added, without skips or model downloads. It builds two
real source files, restores only committed registered artifacts, queries actual
semantic ranking and symbols, edits a source and verifies its stale hit is
excluded. The narrow suite reuses T's prior engine evidence rather than rerunning
its full matrix. No paid request or provider credential was accessed.

```powershell
$env:PYTHONPATH='D:\Desktop\python_learn\DevFlow\backend\src;D:\Desktop\python_learn\DevFlow'
.venv/Scripts/python.exe -m unittest tests.runtime.test_local_index_service -v
.venv/Scripts/python.exe -m mypy --strict --no-incremental backend/src/devflow/runtime/local_index_service.py
$env:DEVFLOW_TEST_MODEL_PATH='C:\Users\24586\.codex\tmp\devflow-t-index-model'
& 'C:\Users\24586\.codex\tmp\devflow-t-index\Scripts\python.exe' -c "import unittest; from tests.runtime.test_local_index_service import actual_suite; result=unittest.TextTestRunner(verbosity=2).run(actual_suite()); raise SystemExit(not result.wasSuccessful())"
```

## Remaining Root Work

The service is the backend consumer, not independently exposed build authority.
Root still composes the original admitted job/Gateway, exact tool definitions
and source-bound implementation versions, retained owner, authenticated API/
settings model selection and explicit provisioning UI. No standalone API was
invented here because bypassing the original job would create another execution
path. Download still requires a separate explicitly confirmed management job;
no query will perform it. Publish optional pinned dependencies before enabling
symbols/semantic profiles in the installed distribution. The root supplies the
original guard's ignore policy and final storage-fault propagation.

## Query Bindings And Independent Catalog

`runtime/local_index_bindings.py` supplies `LocalIndexObservation` and
`LocalIndexContext`. `runtime/local_index_catalog.py` publishes the independent
`devflow_local_index` catalog version1 with native.parse_symbols version1 and
native.semantic_search version1, both initially disabled. `parse_symbols` maps
to T's existing `get_symbols`; no engine logic or alternate parser is added.
The digest covers the fixed installed runtime/Gateway/binding/service/catalog,
T engine/worker/query/control/validation sources, local model manifest and the
workspace/artifact implementation sources. Installation never initializes an
optional parser/model, starts a query or grants runtime authority.

The root's precise construction is:

```python
def index_context(identity: GraphIdentity) -> LocalIndexContext:
    # Original frozen config, reservation workspace digest and adopted build
    # receipt are loaded by trusted root composition, never HTTP arguments.
    return LocalIndexContext(identity, original_index_workspace, service,
        authorize=original_run_authority_recheck, record=original_committed_record)

installed = LocalIndexCatalog(database, store).install(index_context, created_at=now)
# Pass installed.bindings through the original ObservationGateway and publish
# its exact ToolRefs through the selected new Run's frozen catalog/exposure.
```

The shared compatibility change is deliberately small: ObservationBinding has
`async_dispatch=True` and `factory_for(GraphIdentity)`, and the original
ObservationGateway calls that observer's ordinary `observe_async(workspace,
arguments, access_guard=..., control=..., limits=...)`. The factory binds the
original GraphIdentity before any context lookup. The existing Executor task
must retain and drain this coroutine using its current stop flag and shielding,
with no new `asyncio.run`, private loop or detached thread. Synchronous misuse
fails immediately. The candidate root owns these two shared changes; this
subtask does not modify their modules.

Each query gets fresh original workspace/guard/control/limits and rechecks the
root's current authority before and after T completes. A changed Run/epoch/root
or missing committed semantic record fails before engine dispatch. Admission
revocation maps only to its exact known ContractError code; storage/integrity
faults propagate to the original owner. Semantic disablement also fences an
already restored query through its current read guard. Source/aggregate/result
bounds are passed into T's existing query consumer. Symbols do not consult or
enable the semantic model. Context selection must include the original ignore
policy through the original Gateway guard; the DTO itself grants no access.

## Explicit Build Job Settlement

`LocalIndexBuildJob` is an independent extender with no call table, claim,
transaction commit or replay logic. Root still needs to select the exact
original `native.build_semantic_index` ToolRef and bounded paths/scope schema in
the shared Gateway; this candidate does not invent a second endpoint or execute
before original reservation/claim.

The minimum original lifecycle is:

1. Original ToolGateway.prepare validates exact ToolRef/schema/current scope;
   original reserve records the call using its ordinary operation/profile and
   exact paths/scope/request hash. Registry/Executor claims that same reservation.
2. Only the admitted original handler calls `await job.prepare(identity,
   call_id, workspace, paths=tuple(arguments["paths"]), scope=arguments["scope"],
   access_guard=original_guard, control=original_control,
   authorize=original_reserved_call_recheck)`. It retains PreparedLocalIndex on
   the original call owner's in-memory document. `job.result(prepared)` is the
   ordinary NativeObservation payload; it does not make snapshot bytes trusted.
3. In ToolGateway's existing final result UoW, after original adopted/lease/
   authorization/availability/input checks and immediately before original
   tool_calls UPDATE/tool_observations INSERT/tool.completed event, call
   `job.settle_in(tx, prepared, identity=identity, call_id=call_id,
   recheck=original_reserved_call_recheck_in_tx, created_at=now)`. This registers
   both prepared artifacts in that same UoW. The original data result contains
   `asdict(record)`; its original succeeded/adopted receipt is the only future
   semantic context selector. No new SQL table or receipt is necessary.
4. If admission/configuration changed, retain the completed original result as
   non-adopted and do not expose the prepared cache. Do not convert a verified
   stopped/finished read-only build into unknown just because its cache was not
   adopted. Storage faults still roll back the complete original final UoW.
   A call with no retained preparation after a crash must follow the original
   recovery decision; do not rebuild or resend inside receipt replay.
5. Root replay returns the original committed tool_calls result before reaching
   this extender. The context provider must verify original succeeded/adopted
   receipt, exact Run/workspace/model profile and registered artifacts. It must
   never accept a renderer-submitted LocalIndexRecord or arbitrary ArtifactRef.

The build job has one real SQLite rollback/commit test with a clearly labeled
original-receipt fixture. It is settlement policy evidence, not full Gateway
prepare/reserve/claim or desktop acceptance. Root owns that final assembly.

## Binding Verification

The final 11 focused binding/catalog/configuration-fence tests passed23.762s,
without skips. They use real SQLite metadata/availability/artifact registration,
disabled/idempotent install, exact schemas, original identity/root/current
authority, delegated guard/control/limits, no private event loop, and original
build-UoW rollback/commit. First10-case run12.413s had two catalog failures:
the draft output schema omitted bounded string types and used an unsupported
pattern keyword. The output schemas were corrected to Registry's existing
bounded subset; the two affected catalog tests passed12.381s, followed by the
final11-case run above. No validation policy was loosened.
Strict nonincremental mypy passed all three new production modules with the
candidate runtime on MYPYPATH and imported dependency diagnostics excluded
(`--follow-imports=silent`). This is the owned-module check; root retains the
combined shared-module strict check after integration.

The explicit optional `tests.runtime.test_local_index_bindings.actual_suite()`
passed one real offline case25.296s without skips: original build/commit,
trusted semantic restore/query and parse_symbols through the new identity-bound
async adapter, actual LanceDB/model/Tree-sitter and original WindowsWorkspace.
No download or paid call occurred. This narrows verification to the new adapter;
the historical T engine matrix was not repeated.

The test process adds the root candidate runtime directory to the package path
only to find its not-yet-merged ObservationBinding/Gateway modules. Production
does not change import paths. The final combined source digest must be installed
from root's integrated source bytes; these hybrid test bytes are not a released
catalog identity. Root must rerun the two short catalog tests after integration.
