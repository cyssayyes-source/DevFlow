# Local Index Management Delivery

Date: 2026-12-08. Candidate only:
`C:/Users/24586/.codex/worktrees/a2-product-integration/DevFlow`.
No stage/commit, no real model download, no paid call. Root owns catalog,
Gateway, execution owner, bootstrap/server and existing desktop offline-model UI.

## Root Construction

```python
service = LocalIndexService(original_database, original_artifact_store)
management = LocalIndexManagement(
    service, original_data_directory / "local-index",
    require_held=original_lease.require_held,
)
api = LocalIndexApi(original_desktop_session, management, owner=original_owner)
```

Construct/reopen management under the original data-directory lease before
admission. Initialization reads only its restricted settings file; default-off
initialization does not open a selected model or start network work. An enabled
persisted setting verifies its pinned existing model and optional engine profile
through the existing service, without downloading or repairing anything.
Original session runtime/database/lease and optional owner are checked by API.
The management constructor must receive the original bound `lease.require_held`
method, not another data domain or an opaque approval from renderer state.

Root adds `local-index.v1` to the authenticated session capability list and
dispatches `is_local_index_path(path)` to:

```python
await api.response(method, path, query, authorization, body, last_event_id)
# Translate ordinary exceptions with local_index_error(error).
```

All routes are POST, with no query or Last-Event-ID. Existing server Host/Origin,
body-size, Bearer and no-store handling remains unchanged. This module has no
standalone listener. Root must bind it to that original server/session, retain
the original owner's control tasks through shutdown, and advertise the capability
only when this complete composition exists.

| Route | Request kind / extra fields |
| --- | --- |
| `/local-index/v1/status` | StatusRequest: instance_id |
| `/local-index/v1/set-enabled` | SetEnabledRequest: instance_id, enabled, expected_settings_revision |
| `/local-index/v1/select-model` | SelectModelRequest: instance_id, native_selected_path, expected_settings_revision |
| `/local-index/v1/download` | DownloadRequest: instance_id, confirmed=true, expected_settings_revision |
| `/local-index/v1/cancel-download` | CancelRequest: instance_id |

Responses use `StatusResult` with contract_version, original instance_id and
status. Codec: `contracts.local_index_v1.local_index_{from,to}_json`. The status
separates enable intent, model readiness/error/profile, selected-model presence,
settings/configuration revisions, pinned provisioning metadata and download
phase/file/received/total/error. It never includes a local model path. Mutations
use exact integer settings-revision CAS; stale instance, stale revision, busy
management and malformed/extra request fields fail before changes.

The desktop main process must open its original native folder/weight-file chooser
for select-model and send only its result as native_selected_path. Renderer IPC
must be a choose command without a renderer-selected path/URL/destination. Main
must present the backend metadata's model name and 252139978-byte size and obtain
explicit native confirmation before sending confirmed=true. This authenticated
main-management field is not a per-Run confirmation proof. Enabling or selecting
never creates a Run, updates a frozen Run/profile, grants model/tool execution,
sets ToolRef availability or admits a source scan. Root retains those original
authorization/profile/availability responsibilities. Symbols remain independent
of semantic model readiness.

## Download And Persistence

`LocalIndexDownloader` takes only a trusted fixed private directory, the original
lease callback and an optional trusted test transport. There is no request URL,
repository, revision, filename, destination or network credential parameter.
Default transport starts only at huggingface.co for T's exact packaged manifest
repository/revision/six filenames. HTTPS redirects are limited to three and the
fixed approved Hugging Face CDN host set. URL credentials, custom ports,
non-HTTPS and arbitrary hosts are rejected. Environment proxies are disabled;
no token, provider key, hosted embedding fallback or auto-retry is used.

Every file has exact Content-Length when supplied, a streaming hard size cap,
SHA-256 and final companion-set verification. Reads are 64 KiB, socket timeout
at most10s and management job deadline at most1800s. Cancellation checks the
original control and original event before/after each read. A cancelled caller
sets that event and joins the same reader task before returning; no I/O thread
is abandoned. Successful bytes enter a uniquely named private staging directory
and become visible by one same-parent rename only after all six files verify.
Model verification reuses T's `locked_model`, retaining original native handles
against write/delete/reparse while checking the pinned files. No T engine code
is changed.

Existing final directories are only verified/reused offline; they are never
overwritten or removed. Failed/cancelled stages are removed only if they are
recognized private staging directories containing the fixed ordinary unaliased
files. Unknown content is preserved and fails closed. Startup recovers only
recognized incomplete stages offline and never resumes network work. A complete
verified cache can survive cancellation after file publication, but it is not
selected unless the final atomic settings commit completes. Once that management
commit has completed, a later cancel is a no-op and the completed fact stays ready.
Failed new provisioning preserves the previous selected model and enable intent.

Settings are private inherited-DACL `local-index/settings.json`, at most16 KiB,
schema-tagged and exact-field validated. Writes use exclusive same-directory
temporary files, fsync and atomic replacement. Failure before replacement keeps
the prior JSON/in-memory setting. No new SQL table, authorization ledger, Run
receipt or dependency/lock modification is introduced.

