# Run Creation Intents

Date: 2026-12-07. A54, internal creation capability only.

## Scope

The user selected native confirmation of the model, workspace and budget for
each Run. This increment persists the exact preparation and atomically creates
one queued Run after a trusted caller attests that confirmation. It does not
display a dialog, expose a generation HTTP route, resolve a credential, start a
driver, or enforce a consumed grant at model/tool send fences.

`RunCreationIntentService(runs, profiles, owner, *, clock=...)` requires the same
business database, an actual registered `BackendOwner`, and a `RunService` with
the shared HealthGate. The existing A53 owner constructor and test fixture are
unchanged. Old internal `create`/`create_profiled` paths remain internal and do
not become generation authorization.

## Internal API

```python
intent = service.prepare(session_id, request, idempotency_key=original_key,
                         confirmation_scope=original_native_document, ttl_seconds=300)
run = service.confirm(intent.id, digest=intent.sha256,
                      confirmation_scope=original_native_document,
                      confirmation_id=original_confirmation)
resolution = service.resolve(intent.id, digest=intent.sha256,
                             confirmation_scope=original_native_document)
resolution = service.revoke(intent.id, digest=intent.sha256,
                            confirmation_scope=original_native_document)
```

The frozen intent contains canonical UTF-8 bytes and their SHA256; `document()`
returns a detached parsed value. It binds the version, original backend and
storage identity, native scope, Session, command key/body, full prepared
configuration/profile/root/tool revisions, ordered source message snapshots,
and creation/expiry times. Preparation does not refresh an existing intent or
extend its lifetime. TTL is a trusted integer from 1 through 300 seconds.

The caller must actually own and retain the native document scope. A scope,
digest or confirmation string supplied by a renderer is not proof of a native
dialog. No public transport or durable main-process broker is provided here.

`confirm` accepts no replacement request or profile. It re-observes the native
root and catalog outside the write transaction, then rechecks the original
backend, stored provider/tool availability, source eligibility and exact source
bytes inside the transaction. The original time window is checked again after
staging the Run. The creation core `_create_in` never commits independently.

Migration 0032 reserves `(session_id, idempotency_key)` for the intent. Ordinary
creation cannot take that key, including after consumption/revocation; its
caller must use the original intent's resolution path. A prior ordinary
receipt cannot be adopted into a new intent. The consumed record, immutable
Run configuration, original input/message, events and creation receipt commit
together. A confirmation identifier is single-use within its original backend
and document scope. No existing Run is backfilled with confirmation.

`resolve` is receipt-only and uses a read snapshot. An expired/revoked unused
intent returns its original state and no Run; it never creates on absence.
Consumed intents verify the exact receipt hash, configuration and input binding
before returning the original creation response, not a current Session guess.
This remains readable after configuration revocation or backend replacement
when trusted composition supplies the exact retained scope/digest. An unused
intent from another backend cannot be confirmed. A repeated confirmation with
the original confirmation ID is also receipt-only after consumption.

`revoke` withdraws only an unused intent and races confirmation in the same
SQLite write order. A consumed intent returns `RUN_CREATION_ALREADY_CONSUMED`;
this API does not stop or revoke an executing Run. A56's separate
[RunAuthorizationService](run-authorization-status.md) now couples consumed
authority withdrawal to the original cancellation transaction and checks the
Gateway send/physical-claim boundaries. Public grants and native main lifecycle
remain subsequent integration work.

## Verification

`tests.runtime.test_run_creation_intents` uses real SQLite, saver, directory
lease and a captured/registered Windows backend root. The workspace observation
and catalog are the established creation fixture; no SDK/provider requests or
secret reader exist in this suite.

Sixteen new cases cover immutable preparation, same-intent concurrent confirm,
single confirmation reuse rejection, exact expiry and expiry during creation,
revoke between preflight and transaction, ordinary-key conflicts, source
deletion/version changes, native root/provider/tool changes, message/receipt/
consumption failure rollback, lost-response replay, service/backend replacement,
read-only missing-receipt refusal, maintenance and actual source SQL/OS faults.
The 15-case pass before the final corruption test took 33.690 seconds; the final
corruption and source OS cases passed in the targeted follow-up.

The 31 existing creation/profile/health cases plus the corrected source case
passed together in 26.728 seconds. The v31 migration case checks retained
Workspace/Session/Run rows, no fabricated intent and idempotent reinitialization;
the old workbench migration now asserts its minimum supported version instead
of assuming no future migrations. Four architecture tests and both changed
production modules' nonincremental strict mypy checks are also exercised.

Independent review reproduced two defects in the candidate: original backend
`lstat` OSError left health healthy (2.702 seconds), and an oversized corrupt
stored intent was treated as a normal request refusal (3.181 seconds). Both now
produce source `StorageError`, with permanent tests. Input validation/refusal
still does not mark the database faulty.

Initial failures are retained here: the in-progress key helper briefly selected
`state` while migration 0032 used `status`, interrupting B72's shared-tree setup;
this was fixed and six legacy gate/creation cases passed in 5.003 seconds. The
first test round tried to supersede a standalone user message through a Run-only
repository method (16 discovered cases, one error, 20.506 seconds); its direct
superseded mutation also correctly failed the standalone-message SQL constraint
(14 cases, one error, 27.105 seconds). The final source refusal uses deletion,
while a separate version-change test verifies exact comparison. The migration
fixture initially used a graph thread ID outside the existing invariant and was
corrected without changing that invariant.

Final nonincremental strict mypy passed for both changed production modules.
An intermediate normal-import run reported an in-progress T-owned registry
`no-any-return`; T corrected its own annotation before the final pass. A did not
modify or include that file. All 53 distinct selected creation, migration and
architecture cases above passed across the recorded commands.

No public capability, frozen contract, dependency, shared installed package or
paid request changed. This is not full generation authorization or G2/G3/G4.
