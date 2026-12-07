# Native Run Authorization

Status: A56 locally verified, 2026-12-07. This connects
the A54 consumed creation intent to A53's original execution owner. It does not
publish a native dialog, HTTP generation route or bootstrap execution capability.

## Interfaces

`AgentExecutionOwner.start_confirmed(run_id)` accepts only a Run created by an
original consumed native intent belonging to that exact registered backend.
It delegates to the retained driver; it does not create another execution owner.

`RunAuthorizationService(intents, cancellation).revoke(intent_id, *, digest,
confirmation_scope, expected_run_version, idempotency_key)` requires the same
creation/scheduler/database/health owners. It commits one immutable revocation
and the original cancellation facts together, then signals the original owners.
It returns the original response on exact replay. A replacement backend may
read that receipt, but cannot signal a new owner as if it were the original.

`RunCreationIntentService.revoke` retains its A54 meaning: withdraw an unused
intent. The new service withdraws execution authority after consumption; it
does not mutate the consumed creation document or original creation receipt.

The trusted native caller must retain the original scope, digest and command
key. These strings do not become renderer authority merely by appearing in an
HTTP request. One confirmed intent remains bound to one Run. Confirmation expiry
does not become an execution timeout; original Run budgets govern execution.

## Transaction And Execution Boundaries

Migration 0033 adds retained immutable revocations with original intent, Run,
request/response hashes and optional original cancellation key. It does not
backfill authority into existing Runs. The insertion trigger requires the
consumed binding and cancellation or terminal facts.

Shared authorization checks verify configuration hash, forward and reverse
intent markers, original creation receipt/config/input and exact backend/storage
identity. They run before scheduling/graph reservation, at the final model send
and reserved tool physical claim, and before adopting results or retrying.
Malformed persistent evidence raises StorageError and closes shared admission;
ordinary revocation is a refusal and does not rewrite physical facts.

Completely unmarked historical/internal Runs retain explicitly internal entry
points. The native-only start refuses them. Marked Runs cannot bypass the checks
using internal start. Removing only the markers cannot erase the reverse binding.

Queued epoch-zero cancellation uses the shared desktop transaction only after
checking no execution/claim/wait/input-application/active-interval history. It
creates one formal cancelled result and input dispositions without fabricating
an epoch or driver. If scheduling won first, revocation uses the actual original
cancel receipt and preserves the claim until existing stop/drain/termination.
Terminal Runs retain their outcome when authority is withdrawn.

An already completed model or tool result remains historical evidence after
withdrawal, with original fees and cleanup. It is not adopted. A reserved but
unsent model/physical tool invocation cannot cross its final authorization check.
The new service does not use a cancellation receipt as proof of actual cleanup.

## Verification

Fixtures use real business/checkpoint SQLite, registered Windows backend owner,
original leases and artifact registry. Runtime cases cover queued and schedule-
first cancellation, atomic rollback, unchanged creation receipt, expired consumed
intent, replacement backend, marker erasure, wrong scope/digest/version, queued
label with retained history and malformed stored receipts.

The four integration cases use the actual AgentExecutionOwner/SDK send path or
native Windows read Gateway. The model responses are offline HTTP. Tool tests
use an explicit trusted plan, not a model-generated tool mapping. They cover
reservation-to-send/physical-claim withdrawal, completed result retention without
adoption, original cleanup/claim retention, fee settlement and exact replay.

The completed-result test blocks `_OwnedProvider.aclose` after the actual SDK
request has returned. It does not claim that an HTTP body observed before the
SDK's own close has already become a completed Provider result. Both original
response and continuation bytes must be registered and retirement must complete.

The migration tests use a real 0032 database containing a consumed intent and
original Run receipt, compare every existing business row after 0033, and verify
idempotent initialization, invalid bindings and immutable/retained triggers.

Recorded local verification (20 new distinct cases passed across these commands):

- Existing creation intents: 16 passed in 27.354 seconds.
- Cancellation transaction extraction: 3 new passed in 1.858 seconds and 2
  existing cancellation/storage cases in 4.392 seconds.
- Native tool authorization: 2 passed in 12.988 seconds.
- Final model-send fence passed; completed result/cleanup passed in the later
  runtime/integration command, which had one test-injection error described below.
- Migration: 2 passed in 4.346 seconds, no skips.
- Malformed-receipt fix, cancellation extraction and architecture: 8 passed in
  3.007 seconds. Changed 10 production modules passed normal-import,
  nonincremental strict mypy.
- B independently reproduced malformed cancel receipt `[]` leaving health
  healthy, then verified the fixed StorageError/shared fault path in 1.255 seconds.
- Final regression: all 65 existing scheduler/desktop/model/tool cases and the
  new wrong-scope/digest/version case passed in the 67-case, 167.214-second
  command. The remaining new history-refusal test initially attempted to lower
  execution_epoch and was rejected by the existing monotonic-counter trigger.
  It now changes only the status label while retaining original epoch/owner/
  claim history; the targeted case passed in 3.846 seconds. No production
  invariant was relaxed. No test was skipped.

Initial failures remain part of the evidence: test setup initially assumed an
artifact store/directory in the creation fixture, and a legacy test tried to
create a second active Run in the same Session. Both fixtures were corrected.
An initial full-config equality incorrectly compared the pre-confirm document
with Run-added fields; the shared validator now retains the original per-field
configuration contract and hash/input/receipt checks. The initial completed-
response test stopped inside SDK transport close and incorrectly expected a
completed Provider result (two-model command: one failure, 33.688 seconds).
The corrected explicit Provider-cleanup boundary passed. A stored-corruption
matrix tried to insert malformed JSON `{`, which SQLite's existing json_valid
constraint rejected before the reader ran (10 cases, one injection error,
33.047 seconds); valid JSON of wrong shape remains a permanent passing regression.

No paid request, frozen public schema, capability, default provider selection or
shared desktop distribution changes. Native confirmation/credential lifecycle,
public start/control and installed active shutdown still need composition.
Executed old-owner recovery, machine validation applicability and restore/upgrade
remain separate unfinished A responsibilities.
