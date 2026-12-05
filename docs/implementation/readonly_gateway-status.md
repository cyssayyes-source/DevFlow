# Read-only Gateway status

## Round 10: native catalog and output envelope

Implementation and verification are complete in the assigned six paths only.
No commit made. Ready for parent review and integration.

Composition API:

```python
catalog = NativeReadCatalog(database, shared_store)
installed = catalog.install(created_at=timestamp)
# installed.snapshot: ToolCatalogSnapshot; installed.tools: exact ToolRefs
# installed.bindings: tuple[NativeReadBinding, ...]
metadata = catalog.metadata
```

The caller holds the data-directory lease. The shared store needs the actual
SqliteCatalogArtifactRegistry, as in the existing composition. Catalog owner and
catalog ID are devflow_native_readonly; initial catalog/tool version is 1.
Only native.list_files, native.read_file and native.search_text are installed.
Installation uses CatalogArtifactManagement, SqliteToolMetadata, C ToolRegistry
and the shared LocalArtifactStore. Definitions and schemas compile before their
registration UoW. File publication and content verification remain outside UoWs.
Definition registration is immutable and defaults to disabled revision 1.
There is no implicit execution grant or auto-enable method. Explicit trusted
management can use existing metadata.set_availability with CAS and evidence.
Reinstall preserves existing enabled/revoked state and audit history.

Content-hash/size/owner lookup reuses the exact committed artifact reference,
followed by actual byte/hash verification. The publication transaction rechecks
the lookup before inserting. Interrupted installations may leave harmless
committed catalog material or unpublished blobs; retry reuses committed content.
Exact ToolRefs and catalog snapshots remain stable across manager/SQLite restart.
Returned dictionary references are copies; bindings and stored snapshot are immutable.

Handler keys are fixed devflow_native_<operation>_v1. Implementation digest
binds declared native/envelope versions and SHA256 of the trusted packaged
runtime/tools.py, tools/readonly.py and infrastructure/workspace/windows.py.
There is no configurable import or filesystem path. Changed implementation bytes
cannot replace an already registered same-version definition; a later release
must deliberately introduce a new version. This is conservative: unrelated edits
within these implementation files also require a version change for deployed catalogs.

Every completed native call now publishes this fixed, closed data_ref document:

```json
{"data":{"path":"hello.txt","start_line":1,"lines":["first"],"sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","encoding":"utf-8"},"error_code":null}
```

```json
{"data":null,"error_code":"FILE_NOT_FOUND"}
```

The trusted handler enforces successful data is an object and validates the
frozen native data schema before wrapping it; failed/cancelled results always
contain null data and the same error_code as the CompletedResult. Actual C
ToolExecutor still validates all completed data_ref bytes against the immutable
registered output_schema. Nullable schema fields do not permit null successful
observations. Unexpected native errors, corrupted data or invalid results remain
unknown and retain the active slot. C NativeObservation/ToolDefinition unchanged.
The handler's shielded worker-await now catches known native errors before
reading the completed task result. Previously the await itself could raise and
bypass the intended failure conversion, even with a compatible output schema.

Inline schemas follow native argument/output bounds (path 1024, cursor 2048,
list 1000, lines 2000, matches 500; line number supports safe JSON integers).
The generic schema subset cannot express path/hash regex; the existing frozen
native validator and actual Windows path guard continue to enforce those rules.
Result cap is 262144, while native observations keep C's 220000 cap, leaving
envelope headroom. Argument cap 16384, artifact cap 1048576; cooperative timeout
30 seconds for list/read and 60 for search. No process/write authority added.

## Existing Gateway behavior retained

ReadOnlyToolGateway uses exact composition bindings and real C adapters.
prepare checks Run policy, fixed catalog, schema, source artifact, root identity,
current input/context and allowed paths. execute commits planned/reserved/started
facts before I/O and publishes verified result/evidence/observation/events atomically.
There is no UoW across native work. The application loop does not run C's
synchronous artifact/schema operations. Repeated cancellation retains the worker
until it has stopped. result reuses persisted facts even after tool revocation.

NotStartedResult is A's internal disposition for proven non-entry. It is separate
from C's AdapterResult, carries exact ToolRef and nullable reservation evidence,
and does not bypass C output validation. Pause/input/maintenance after reservation
allow the current operation to settle; current stop/health/identity/policy still
gate physical entry. Late input prevents adoption. Adoption requires the lease,
healthy backend, deadline, current context/epoch and no pending business wait.
Unknown execution keeps the active slot and never auto-replays.

## Remaining integration

- Root composes the catalog into bootstrap; installation alone grants no tool access.
- Run public projection/generic ToolCall wire mapping remains root's ownership.
- Provider-call/group/role/plan business provenance must be established by A/B
  before this Gateway receives its immutable same-Run source artifact.
- Sensitive/system paths remain deny-only; no sensitive-path approval exists here.
- C authenticated list cursors are per live Run native adapter and expire on restart.
  A stale cursor produces a validated failed observation and must restart pagination.

## Verification

Existing runtime/integration fixtures now install the real
production catalog and explicitly enable it for those tests. Added tests cover
default-disabled install, exact references/manifest, restart idempotency and
availability preservation, defensive copies, implementation conflict, corrupt
catalog bytes, schema bounds, missing file/precondition failure, corrupt success
and error body, actual cooperative cancellation and released/retained slots.
The existing Windows two-page cursor and all earlier gateway regressions remain.
Python 3.12 and 3.13: 38 tests each pass without skips (7 catalog, 24 runtime,
7 integration), through actual SQLite/ArtifactStore and Windows native handles.
The strengthened corrupt-body test also passes in isolation, proving rejection
of an integrity-valid body that violates the registered output schema.
Strict no-incremental mypy passes both production modules. git diff --check passes.

Commands:

```powershell
.venv/Scripts/python.exe -m unittest tests.runtime.test_native_catalog tests.runtime.test_tools tests.integration.test_readonly_gateway -q
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/native_catalog.py backend/src/devflow/runtime/tools.py
.venv-contracts/Scripts/python.exe -c "import sys,unittest; sys.path.insert(0,'backend/src'); unittest.main(module=None,argv=['unittest','tests.runtime.test_native_catalog','tests.runtime.test_tools','tests.integration.test_readonly_gateway','-q'])"
```

Owned files: runtime/native_catalog.py (new), runtime/tools.py,
tests/runtime/test_native_catalog.py (new), tests/runtime/test_tools.py,
tests/integration/test_readonly_gateway.py, and this status document. No public
schema, C/B implementation, migration, bootstrap, dependency or CI files edited.
