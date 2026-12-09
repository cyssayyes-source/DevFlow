# A108 Original Successor Adoption

Status: original state10 adoption verified in isolated `codex/a108-adoption-acceptance`, based
on stable A107 `911c318` and B137 `6f9a085`. Storage migration45 is separately
stable at `499b554`; A2 has consumed it before its workspace-policy46. The
actual state10 preparation and reader are used by all six runtime consumers.

## Storage Boundary

`0045_compaction_adoptions.sql` adds one immutable record per original successor,
with the original Run, unique model step, settled graph segment, complete link
hash and canonical binding/hash. It does not change the successor registration's
historical `pending_adoption` value or rewrite its original artifacts.

The insertion trigger requires the same Run/role/original input, a prepared
successor step with no attempt/result, and a settled advance segment from the
current epoch and worker. These SQL relationships are not a substitute for the
actual original reader or current-source checks. The service must supply those
checks before committing a row and its idempotent command receipt together.
No future read of a valid historical row may require the step to remain unsent.

The original three migration cases passed in 1.669s. The expanded eight-case
storage suite passed in 10.564s without skips and is published separately in
session-a-compaction-adoption-storage.md. It includes a positive relational
INSERT using explicitly synthetic downstream metadata; it is not application
adoption acceptance. No user database has been migrated by these tests.

```text
PYTHONPATH=backend/src
python -m unittest tests.storage.test_compaction_adoption_migration -v
```

## Actual Adoption Contract

The service accepts an original stopped GraphPosition, never caller-supplied
summary text, selected step or serialized proof. Coordinator retains the real
stopped reader while B returns its `StoppedCompactionLink`. A retained worker
reconstructs A106's original successor bytes, then checks in the final UoW:

1. Complete successor and original logical preparation equal the actual link.
2. Original step request, role, input, basis, measurement and dispatch agree.
3. Latest original segment is settled/advance, same worker/epoch, and its
   request.expected equals the link's original preparation position. The
   resulting position, request hash and original drain evidence also agree.
4. Original source dependencies, accepted summary/retirement, authorization,
   inputs/context, pause/stop, claim and whole-history retirement remain valid.
5. First adoption has no successor attempt/result. A final permitted ordinal
   can be adopted; a typed limit has no step/link and cannot be adopted.

Binding retains the complete B link, stopped position, preparation origin,
original segment ID/request hash/position hash/drain hash. Persisted hashes
identify history; they do not grant fresh sending authority. A replay must
compare both original row and command receipt; partial or conflicting durable
facts are source corruption. Committed adoption remains if delivery or later
revalidation fails. It is never deleted to retry a new request.

The subsequent graph hook is
`async require_successor_adopted(identity, link: PreparedCompactionLink) -> None`.
Returning only permits the graph to approach its separate request_once stop.
Dedicated actual active proof, current source/adoption checks and the final
send fence remain required. B137 may keep this gate explicitly refused until
the actual adoption producer is stable; no public DTO or ModelOutcome change
is required by this hook.

## Focused Acceptance

Positive original link and zero-write replay; rollback after row/receipt;
changed link; first attempt already present; source/control changes; last
ordinal versus typed limit; retained worker during repeated cancellation;
and original committed receipt after a lost response use the real B137 reader
and A107 preparation, not a constructed proof. Successor sending/retry, production
profile/Owner, desktop, shared packaging and B6 completion remain out of scope.

An independent read-only design review confirmed the distinction between
first-insert unsent checks and later historical reads, the exact original
settled segment binding, and retention after commit. It did not execute tests
or review a final adoption service.

## Candidate Implementation

`CompactionAdoptionService.adopt(expected)` only accepts the stopped position.
`GraphCoordinator.at_successor_link` obtains the actual B reader proof and
retains that reader through the synchronous worker and a final reinspection.
The worker receives a scoped transaction check of the same original owner,
whole-history retirement, latest settled segment and original stop evidence.
The check expires when the retained worker finishes; it cannot later be reused.

`compaction_adoption_records.load_adoption_record` verifies the canonical row,
full link codec/hash, original successor, immutable step fingerprint and basis,
exact original graph request/position/drain and the matching command receipt.
It deliberately does not require the historical step to remain unsent or its
original segment to remain latest. The loader also reconstructs the original
logical command from the verified successor and original Run limits, validates
its immutable preparation receipt, and requires exact equality with the link.
The service separately checks current sources and first-insert unsent state in
the final UoW.
No sending or adopted-source branch has been enabled in ModelGateway.

