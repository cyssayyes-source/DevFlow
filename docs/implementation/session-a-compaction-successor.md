# A105 - Original Pending Successor Context

## Stable Interface

This round consumes A104 `9673e45`, A103 `bfe4e39`, B129 `b2f2295` and B132
`958b8c3`. It implements the registration side of the B134 successor design,
not its logical preparation or checkpoint link.

```python
successor = await CompactionSuccessorService(original_coordinator, original_runtime).register(original_position)
```

The only caller input is the original stopped compaction result position.
The original ready and a useful replacement evaluation must already exist.
The service does not summarize, select a new interval, accept replacement text,
accept a caller-selected request ID, or silently evaluate an unregistered result.

The return type is the plain frozen
`runtime.ports.compaction_successor.CompactionSuccessor`:

- `compaction` retains the complete original CompactionRequest and identity.
- `request` is a distinct ModelRoleRequest with the original role/purpose_ref.
- `ready_ref`, `candidate_ref`, `history_ref`, `evaluation_ref` retain original
  ready and measurement references.
- `input_ref`, `manifest_ref`, `assembly_ref`, `exposure_ref` bind the complete
  successor representation and exact original exposure.
- `original_snapshot_ref` and `source_guard` preserve the original role-state
  artifact and complete source dependencies.
- `measurement`, `dispatch_sha256`, `binding_sha256`, `receipt_ref` bind the
  original task Provider measurement, dispatch and immutable registration.

This DTO contains no PreparedLogicalModel, adopted status, credentials or
permission to send. B may copy these exact fields into its future graph link;
constructing an equivalent DTO is not proof of its runtime registration.

## Identity And Representation

The successor ID is deterministic from the complete original compaction,
ready, evaluation and original role/basis/snapshot binding. The original
`agent_role_requests`, `agent_context_snapshots`, `agent_context_bindings` and
`generic_context_assemblies` remain unchanged. In particular, the original
snapshot request_id and question_key are not rewritten. The UNIQUE source_ref
constraint on ordinary context bindings remains intact.

Migration44 adds only `compaction_successors`, with immutable/retained triggers,
foreign keys and checks for the exact original ready/task/context/snapshot
relationship and restricted artifact kinds. One original task and ready can
have only one pending successor. Runtime reconstruction checks all bindings,
hashes and original receipt values; SQL relationship checks are not a substitute
for those checks. The table is not a new model source or ordinary role table.

The measured A104 `model.v2` input artifact is reused byte for byte. It has no
request ID to rewrite. The two newly published documents are independent:

- `devflow.compaction-successor-assembly.v1` stores the new request, complete
  measured input bundle and original tool exposure.
- `devflow.compaction-successor-manifest.v1` stores the new identity, complete
  original role/basis/snapshot binding, original context refs/units, full source
  dependency set, exact replacement interval, ready/candidate/history/evaluation
  refs, input/assembly hashes, dispatch, measurement and capacity.

Both documents are canonical and bounded to 1 MiB, including their entire
envelopes. An oversized representation is refused before publication with
`COMPACTION_SUCCESSOR_DOCUMENT_LIMIT`; it is not truncated. Their state is
explicitly `pending_adoption`. The old context.v2 manifest remains unchanged
and rejects these new formats. The candidate measurement is recomputed with
the original Provider projection and must still equal the original evaluation.

The new SourceGuard changes only assembly_id and manifest hash. Original
context, plan, plan step, evidence, source versions and input watermarks remain
bound. Selected source text becomes one history wrapper, but the source
dependencies remain the original full set. The summary is not independently
registered as truthful current memory.

## Ownership And Transactions

The operation retains the original `at_compaction_result` reader through source
reads, measurement, publication, transaction and cleanup. Read-owner/caller
cancellation does not detach the actual worker. Current control, owner/claim,
accepted attempt/retirement, ready, replacement and every original source are
checked again before registration. The original graph cannot advance or be
captured while that read owner is active.

Two artifact registrations, the successor row and its receipt commit in one
UoW. Publication is outside the short transaction; rejected or rolled-back
operations may leave unregistered blobs. Replay reconstructs the exact
documents and reads their registered bytes, returning the original request
and refs without publication, graph writes or model I/O. Corrupt persistent
bindings/receipts or artifact bytes fault the shared storage health.

Registration may exist after the last admitted compactor consumed the final
logical slot. It does not count a new step or bypass the future typed limit.
Ordinary `prepare_logical_model_step`, `basis_for` and source checks reject the
new request/representation. No generic context row, logical receipt, attempt,
checkpoint link, adopted row, source authority or production profile is added.

## Next Handshake

The next A/B round must separately implement the original reserved preparation
segment, new request's atomic logical count or ModelLoopLimit, and an explicit
new graph/state/marker. A saved link must contain the complete successor DTO
and PreparedLogicalModel; B proves its original stopped producer before A
conditionally records adopted. Sending and retry then require a distinct
active link proof and current source/control checks. Pending preparation needs
its own narrow validator; default source/send checks must remain adopted-only.

The ordinary source reader currently decodes only old context manifests. The
new representation needs an explicit verifier before dispatch, replay and
role-result adoption can consume it. It must return the original role snapshot
through this association, not insert another ordinary binding or choose a
pending basis as current. No fallback to the original task or new summary is
specified by this round. B6 and complete A responsibilities remain open.

## Verification

Seven new actual state9/dual-SQLite/offline ChatOpenAI cases passed, no skips:

- Final-slot registration, distinct request identity, unchanged original
  snapshot/input/mandatory bytes, pending permission refusal, immutability and
  replay: 1 test, 44.629s.
- SQL rollback, pause/source changes during publication, repeated caller and
  read-owner cancellation, damaged receipt/original input, and ready/useful
  prerequisites: 6 tests, 196.864s.

Migration43-to44 preservation, partial DDL rollback and foreign origin refusal
passed 3 tests in 1.079s. Four architecture tests passed in 0.738s. Both new
production modules passed nonincremental strict mypy; compile and whitespace
checks passed. Independent static review of the final production/migration
blobs found no definite blocker and ran no tests.

The first successful-path attempt failed in 36.424s because the receipt command
contained GraphPosition tuples, rejected by the strict JSON request digest.
The command is now explicitly normalized through canonical JSON; the final
runtime tests use that fixed implementation. Initial strict checking also
rejected a variadic list passed to RegisteredContext; explicit indexed fields
resolved it before the final plain DTO was extracted.

An isolated detached A104 `9673e45` with only the six code/config/test files
passed final-slot registration and final SQL rollback together in 74.540s.
All imports originated in that checkout and each copied SHA256 matched the
shared candidate. Concurrent graph/ledger repairs, desktop and telemetry edits
were excluded. The temporary checkout and attachment were removed after its
commands ended. All owned commands and subagent work completed before commit.

The new tests do not separately construct an over-1-MiB successor envelope or
an input retaining a native replay group. Envelope construction uses the
existing bounded canonical encoder; original unit/replay validation is reused.
This registration does not establish a future adopted representation's send or
role-result validation. Those consumers are explicitly absent and must be
tested when added.

The runtime fixture creates its Run with SQL and uses the original actual
state9 graph/Gateway. It is not production Owner or installed desktop evidence.
No paid request, real credential, user-data migration, dependency, public
schema, production profile/CLI activation or shared distribution change is
included. Only eight explicit A paths are committed. The newly committed
startup optimization is not revalidated by these tests, and this round makes
no closure claim for A-BUG-012/C-BUG-006.
