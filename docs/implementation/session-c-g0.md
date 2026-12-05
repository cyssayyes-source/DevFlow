# Session C: G0 Implementation Handoff

Date: 2026-12-05 (Asia/Shanghai). Common baseline: `48448c1`.

This is an independently verified C0/C0b foundation with C1/C2 adapters and C4
transport primitives. G0, C3, the integrated desktop workflow, T24 and G3 are not
complete. The implementation remains disconnected from production bootstrap,
HTTP, preload and the workbench pending A/B consumer review and publication.

## Ownership and Delivered Interfaces

| C-owned files | Implementation | Consumer / remaining boundary |
| --- | --- | --- |
| `backend/src/devflow/runtime/ports/tools.py` | Candidate tool identity, catalog, invocation, result, Hook and trace types | A: admission/artifacts/management; B: fixed catalog and exposure |
| `backend/src/devflow/tools/` | Immutable Registry, bounded offline schema subset, exact handler dispatch, cooperative cancellation, projection Hook, optional bounded trace queue | A supplies artifact reads, current availability, reservation consumption and unknown-evidence persistence |
| `backend/src/devflow/runtime/ports/execution.py` | Candidate execution facts and backend Protocol | A: reservation/lifecycle; C: process tools |
| `backend/src/devflow/infrastructure/execution/` | Real suspended creation, Job assignment before resume, identity, stop and reader-drain evidence | A persists/maps facts and reconciles after restart |
| `backend/src/devflow/runtime/ports/workspace.py` | Candidate file identity, before/after facts and write evidence guard | A: authorized reads, before-image and per-file journal |
| `backend/src/devflow/infrastructure/workspace/` | Windows handle-bound bytes/writes and fixed Git observation profile | A injects exact write evidence guard and admitted Git command runner |
| `tests/adapter_contracts/execution_factories.py`, `test_execution_backend.py` | Shared execution assertions against Windows and an explicitly test-only controlled adapter | A adds these to the common CI/integration entry |
| `desktop/src/main/backend/`, `desktop/tests/run-transport.test.mjs` | Bounded SSE framing, snapshot/cursor ordering and Unicode text merge | Full DTO validation and main transport remain required |

Detailed platform construction and close examples are in
[`tests/execution/README.md`](../../tests/execution/README.md) and
[`workspace/README.md`](../../backend/src/devflow/infrastructure/workspace/README.md).
K7 handshake/exit proposal and K10 feature mapping are in
[`desktop/docs/session-c-g0.md`](../../desktop/docs/session-c-g0.md).

## Tool Harness Integration

The original `harness.schema.json` candidate was moved to the single authoritative
`contracts/schemas/tools-v2/tools.schema.json` resource in `0610872`; validator
and codec explicitly consume that resource. A owns the coordinated release freeze.
Candidate generic tools
must not be inserted into the frozen six-tool wire DTOs. Shared ArtifactRef
mapping and execution `run_epoch` to invocation `execution_epoch` mapping require
consumer review; these adapters do not infer either from untrusted requests.

`ToolRegistry(reader, availability)` validates persisted immutable definitions.
`register(tool_ref)` returns the canonical ToolRef, including on same-digest
registration with a different artifact ID. Callers use this returned reference.
Same ID/version with different contents is rejected; returned mutable data cannot
alter registered definitions or cached validators. `resolve` requires exact fixed
catalog membership. `resolve_exposure` uses the original model-step mapping and
rejects collisions, unknown names and execution-tool exposure to non-actor roles.

Registration/enabling/revocation/CAS, audit and catalog publication remain A-owned
transactions. This Registry neither persists availability nor grants authorization.
Its bounded cache is not the durable definition ledger. The inline tool schema
subset rejects references, regex and other unverified constructs instead of
loosening constraints. A nullable type may contain exactly one non-null base type
and null, in either order. Its string/array/object limits remain mandatory;
multi-type unions and oneOf stay unsupported. This supports real list_files
continuation and terminal cursors without changing SchemaRef or digest rules.
The existing six tools still use `contracts.tools`.

