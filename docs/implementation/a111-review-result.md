# A111 Independent Narrow Static Review

Date: 2026-12-09.
Base: `0348b22`, isolated `codex/a111-compaction-fallback` worktree.
Reviewer role: read-only production/test review; no implementation or test
execution. The reviewer wrote only this report and did not commit changes.

## Scope

- `runtime/compaction_fallback.py`
- `runtime/compaction_fallback_records.py`
- `migrations/0047_compaction_fallbacks.sql`
- The suppression deltas in `runtime/compaction_requests.py` and
  `runtime/logical_steps.py`
- Necessary existing ready/replacement/record/model call sites and the new
  focused fallback test source

Paths above are relative to `backend/src/devflow`, except the migration,
which is relative to `backend`.

## Finding And Closure

The first review found one P2 classification gap: suppression scanning decoded
persisted `compaction_model_requests.identity/request` outside the existing
record loader's corruption conversion. A malformed document could therefore
raise `ValueError` or `KeyError` through logical preparation instead of the
`StorageError` handled by the shared health boundary.

The final delta closes that static gap. `require_summary_not_suppressed`
wraps the complete scan, preserves only the deliberate
`COMPACTION_SAME_SOURCES_SUPPRESSED` business rejection, and converts other
admission/decoding/shape errors to `COMPACTION_FALLBACK_CORRUPT`. The explicit
admission branch precedes `ValueError`, so the business rejection is not
misclassified through its exception inheritance.

The reviewer read the permanent test that creates a later original role/source
material, rejects it before summary-context creation, checks damaged persisted
identity/request documents, and passes the failure through
`ActiveCompactionPreparation._operation` to shared storage fault. Test success
and timings belong to the implementation owner's evidence; this reviewer did
not run that test or reproduce the fault dynamically.

## Final Static Conclusion

No remaining definite blocker was found in this narrow delta.

- The original stopped reader remains held through raw evidence reads,
  same-Provider measurements, and the final decision/receipt transaction.
- Only accepted, already persisted `no_benefit` or `capacity_exceeded`
  evaluations qualify. Original ordinary input, capacity, configuration,
  source facts and replacement receipt are rechecked before commit.
- SQL insertion guards make successor and fallback registrations mutually
  exclusive. The fallback row and command receipt commit together; an already
  prepared original ordinary step prevents new fallback registration.
- The Run-local suppression key preserves ordered whole-source facts,
  validity versions, configuration and policy while excluding role-request,
  assembly and selection IDs. Stored suppression projections are verified
  before comparing the key.
- The registrar checks suppression before summary-context creation and again
  in its final new-request transaction. `LogicalModelSteps.limit/prepared`
  check only the compactor's new-step path. `prior/read_receipt` are unchanged;
  existing immutable preparation and retry facts are not made conditional on
  a later suppression decision.
- The inspected import paths introduce no apparent cycle. No graph route,
  model send, successor adoption, refund or production profile is enabled.

Candidate-invalid and final nonretryable-result classification remain outside
this round, as do graph fallback routing, active send/retry proof and product
activation. This report is not a dynamic, migration, full-runtime or B6
acceptance claim.

## Reviewed Source Digests

SHA256 values at the final read:

| Path | SHA256 |
| --- | --- |
| `runtime/compaction_fallback.py` | `da0bf42afca74674968a3f2aaa69995ade8236e6160f585c43c1418795dbd03a` |
| `runtime/compaction_fallback_records.py` | `a3a1fb05f0e10402b3fe4280fc04827fbc53122db1c247d74aa9e3f9fd51f40b` |
| `runtime/compaction_requests.py` | `2e5bf653f46e03ae90a7c571a3e8101e3bad55a2f248255752a107c339968177` |
| `runtime/logical_steps.py` | `b0c3468d91c4dd344e399acc21aec2823156c283af7434e08ee8f61652d0e1b7` |
| `migrations/0047_compaction_fallbacks.sql` | `7d46afcda6069d12f123c9f3d15adf295000929460fc421b0ff26ee2e98dcd1f` |

All reviewer commands have ended. No SDK, network, credentials, long test
matrix or external chat messaging was used.
