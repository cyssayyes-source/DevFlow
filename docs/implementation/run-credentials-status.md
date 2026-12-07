# Confirmed Run Credentials

## Scope

A59 adds a single-install memory credential source to the original
AgentExecutionOwner. This is a prerequisite for native desktop generation,
not a published HTTP route, a native dialog, a default Provider selection or
an installed execution capability. Bootstrap still uses its existing
metadata-only composition. No real credentials or paid requests were used.

C's technical review confirmed that the existing main-only authenticated
loopback HTTP transport can carry a dedicated bounded secret request under
the current controlled_local threat model. A new fd4 RPC is unnecessary.
Startup HMAC authenticates Listening; individual HTTP requests use the existing
Bearer token, not per-request HMAC or OS peer authentication. The future route
must remain independent of RunControlBroker, whose retained command bodies may
be sent back to the renderer. Existing body capacity stays at 16 KiB.

## API And Ownership

`RunCredentialStore(scheduler, intents)` requires the exact original registered
backend and the same business database and health gate. Installation is an
internal trusted-native capability:

```python
credentials.install(
    intent_id,
    digest=original_digest,
    confirmation_scope=original_document_scope,
    confirmation_id=original_confirmation_id,
    secret=SecretValue(value),
)
```

Only a consumed native intent whose exact receipt still matches one queued,
epoch-zero Run can receive a secret. Prepared/revoked/foreign intents, changed
scope/digest/confirmation, already-started Runs and changed Provider bindings
are rejected. A secret is 1..4096 printable non-space ASCII bytes, using the
existing redacted, non-serializable SecretValue. Installation does not read an
environment variable, create a Run, schedule a claim or start a driver.

The existing command receipt table stores only the original intent/digest,
scope/confirmation, Run/profile hash, backend identity and random memory
store/slot identifiers. Neither the secret nor its hash enters request_digest,
SQLite, artifacts, checkpoints or events. This non-secret receipt makes the
installation single-use after memory is lost. A replacement store reports
`unavailable`; it cannot reinstall or start by presenting the old intent.
There is no database migration or backfill of authority into historical Runs.

The original store holds at most 64 secrets, aligned with retained execution
slots. It exposes `credentials(FrozenModelDispatchSpec)` for the owner only.
Resolution binds the exact Run and original Provider/model/profile/catalog,
capacity, request limit, streaming and estimate policy. Two Runs using the same
credential_ref retain distinct entries. BoundModelCredentials still verifies
the original ModelBinding, and PersistentCredentialResolver still checks the
current full Provider configuration before and after the memory read.
Original native authorization and persisted installation bytes are rechecked
before revealing the value. Gateway admission/send/adoption fences remain
independent and continue to enforce revocation.

`AgentExecutionOwner(..., credential_store=store)` is mutually exclusive with
the old internal `secret_reader` argument. The store must share its exact
scheduler and RunService. Missing memory rejects a new start before claim,
driver, attempt or HTTP creation. Existing internal SDK fixtures can keep
their original explicit secret_reader; no implicit fallback exists.

`state(run_id)` is a secretless local-memory description: `absent`, `installed`,
`blocked` or `unavailable`. It is not execution authorization. Creation resolve
and confirmation replay remain receipt-only and do not install/start anything.

Owner stop/storage fault permanently blocks new resolutions without dropping
the original value. Original model cleanup, including joined credential
threads and delayed transport close, remains owned. Only successful local
drain releases all blocked entries; terminal handle release drops that Run's
entry after its original driver cleanup. The persisted non-secret receipt is
retained, preventing late uploads from recreating the slot. These are reference
lifetime guarantees, not physical erasure of JS/Python/HTTP/SDK string copies.

## Verification

The runtime tests use real business/checkpoint SQLite and a registered Windows
BackendOwner, with an existing fixed-profile fixture. They exercise native
confirmation, distinct same-reference Runs, full dispatch substitution,
configuration revocation after a read, original receipt corruption, failed
credential commit and late install after scheduling. The original creation
receipt remains readable after credential installation fails. Persistent
tables and artifact bytes are checked for the secret and its SHA-256.

The three integration tests use the actual AgentExecutionOwner and original
services. One confirms that unavailable memory refuses scheduling and that
receipt reads do not start work. The other reaches one actual offline SDK HTTP
request, blocks original transport close, cancels a passive shutdown waiter,
then completes original cleanup and formal cancellation. The third withdraws
the original queued authorization and verifies that it cannot start. No fixture secret
reader is called; one original HTTP/close and original claim/receipt remain.

```powershell
.venv/Scripts/python.exe -m unittest tests.runtime.test_run_credentials tests.integration.test_run_credentials -v
.venv/Scripts/python.exe -m unittest tests.integration.test_execution_owner.ExecutionOwnerTests.test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts tests.integration.test_execution_owner.ExecutionOwnerTests.test_composition_rejects_other_store_and_unregistered_or_missing_original_owner tests.integration.test_architecture -v
.venv/Scripts/python.exe -m mypy --strict --follow-imports=normal --no-incremental backend/src/devflow/runtime/run_credentials.py backend/src/devflow/runtime/execution_owner.py
```

The first complete new-suite verification passed 11 tests in 40.046 seconds,
with no skips. Independent review then reproduced a malformed persisted
Provider endpoint escaping as ValueError while health stayed healthy
(2.162 seconds). The current-configuration checks now classify semantic source
decoding failures as StorageError without converting legitimate revocation or
version changes into storage faults. Three permanent cases cover install,
pre-read and post-read corruption; these and the valid-revocation control were
verified in 9.483 seconds without skips. Independent reproduction of the
original window passed after the fix in 2.948 seconds, with no remaining
concrete finding in the reviewed scope. There are 14 new tests in total. The two
existing construction tests and four architecture tests passed in 12.825
seconds. Both production modules passed strict type checking. The first
integration run had one passing test and one post-cleanup assertion failure:
it confused the driver's local `stopped` result with the separately persisted
business `cancelled` status. The corrected case asserts both independently;
no production cancellation semantics were changed.

## Next Boundary

The dedicated native prepare/confirm/start HTTP coordinator must retain its
actual confirmation worker across client disconnect/cancellation. Pending
secret bytes must not be added to a durable intent, command body or generic
trace. After confirmation commits, start failure or reply loss must preserve
the original Run receipt. Status/resolve must be secretless and cannot silently
rebind a lost slot or restart execution. The new wire, trusted profile choices,
main dialog and active bootstrap resource lifetime remain to be assembled and
tested before any generation capability is advertised.
