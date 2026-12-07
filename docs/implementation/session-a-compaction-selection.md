# A96 Original Compaction Source Selection

Status: internal source-selection receipt only. B6 remains disabled. This is
not a summary task, removable-history proof, ready/adopted receipt, or published
context-compaction schema. Existing graph, profile, context.v2 and ModelGateway
behavior is unchanged.

## Stable Source Interface

`runtime.compaction_selection.CompactionSelectionService(original_scheduler,
original_agent_sources).select(original_identity, original_role_request,
unit_ids=(...)) -> LoadedCompactionSelection`.

The ordinary immutable DTOs live in `runtime/ports/compaction_selection.py`:

- `CompactionSourceSelection` fixes policy `formal-history-source-selection.v1`,
  deterministic selection ID, complete original GraphIdentity/ModelRoleRequest,
  Workspace/Session/config hash, original DecisionBasis, and all four registered
  context artifact references.
- Every `SelectedFormalResult` fixes original manifest unit ID/ordinal/hash,
  complete SourceVersion including validity/expiry, original Run ID and terminal
  status, formal message ID/version/size and its projection reference, if any.
- `LoadedCompactionSelection` returns that selection, the canonical receipt
  document hash, and the exact UTF-8 original leaf bytes. Terminal status remains
  separate from historical report prose; neither establishes machine validation.

Only contiguous entries of an already registered role manifest are supported.
Every entry must be selected, optional, a complete single-source formal result,
and part of the original full SourceGuard. The original source service verifies
explicit source-message selection, another terminal Run's exact result pointer,
same Workspace/Session, message version/content, and current validity. Caller
hashes, excerpt text, source kind or status are never accepted as authority.

At most128 units and512KiB of complete source bytes are retained per selection;
the canonical metadata is at most1MiB. Oversized/empty results are rejected whole.
There is no partial source split, automatic reselection or hidden model call.
These are document bounds, not cumulative Run budgets.

## Ownership And Persistence

Before reading, and again in the final transaction, the service uses the same
scheduler/source owner to check original data lease, health, authorization,
worker/epoch/claim, control/input watermarks, original role request and complete
current basis. Pending/unknown graph or model work, planned/started/unknown tool
calls and incomplete tool groups are refused. These business checks are not an
independent proof of all local owners being quiescent and do not grant dispatch.

Input, manifest, assembly and exposure are read under their original registered
refs outside transactions; the existing `validate_prepared_context` checks their
complete relationship. Formal projection text is read under its original Run,
not the consuming Run. Inline and projected text both retain exact hash/size.
The original wrapper is reconstructed and compared before registration.

The existing `command_receipts` stores the bounded canonical selection in scope
`compaction_selection:<run_id>` with the original role request ID as key. Its
request binds identity/request/policy and ordered unit IDs. Changing selection
under that key conflicts. Same-key concurrent reads converge on one receipt in
the final transaction. Reentry validates the saved response and rechecks current
sources and physical artifacts; it does not silently return an old usable grant.
Expired/invalidated sources leave the historical receipt unchanged and refuse
new acquisition.

No migration, new source kind or duplicate validity/retirement ledger is added.
No new artifacts are published: the receipt refers to already retained originals.
It does not change any source version, model step, attempt, event, claim or graph
checkpoint. Original input bytes are never replaced.

Malformed durable receipt/documents and explicit registration-corruption codes
become StorageError and broadcast shared storage_fault. SQL/artifact failures
retain their error. Pause, expiry, source invalidation, unsupported source/unit
selection and idempotency conflict remain ordinary refusals.

## Next Handshake

The full proposed B105 handshake is still not published. Its future selection
must add an explicit profile-verified removable boundary and complete required
execution/validation facts. `mandatory=False` or a terminal report alone does
not supply that authority. A96 does not yet select in-Run model/tool replay,
historical user constraints, file/validation sources, or prior summaries.

A ready receipt will need to bind this original selection identity/hash, the
full accepted summary request/result/response and retirement, B's exact loaded
input/exchange/factual-summary/history hashes, and original-versus-successor
measurement under the same frozen Provider and parameters. Those fields are
requirements for the next producer, not accepted wire or a callable API yet.

The successor must have a separate original logical-step receipt and explicit
send barrier. Only an actual stopped checkpoint link plus the same-transaction
current owner/control/source/expiry check may publish adopted and release that
barrier. Typed loop limit creates no successor, link or adopted record. Same-step
retry retains the user's original policy and does not increment logical loops.

This increment requires a successfully registered original context. Handling a
first capacity overflow before context registration remains a separate producer
requirement. B's pure loaded validators and data representation can be reused;
they do not fill this authority or conditional-publication gap. No new graph,
compactor purpose, public capability or desktop option is enabled.

## Verification

The new fixture creates ordinary source Runs and seeds their terminal formal
results as explicit SQLite fixture facts. The consuming Run uses real RunService,
AgentRuntimeService, GraphCoordinator, SQLite saver, registered role input and
artifact store. No Provider request or credential read occurs; this does not
claim actual generation/finalization of those seeded historical results.

Focused tests cover exact Unicode/CRLF and failed/cancelled status retention,
inline/projected originals, service reconstruction/reentry, ordered whole units,
epoch/role refusal, source expiry/version/invalidation, pause/source change during
I/O, original context/source wrong bytes, corrupted durable receipt/registration,
two actual concurrent readers, pending original graph reservation, and receipt
write rollback. Final commands/results are recorded below before commit.

Initial failure history: the first1-case10.888s run reached receipt storage but
the new DTO tuple needed canonical JSON normalization. The first9-case101.118s
run had8 reported errors because ordinary AdmissionDenied is a ValueError and
was caught by the new corruption wrapper. Both implementation errors were fixed.
The next9-case101.844s run passed8 and failed one fixture that attempted to alter
an intentionally immutable result pointer; it now changes a legal message version
and retains the original pointer. Independent static review then identified the
explicit old registration-corruption code, now narrowly translated with a real
SQLite corruption regression. No constraint or old source behavior was relaxed.

Final evidence:

```text
python -m unittest tests.runtime.test_compaction_selection -v
  13 tests in149.832s:12 passed,1 fixture error.
  The competing scheduler reservation omitted its required original expected
  GraphPosition and was refused before reaching selection. The fixture now
  supplies that exact settled position; no production code changed.
python -m unittest tests.runtime.test_compaction_selection.CompactionSelectionTests.test_original_pending_graph_reservation_is_not_a_settled_boundary -v
  1 test in9.531s, OK.
python -m unittest tests.integration.test_architecture -v
  4 tests in3.042s, OK.
python -m mypy --no-incremental
  backend/src/devflow/runtime/compaction_selection.py
  backend/src/devflow/runtime/ports/compaction_selection.py
  Success: no issues found in2 source files.
```

All13 distinct final source cases pass across the final group and corrected
single-case run, with no skips. Runtime CI's existing test discovery includes
the new module; both production modules join the explicit strict mypy file list.
No unrelated SDK, Provider or desktop matrix was repeated.
Independent static review reported the clear-corruption classification above;
its actual permanent counterexample passes. Review was read-only, not a separate
test execution. No new public contract, migration or dependency was published.