`ToolExecutor(registry, reader, gate, record_unknown, execution_mode=...,
capabilities=...)` accepts a fixed catalog plus ReservedInvocation. Trusted
bootstrap registers handlers by exact key and implementation digest. The reader
must enforce caller/run scope before returning bounded bytes; the executor checks
size and hash. `gate.claim` must atomically verify and consume a committed,
unused reservation, including tool availability at admission and the local stop
gate. The DTO alone is not authority. The gate also owns effective Run limits,
workspace/policy/input binding and any cross-process replay protection.

Handlers are trusted asynchronous code: they must cooperate with cancellation,
drain owned work and return verified evidence. The executor cancels in the same
task at the monotonic deadline, waits for handler cleanup and rejects a late
success, including a swallowed cancellation. It cannot preempt blocking Python
or force a malicious handler to cooperate; CPU-bound/task code must use the
supervised process backend. No detached tasks are allowed. Background results
and MCP execution are explicitly rejected. Failures after handler entry become
unknown with persisted bounded evidence; evidence-store failure propagates to
A's storage-fault path. No result implies Run success or safe claim release.

`ProjectionIntegrityHook` accepts verified redacted projections only and returns
continue, never approval. A owns before/after ordering and persistence. Optional
`BoundedTraceQueue` drops overflow with a counter and has no remote export; it
cannot replace required local audit. Production code contains no in-memory fake
artifact store or permissive reservation implementation; those exist only in tests.

## Verification

Verified on Windows 11 `10.0.26300`, Python `3.13.9`, jsonschema `4.26.0`,
Git `2.53.0.windows.1`. No additional Python dependency was installed. A owns the
backend dependency declaration/lock and must retain compatible jsonschema and
referencing versions. Only the listed Git version is enabled by this profile.

From repository root:

```powershell
$env:PYTHONPATH = 'backend/src;.'
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/tools -v
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/execution -v
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/workspace -v
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/adapter_contracts -p test_execution_backend.py -v
.\.venv-contracts\Scripts\python.exe -m contracts.check
```

| Check | Observed result |
| --- | --- |
| Tool harness | 19 passed |
| Real Windows execution | 15 passed, no skip |
| Workspace/Git | 19 passed, no skip; real Git runs under Job supervision |
| Shared execution contract | 3 cases passed against both implementations |
| Frozen contract regression | 11 schemas, OpenAPI, 2 baselines and 125 tests passed |
| `desktop`: `npm run build:desktop` | Passed |
| `desktop`: `node --test tests/run-transport.test.mjs tests/provider-connection.test.mjs` | 42 passed, no skip (17 new, 25 existing) |

Counterexamples include changed/forged bindings, duplicate reservations, parent
exit with surviving descendants, failed Job assignment, output limits, unknown
stop evidence, reparse/hardlink/case aliases, changed file identity/bytes, missing
write evidence, injected Git configuration/environment, mutable schema caches,
aggregate JSON flooding, suppressed timeout cancellation and raw projection refs.

## Remaining Gates

- K5/K11: A-managed availability/configuration transactions, reservation races,
  effective policy limits, audit and artifact access; B's catalog/exposure binding;
  independent schema release and compatibility fixtures after review.
- C3: frozen six-tool handlers, mature unified-diff parser, full patch preflight
  and runtime journal coordination, explicit shell profile and result/artifact
  mapping. No six-tool or policy-allow capability is advertised by this delivery.
- K6/K7/K8 and C4-C6: authenticated content reads, trusted configuration,
  startup/ready/exit handshake, HTTP/SSE connection, full projection validation,
  restricted IPC, UI controls and installation/package evidence.
- Actual A3a/A5a/B1/B4a/A3b integration, persistence/restart reconciliation,
  lease expiry, kill-on-close crash proof and complete T24/G3 repetitions.

Controlled-local execution is not filesystem/network isolation. File writes are
in-place under restrictive Windows sharing; a crash may leave a partial image,
requiring the persisted before-image and journal. No automatic rollback occurs.
No paid model calls, real credentials, external deployment or signing was used.
