# Workspace And Session HTTP Integration

Date: 2026-12-07. Owner: A. Contract release: 2.4.0.

## Published Surface

The real desktop bootstrap advertises `workbench.read` and `workbench.create`.
All routes require the original desktop bearer token and strict loopback Host;
Origin requests are refused before reading application facts or observing paths.

| Method and route | Contract | Response |
| --- | --- | --- |
| POST /api/v2/workspaces | Frozen v2 CreateWorkspaceRequest | 201 Workspace |
| POST /api/v2/sessions | Frozen v2 CreateSessionRequest | 201 Session |
| GET /api/v2/sessions | Frozen v2 listSessions | 200 SessionPage |
| GET /workbench/v1/workspaces | workbench-v1 ListWorkspacesQuery | 200 WorkspacePage |

Queries accept only optional `cursor` and `limit`; default 50, range 1..100.
Pages are limited to 1 MiB by the producer and 4 MiB by the discovery codec.
Opaque HMAC cursors bind the original query instance and collection, retaining
the first page's rowid upper bound. New entities appear after refresh. A new
backend instance rejects old cursors with 422 INVALID_WORKBENCH_CURSOR.
Each page uses one read snapshot. Session.current_run is the newest persisted
Run, including terminal Runs, or null; it is not an execution permission.
Pages do not promise that changing Run state is frozen across multiple requests.

Errors use the existing v2 ErrorResponse, with no raw filesystem/SQL exception
text. Duplicate/overlapping workspace roots return 409 WORKSPACE_CONFLICT;
missing workspace returns 404; malformed requests and unavailable roots return
422; protected roots return 403; closed admission/maintenance returns 503.

## Trust And Persistence

`WindowsWorkspaceObserver` consumes the trusted main-process selection. It
rejects relative/UNC/device/volume-root paths, traversal, name aliases and
reparse traversal using the actual WindowsWorkspace adapter. It verifies the
native root identity without enumerating or reading project files. Bootstrap
protects its data directory, Python runtime and installed application/contract
directories, including their ancestors and descendants. The observation is a
registration-time fact; future execution must reverify the persisted identity.

C's main process retains the selected path and identity, binds selection to the
current document, and submits the path itself. Renderer-controlled arbitrary
paths are not registration authority. C52 d7e1f38 supplies this selection
broker; desktop consumption of these new HTTP capabilities is a subsequent C
round. Token possession remains trusted-main authority at the backend boundary.

Mutations join HealthGate.lifecycle before filesystem observation. Health and
maintenance are checked again inside the short transaction and before commit.
SQL/commit faults roll back and broadcast storage_fault. Expected input or
workspace conflicts do not fault health. Closing a socket/server joins the
original worker rather than treating lost response delivery as cancellation.
Read discovery remains available during maintenance without performing writes.

Neither frozen POST has an idempotency key. Do not automatically retry a lost
response. Workspace discovery permits comparison with the retained selection,
but does not prove which request created an existing record. Session titles are
not unique: refresh and let the user select a persisted session, never infer a
successful request from title equality. No rename/archive or draft migration is
added. Migration 0031 only adds the full runs(session_id) index for bounded
latest-Run lookups; it preserves prior rows and identity.

## Evidence

- Six actual HTTP cases: auth/Origin/strict JSON/query rejection, persistent
  creation/discovery, transaction fault/rollback, maintenance races, original
  worker tracking and server close: 5.629s, no skips.
- Eighteen original server/observation plus real CLI cases: 19.959s, no skips.
  CLI uses actual CPython/Windows/bootstrap and both databases, creates a real
  temporary workspace/session, rejects protected/duplicate roots, safely exits,
  and restarts to discover the original facts. It is not an installed Electron
  distribution test. Run creation/control are still absent from the handshake.
- Thirty-one query/real Windows root/registration/codec cases: 4.531s, no skips.
- Final index migration plus ten query cases: 4.220s, no skips, including 30->31
  upgrade and EXPLAIN confirming indexed per-session lookup.
- Independent cross-module review found no blocking issue; three selected
  cases independently passed in 1.746s. C reviewed schema/codec with no missing
  fields for its minimal consumer.
- Root nonincremental strict mypy: 82 entries passed. Contracts check: 27
  schemas, OpenAPI, six immutable baselines and 145 tests passed (3.072s).

Initial local test import used UnitOfWork instead of SqliteUnitOfWork and failed
before collection; it was corrected. The query fixture initially omitted a
terminal formal result and was corrected without weakening invariants. No live
model requests, file edits or tool execution are involved in this round.

## Remaining Delivery

This releases workspace/session backend endpoints only. Run creation/configured
provider admission, production Agent scheduling/control, active desktop shutdown,
machine validation applicability, Git catalog, restore/upgrade/GC and G2-G4
acceptance remain separately gated. No complete A responsibility or milestone
is claimed by these metadata endpoints.
