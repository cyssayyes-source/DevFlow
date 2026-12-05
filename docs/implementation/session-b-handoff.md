# Session B: First Implementation Handoff

Date: 2026-12-05. Starting shared baseline: `48448c1`.
Scope: B0 risk experiments and independently testable B1/B2/B3/K3 foundations.
Status: candidate interfaces and component evidence, not G0/G1/G2 acceptance.

## Ownership And Contract Status

| Owner | Files | Consumers / compatibility |
| --- | --- | --- |
| B | `backend/src/devflow/runtime/ports/graph.py` | A: graph identity, durable position, wait intent, input batch, drain evidence; candidate v1, not frozen |
| B | `backend/src/devflow/runtime/ports/model.py` | A: single Provider request, trusted binding and narrow capabilities; request/result reuse frozen modules v2 |
| B | `backend/src/devflow/runtime/ports/context.py` | A/C: deterministic context, source guard, capacity and exposure; candidate v1, not frozen |
| B | `backend/src/devflow/agent/`, `infrastructure/checkpoints/` | Graph driver and pure plan/decision/loop checks |
| B | `backend/src/devflow/infrastructure/models/`, `context/` | Provider conversion and deterministic assembly |
| B | `tests/agent/`, `tests/checkpoints/`, `tests/context/`, `tests/models/`, `tests/adapter_contracts/test_providers.py` | Domain tests, protocol fixtures and shared Provider assertions |

No frozen JSON schemas, release baselines, shared dependency files, business
migrations, bootstrap, API or desktop files were changed by this session.
Domain machine schemas, consumer review and A's shared publication remain
required. New domain values must not be inserted into closed v1/v2 documents.

## Verified Components

The graph adapter operates on the original Run/thread and exact root/child
checkpoint, namespace, task and interrupt positions. It distinguishes ordinary
advance, matching interrupt resume, and completion continuation with a stable
ID. The root remains resumable at completion; no root END is used for success.
The compiled graph in tests is an explicit runtime fixture, not the production
Agent Loop. Operation boundaries come from graph compilation; the adapter does
not make arbitrary injected graphs bounded or grant admission.

The SQLite store holds an OS file lock for its entire lifetime, rejecting a
second store for the same resolved database path. One driver per thread owns
all writes. Caller cancellation cannot detach actual SQLite writes from drain
tracking. A second adapter cannot report stopped while that thread has an
owner. Persistent task errors and write failures block automatic continuation.
Missing interrupt evidence is unverified, never proof of unentered withdrawal.
Restart tests reopen the real database, including input and completion writes
that committed before their reply was lost.

`apply_inputs` checks fixed batch identity, epoch, contiguous input IDs/digest,
previous cursor and next revision; the same stored batch returns its existing
checkpoint without appending again. Its result proves graph storage only.
Business preparation, confirmation, epoch takeover and abandonment remain A's
transactional operations. It may run only at the declared `input_sync` cursor.

The decision component validates role-specific exclusive branches, current
basis including SourceGuard, required goals/constraints/acceptance, capability
availability and acyclic plans. Stable event identities deduplicate loop counts;
conflicting replays and configured limits are rejected. A must persist updates
with their business facts; no local default silently resets counts on restart.

Both Providers reuse the frozen modules v2 request/result and input/output
validators. They perform one non-streaming SDK request, disable SDK retries,
reject redirects, bind credentials to trusted configuration, limit responses,
separate completion from usage, validate complete tool arguments, and preserve
opaque continuation with source/profile/hash checks. SDK plus MockTransport
tests are offline evidence. Streaming and real-model tool loops are not passed.

The pure Context Builder and its integration obligations are described in
`session-b-context.md`. Only actor exposes execution tools. Whole tool groups
remain intact; mandatory overflow fails explicitly; SourceGuard expiry and
validity checks operate independently of context_revision. A production meter
must be supplied; fixture meters do not prove actual model capacity. Generic
tool exposure is not injected into the old six-tool Provider boundary.

## Dependency Evidence For A

Installed and tested in the local, Git-excluded `.venv-b` environment:

| Component | Tested version |
| --- | --- |
| Windows / Python | Windows host, CPython 3.13.9 |
| SQLite | 3.51.0 |
| langgraph | 1.2.25 |
| langgraph-checkpoint | 4.3.2 |
| langgraph-checkpoint-sqlite | 3.1.3 |
| aiosqlite | 0.22.1 |
| langchain-core | 1.9.1 |
| openai | 2.54.0 |
| httpx | 0.29.0 |
| jsonschema | 4.26.0 |

A owns project dependencies/lock and must adopt the reviewed combination there
before the shared backend check imports these tests. No compatibility claim is
made for untested Python/SDK/checkpointer combinations. The checkpoint database
and adjacent `.driver.lock` must live in an app-owned trusted data directory,
outside the target workspace. Keep the lock file in place. Runtime claim/epoch
coordination is still required; the file lock does not replace business CAS.

## Integration Order And Remaining Gates

1. A/C review the candidate interfaces; B supplies new domain schemas and
   bidirectional fixtures after the exact boundary is agreed, then A publishes.
2. A supplies graph-control admission and durable driver ownership, input
   prepare/confirm receipts, and human wait entry/consumption transactions.
   Wire them before exposing any graph execution through bootstrap/API.
3. B implements B4a HumanInteractionGraph against those stable ports. The real
   SQLite interrupt tests here do not prove the A5a approval business chain.
4. Adapt the narrow model artifact/credential capabilities to A's trusted
   implementations; verify Run binding and current revocation. Resolver calls
   and local_finished_at do not constitute attempt retirement or authorization.
5. Publish the generic tool exposure boundary with C, add profile-aware meters,
   streaming protocols and capability matrices, then implement B4b/B5.
6. Real Provider loops require explicitly configured model/profile, credentials
   and budget. No credentials were read and no paid requests were sent.

B6 model compaction and B7 indexes remain disabled/unimplemented. G3/T23 and
the two-provider repeated task matrix are outstanding. No fixture, schema or
component pass is counted as integrated or real Provider acceptance.

## Reproduction

From repository root, after installing the reviewed dependencies:

```powershell
$env:PYTHONPATH='backend/src'
.\.venv-b\Scripts\python.exe -m unittest tests.agent.test_decisions tests.agent.test_graph_adapter tests.checkpoints.test_sqlite tests.context.test_builder tests.models.test_sdk_transport tests.adapter_contracts.test_providers -v
.\.venv-contracts\Scripts\python.exe -m contracts.check
```

Final component run: 77 tests passed (29 agent, 4 checkpoint, 23 context,
21 model/shared Provider). The existing contract suite passed 125 tests,
11 schemas and both release baselines. The reference graph/tool-harness suite
passed all 23 tests with the real LangGraph dependency installed, with no skips.
Compilation of B's Python modules also passed. Shared checks still require A's
dependency integration; these results do not establish G0/G1 completion.

Resource shutdown: stop new runtime admissions, call `stop_and_drain(timeout=...)`
on the owning adapter, require both stopped flags and inspect write failures,
then exit `open_checkpoint_store(...)`. A timeout returns incomplete evidence;
do not release the workspace claim. Close Providers with `aclose()`; each SDK
client is also closed before its single request returns.