Download/status/control workers remain retained by the original owner when
provided. Status and cancel routes can observe the retained job. Root's existing
HTTP client may use a long download request plus separate status polling/cancel;
it must not resend a confirmed command after an uncertain connection without
first reading current status/revision.

## Original Gateway And Receipt Integration

Root's existing ObservationGateway accepts `index_build=LocalIndexBuildJob(...)`
and `index_build_tool=exact_original_build_tool`. The independent candidate
catalog now contains native.build_index alongside parse_symbols and semantic
search, all initially disabled. Root decides combined catalog versions; no
combined version was changed here. The exact build arguments are scope, paths
(1..128 explicit relative paths), max_files(1..128). Original preflight must
check len(paths)<=max_files and retain the original read/ignore guard. The job
also enforces aggregate source8 MiB, snapshot12 MiB and manifest1 MiB bounds.

The existing original lifecycle is unchanged:

1. Prepare resolves exact catalog/ToolRef/schema/profile and current original
   Run/workspace authority. Original ToolGateway.reserve and Executor.claim
   remain mandatory; management or the model directory cannot replace them.
2. The original async handler invokes `job.prepare(identity, call_id, workspace,
   paths=..., scope=..., access_guard=..., control=..., authorize=original_basis)`
   and retains `_index_prepared` on its original call document. Return
   `job.result(prepared)` as the ordinary native observation.
3. Only in the original adopted final-result UoW, before tool_calls outcome,
   tool_observations and tool.completed are committed, invoke
   `ObservationGateway.settle_in(tx, doc, recheck=original_reserved_basis,
   created_at=now)`. It registers both original prepared cache artifacts in that
   same UoW. No separate cache receipt/table/commit is created.
4. Receipt replay returns original tool_calls result before build dispatch.
   Missing retained preparation after a crash follows original recovery;
   it never authorizes rebuilding/resending. Unadopted or config-revoked caches
   are not selected, and storage failure rolls back the original final UoW.

`LocalIndexReceiptReader(database, service, exact_build_tool)` supplies:

```python
provider = reader.context_provider(
    workspace_for=original_index_workspace_for_identity,
    authorize=original_identity_authority_recheck,
)
# LocalIndexCatalog.install(provider, created_at=...) / LocalIndexBuildJob(provider)
```

It loads only original succeeded/adopted observe calls for that exact ToolRef,
verifies request digest/profile/identity/outcome/data registration/manifest/
workspace and both registered cache refs, and returns the original record.
It never builds, downloads, falls back to another record on corruption or accepts
a renderer's record/ArtifactRef. `context_provider` uses the candidate
LocalIndexContext.record_reader lazy callback: parse_symbols needs no semantic
receipt read. Root must retain this field or supply an equivalent lazy context
boundary when taking over bindings. The original workspace DTO must use the
original reservation execution_workspace_ref SHA-256, not a guessed root hash.

Before root transferred catalog/bindings ownership in the latest instruction,
this child had added the independent build ToolRef/schema/sentinel observer and
LocalIndexContext.current_record/record_reader in those candidate files. Those
edits remain in place and are not reverted. No more writes to those files were
made after that transfer. Root owns their final integration. The independent
catalog test now expects all three tools and checks the build sentinel remains
an original-Gateway-only handler. This child never changed tools/Gateway/Owner/bootstrap,
native_agent_catalog or desktop files.

## Verification

Management/download fixtures use six tiny local byte streams under the real
Windows private-directory/locking/atomic-publication code and real SQLite.
No fake test selects or downloads the real252 MB model. The real model at
`C:/Users/24586/.codex/tmp/devflow-t-index-model` was only selected/verified,
enabled, disabled and reopened offline in one explicit optional test: passed
1.395s, no skips and no transport invocation.

The initial10 management tests passed7.137s; initial9 API tests passed5.046s.
After reusing T's native locked-model verification, one test still expected only
OSError for a preexisting incomplete model; T correctly returned its explicit
ContractError. That assertion was broadened to accept the documented refusal,
without changing production acceptance or deleting existing data. The failed
19-case run11.782s is not counted as final acceptance.

API tests use the real original DesktopSession handshake/Bearer and lifecycle/
lease/data-domain checks, not a fake authenticated DTO. They exercise default
status, enable intent, exact instance/capability/revision, forbidden request
shape, no arbitrary URL/destination, known errors without path/token echoes,
original health faulting and cancellation joining. Server mounting and desktop
main/native UI integration belong to root and are not claimed by this module.
Receipt tests use explicitly labeled terminal SQL source fixtures to verify the
reader's adopted/registration/workspace checks. They do not prove original
Gateway prepare/reserve/claim; root retains that final integration test.

Final management/receipt/API suite:25 tests passed16.192s, no skips. Final strict
nonincremental mypy passed the four new production modules, with imported
dependency diagnostics excluded (`--follow-imports=silent`). Root retains the
aggregate shared-module strict check after composing its Gateway/catalog changes.
The two independent three-tool catalog registration/schema tests passed14.266s
without skips on the actual candidate source bytes. New-file whitespace checks
passed. No command remains running.
