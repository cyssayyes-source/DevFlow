# A103 - Original Validated Summary Ready

## Scope And API

This round consumes A102 `d884d96`, B129 `b2f2295` and B132 `958b8c3`.
`CompactionReadyService(original_coordinator, original_runtime).register(position)`
returns `ReadyCompaction`. It takes only the original stopped position, not
caller-supplied summary text, a parsed candidate or a synthetic graph proof.

The result contains the original `CompactionRequest`, `PreparedLogicalModel`,
three exact restricted artifact references, binding hash and ready receipt ref.
The three artifacts are B132's canonical candidate manifest, its complete
historical-data representation and A's original validation evidence. No current
message, role decision, input, checkpoint or source is replaced.

Here ready means the original candidate passed structural, source and factual
binding checks. `replacement_evaluation` remains explicitly `pending`.
Useful compression has not been measured. No successor input/step/link,
MemoryEntry, adopted receipt or source capability is created. Ready is not
permission to send, a public projection, or proof of semantic equivalence.

## Original Ownership And Transaction

The service operates entirely inside the original coordinator's
`at_compaction_result` reader. Its retained worker performs byte reads, candidate
validation, raw publication and the final transaction. Passive caller or
read-owner cancellation cannot abandon that worker or release its read gate.
The coordinator checks the same stopped original saver/proof before and after.

Original coordinator and Gateway local admission must remain open. The final
business transaction repeats the original preparation/count, request/result,
accepted attempt, retirement, retry receipt, selection/material/facts and
current source/control/epoch/claim checks in that same UoW. The A102 inspector
now accepts an optional existing transaction for its fact checks and shares
its byte validation through a private callback; its existing read-only API is
unchanged. No network or artifact I/O is performed inside the final UoW.

Migration43 adds independent immutable `compaction_ready`, keyed by the original
summary request and uniquely bound to its accepted attempt. Foreign keys and
insert triggers require the original completed/retired compactor and three
registered restricted artifacts. Updates and deletion are forbidden. Original
tables and rows are untouched by this migration.

All three artifact registrations, the ready row and command receipt commit in
one transaction. Files are published beforehand. A rejected or failed operation
may leave unregistered blobs, which are not adoption and are not deleted by
this operation. A committed result survives a lost reply. Replay verifies the
stored receipt/metadata and actual original bytes, returning the original refs
without publishing or requesting another model response. It requires the same
original stopped position; another inert-gate position cannot create a second
ready for this summary.

Pause, new input, source invalidation, cancellation and closed original owners
refuse new ready writes. Existing evidence is retained. Corrupt persistent
records or raw artifacts seal shared storage health; invalid model summary
content remains a healthy rejection. A compactor that used the final logical
slot can still register its completed candidate. Ready consumes no new slot.

## Verification

Targeted validation is recorded here before commit. No full Provider matrix,
installed desktop, production Owner or whole-backend acceptance is implied.

- Version43 migration and version42 regression: 5 tests, 7.585s, all passed.
- Architecture import/port gates: 4 tests, 5.266s, all passed.
- Nonincremental strict checks of the two production modules passed after correcting
  two local type annotations in ReadyCompaction construction.
- Original A102 invalid-summary inspection API regression: 1 test, 37.206s,
  passed. Candidate validation did not change the existing healthy refusal.
- Final-admitted-loop ready plus reconstructed-service replay: 1 test, 65.165s,
  passed with no extra logical count, model send, publication or checkpoint write.
- The first successful-path attempt failed in 57.972s because the ready receipt
  included dataclass tuple values. The existing strict JSON storage gate rejected
  it and rolled back. The response now uses canonical JSON values before storage;
  the successful case above verifies the correction. An earlier 27.866s attempt
  only exposed a reused fixture helper's empty-model-table assumption; the new
  test overrides that helper without changing the prior fixture.
- The remaining eight runtime publication/lost-reply/rollback/control/retention/
  corruption cases passed in 297.911s. Direct source invalidation between raw
  publication and final commit passed separately in 29.576s. All ten runtime
  cases passed, with no skips. Every test preserves the original accepted model
  facts and checks that ready cannot create a successor/adopted result.
- Clean-baseline verification used detached `1bfbfdc` with only these eight A103
  paths applied. Imports of runtime, SQLite, contracts and tests were explicitly
  checked to originate in that checkout. The final-slot/replay and final SQL
  fault cases both passed together in 52.183s, with no skips. Their production,
  migration and test Git blobs matched the shared candidate; concurrent
  storage/catalog/agent changes were absent. The private checkout was removed
  after its commands ended.

Independent final static review of both production files and migration found
no definite blocker. It did not run additional tests or change implementation.
All owned commands and subagent work ended before commit. Only eight explicit
A paths are included; other changes and staging are preserved.

## Remaining Work

Strict replacement measurement, original successor preparation, checkpoint link,
adopted confirmation and acquired source validity remain separate required
deliverables. They must preserve the original uncompressed request and prevent
successor send before adoption. New graph/profile selection and B6 activation
remain closed. The runtime tests use the explicit SQL Run fixture inherited
from A102; they are not production creation or installed UI evidence.

No paid request, real credential, public wire, dependency, production CLI/profile
or shared distribution change is included. Startup A-BUG-012/C-BUG-006 remains
outside this round; concurrent storage/catalog changes are not claimed here.