Three changed/new production modules passed strict, nonincremental mypy with
normal imports, including the final isolated acceptance checkout. Independent
narrow static review of those modules and required dependencies found no
definite blocker; it does not substitute for the actual consumer results.

The three migration cases plus four architecture checks passed together in
5.021s without skips. Four focused record-validation tests passed in 0.410s:
original encoded graph hashes, changed advance command even with a recomputed
digest, unverified/malformed original drain, and an orphan receipt. The segment
cases use explicitly synthetic metadata and an in-memory SQLite row; they
exercise stored corruption checks, not live proof or successful adoption.

## Runtime Fixture And Initial Failures

Six consumers reuse A107's actual accepted-summary/ready/replacement/successor,
original GraphCoordinator and tracked saver. The Run itself is the existing SQL
fixture; the summary request uses an offline ChatModel, while all original
business transactions, source bytes, preparation count and graph links are real.

The first positive attempt failed before adoption in 74.796s: the summary was
already at compaction_ready after its fourth advancement, but the old helper
did not inspect that final result. Its check now includes that result without
increasing the advancement bound. Subsequent 59.606s and 65.771s runs also failed
before adoption: the 10-second summary attempt timed out, then a retry completed.
Explicit diagnostics show unknown/MODEL_TIMEOUT followed by completed/None.
Asyncio reported synchronous send-task intervals of 10.015s and 10.625s. No
adoption result is claimed from those runs.

This separate responsiveness problem is A-BUG-013 in bug-list-a1-a2.md. Its
exact production hotspot is unprofiled and no repair is included here. The
new adoption fixture explicitly configures its offline summary dispatch to
30 seconds; existing compaction fixtures retain the original 10-second default.
No product timeout, Provider implementation or dispatch validation is changed.
This round does not claim that 10-second attempts or responsiveness are fixed.

State10 still refuses successor adoption-gate progression and sending, even
after a business adoption row exists. A future explicit state11 Run must use
the new adopted graph and original current/live checks. No existing checkpoint
is reinterpreted, and historical pending registration is never rewritten.

## Accepted Runtime Results

All six cases in `tests.runtime.test_compaction_adoption` passed in 351.832s
without skips on isolated `911c318` plus these adoption changes. They prove:

- Original stopped link, full immutable preparation and final allowed ordinal
  are adopted once; replay makes no writes, and history remains readable after
  the original owner stops. Original rows, checkpoints and artifacts remain.
- Passive caller cancellation retains the real reader/worker until commit;
  capture, ingress and graph reentry refuse while it is held. The scoped final
  transaction callback expires when that original worker completes.
- A failed post-commit graph reinspection retains the original row/receipt.
  The next call reads the same adoption without writing or sending again.
- Pause or source invalidation after byte inspection refuses the final commit.
- Damaged original logical receipt is a storage fault, never reconstruction or
  deletion of the existing adoption, and closes the original coordinator.
- A real SQL failure after both row and receipt insertion rolls both back,
  broadcasts shared storage fault and retains the original workspace claim.

Four stored-record tests plus four architecture checks passed together in
2.160s without skips. Strict nonincremental mypy passes the three production
modules. Final independent static review found no definite blocker. No real
credentials, paid requests, public/profile/CLI activation or push occurred.

B138 arrived during this acceptance run. Its `0d8e666` graph changes were then
cherry-picked as equivalent `4fff427` into the same isolated checkout. Only the
affected positive original-link consumer was repeated: it passed in 72.776s
without skips. The original import paths were checked; the six-case matrix was
not repeated. Production/test normalized Git blobs match the main integration.

The main integration preserves concurrent storage, preparation, telemetry,
graph replan and desktop changes. A108 modifies only the stopped coordinator
adoption entry and two new production modules, its explicit mypy entries,
focused tests/evidence and A-BUG-013 intake. Migration45 is not republished.

Remaining execution work uses B138 `0d8e666`'s explicit state11: extend the
runtime's version selection deliberately; implement the original adopted hook;
bind actual active request/retry proof to the adopted source/Provider and final
send fence; then consume the successor's accepted role result. None of those
permissions follows merely from reading an adoption row. Actual history after
a successor send is deferred to that future consumer, not claimed by this round.
