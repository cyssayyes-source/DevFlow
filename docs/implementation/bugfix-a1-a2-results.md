# A1/A2 Retry Bugfix Results

Date: 2026-12-07. Writer: the user-assigned A1/A2 bugfix chat.

The released A65 candidate in [bugfix-a65-handoff.md](bugfix-a65-handoff.md)
has been completed and verified for A-BUG-006 through A-BUG-010, including the
B-BUG-002 active retry proof. This chat did not create a commit or stage another
owner's changes. The intake owners can use this record to update their
acceptance status; subsequent commit evidence is recorded in the follow-up.

## Scope And Result

| Item | Result |
| --- | --- |
| A-BUG-006 | The actual-owner fixture creates its Run in an independent Session and uses the correct PauseCommand arguments. It observes the retained driver's own boundary read, avoiding a competing checkpoint reader. Both owner scenarios pass. |
| A-BUG-007 | Reserved graph positions use the existing graph document codec instead of dataclass tuples. All nine receipt cases pass. |
| A-BUG-008 | A retryable `unknown` fallback is accepted only with the matching original request/result and complete local retirement. Missing retirement and foreign worker/epoch are refused. |
| A-BUG-009 | Plan/evidence supersession requires original registered lineage and positive current facts. Missing heads, unexplained cleared heads, corrupt original plans, missing candidates and corrupt dependency dispatch facts are refused. An explicitly recorded replan and valid evidence growth remain supported. |
| A-BUG-010 | Receipts validate exact keys, types, identity, full prepared step/outcome, disposition, reason and original facts. Later retry checkpoints revalidate earlier receipts against the same request/result/retirement. The original step fingerprint and full attempt request are checked before any decision. |
| B-BUG-002 | Resolution requires the original active coordinator/adapter, exact controlled graph and retry leaf, matching reserved position and durable full step/outcome. Stopped/historical readers, pending writes, stop during verification and owner changes cannot authorize resolution. |

A-BUG-001 through A-BUG-005 were already accepted before this work. A-BUG-011
was completed independently by A2 in `34fce81`; its actual retained-driver and
negative-regression evidence is in
[bugfix-observation-pause.md](bugfix-observation-pause.md). No files owned by
that repair were edited here.

## Implementation

- `runtime/model_retry.py`: original-fact validation, strict replay and
  cross-checkpoint receipt validation, positive plan/evidence proof.
- `agent/graph_adapter.py` and `runtime/dispatch.py`: the released active-proof
  bridge, verified against the real saver and original execution owner.
- `runtime/agent_runtime.py` and `runtime/execution_owner.py`: the released
  injection of that coordinator proof into the controlled retry service.
- `tests/runtime/test_model_retry.py`: nine focused transactional cases.
- `tests/runtime/test_model_retry_sources.py`: two real registered-source,
  SDK, plan and adoption-lineage cases.
- `tests/agent/test_model_retry_gate.py`: three real nested-checkpoint cases.
- `tests/integration/test_model_retry_resolution.py`: two actual-owner offline
  HTTP scenarios, including a changed-owner check after the actual saver read.

Receipt replay preserves the original disposition. Fresh decisions still
require live control, authorization, source and budget checks. A ready receipt
does not bypass the Gateway's final reservation/send admission. Supersession
and receipt insertion remain one transaction. No checkpoint migration, public
operation, provider credential access or paid model request was introduced.

## First Verification

Run from the repository root with `PYTHONPATH=backend/src` and
`.venv/Scripts/python.exe`. There are 24 distinct passing targeted cases, with
no skips; these were verified in the following invocations rather than a single
all-green combined run:

| Invocation | Evidence |
| --- | --- |
| `-m unittest tests.runtime.test_model_retry -v` | 9 passed, 17.014s. |
| `-m unittest tests.integration.test_model_retry_resolution -v` | 2 passed, 125.986s. Covers bounded waiting, exact due retry, unchanged original request/attempt, guidance before due, confirmed fresh input and original cancellation. |
| `-m unittest tests.runtime.test_model_retry_sources tests.agent.test_model_retry_gate tests.agent.test_prepared_model_gate -v` | The 3 retry-gate and 8 existing prepared-step cases passed. The combined invocation failed on the two source fixture issues recorded below; it is not claimed as an all-green suite. |
| `-m unittest tests.runtime.test_model_retry_sources -v` | Evidence growth, missing-candidate and corrupt-lineage case passed. Missing-plan case still hit the fixture generation constraint; see below. |
| `-m unittest tests.runtime.test_model_retry_sources.RetrySourceTests.test_missing_plan_is_refused_but_recorded_replan_is_positive_supersession tests.integration.test_model_retry_resolution.ModelRetryResolutionTests.test_wait_is_bounded_then_ready_reuses_original_step_and_final_send -v` | Both passed, 96.092s, after correcting the plan fixture. This reran the due-retry owner scenario with the additional post-read owner-change rejection. |

Final strict normal-import mypy command:

```text
-m mypy --no-incremental backend/src/devflow/runtime/model_retry.py backend/src/devflow/agent/graph_adapter.py backend/src/devflow/runtime/dispatch.py backend/src/devflow/runtime/agent_runtime.py backend/src/devflow/runtime/execution_owner.py
```

Result: success, no issues found in all five source files. All commands from
that repair round completed.

## Retained Failure History

- Original handoff: four receipt cases passed in 8.498s; this did not cover
  source corruption, the active retry leaf or actual-owner behavior.
- First actual-owner pair: one failure and one error in 193.664s. The guidance
  case observed `GRAPH_OWNER_ACCESS_BUSY`; the due case timed out awaiting the
  second HTTP call. The fixture performed an extra stopped-boundary inspection
  concurrent with the retained poller. Observing the driver's own completed
  read removed that test-side conflict. The 90-second waits were not increased.
- First expanded receipt suite: seven errors in 14.993s because corruption
  injections hit immutable SQLite triggers before reaching the verifier.
  Injections now remove those guards only within rollback-only fixture
  transactions. Production migrations and constraints are unchanged.
- First source/gate/prepared combined run: 13 cases in 240.653s, with one
  source setup `MODEL_TIMEOUT` and one source fixture `Plan pointer is retained`
  error. All 11 graph cases passed. The SDK timeout was retained unchanged and
  the source cases were rerun serially.
- Second source run: two cases in 57.849s. The evidence case passed; the plan
  fixture failed `Plan pointer requires a monotone generation`. The fixture now
  increments generation when clearing the head. The final targeted pair above
  passed without relaxing production guards or timeout values.

## First Candidate Identity

SHA-256 values at the first verification. The follow-up below supersedes the
two changed files' hashes.

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_retry.py` | `3F5FAAF091EB72BE4B2093890B2F3BF92D487244C4BECAD763E0D2E3D931962A` |
| `backend/src/devflow/agent/graph_adapter.py` | `740F85689D709391EC40B8B1E8FA07307F8A10D00AD0004104284288E7201EC3` |
| `backend/src/devflow/runtime/dispatch.py` | `8830DC8698643296400853C0FB05F57AC7DC93ED1673B14DFD9B44C0FD3AFE3E` |
| `backend/src/devflow/runtime/agent_runtime.py` | `A285656691B501CA5FB819204EC7993627D0418E80356347DAAA3F18C9D1CDCE` |
| `backend/src/devflow/runtime/execution_owner.py` | `2D7F8B489C9B91F698DC54B0E9172CBB509798546DADE13F3D7A3080A8187E3B` |
| `tests/runtime/test_model_retry.py` | `347AC4205A572DB599DBC52AF030765E24246083ADB30C948722799EBAA10F07` |
| `tests/runtime/test_model_retry_sources.py` | `857C760A326A20F0D6295D89B25CBA1ED281DFD285AC9F4C609099D519D8D41F` |
| `tests/agent/test_model_retry_gate.py` | `A7A47216D6FA6C7E86E9412FD36C2C0443C7F95FBB39A254C16BA3C83CCACCE1` |
| `tests/integration/test_model_retry_resolution.py` | `07A939E9901E9F021D6922C67A2279A2DD6FD683BEB98D24B4A7FE1D00E3F0B6` |

## Follow-Up: Budget Precedence

User request: continue repairs. This follow-up stays within the A65 retry
decision and its existing focused test module. No messages were sent to other
chats. During final verification, the shared repository incorporated the source
and test changes in `e0d9278`; `git diff --quiet e0d9278` over these two paths
confirmed they match that commit. This chat did not perform that commit.

Finding `A65-FOLLOWUP-001`: `_decision` returned `superseded` for pending input
or changed sources before reading the budget account. This bypassed both
`MODEL_BUDGET_EXHAUSTED` and `MODEL_RETRY_BUDGET_MISSING`, contrary to the
documented retry boundary. A missing account could therefore commit a
superseded step and receipt instead of faulting.

Reproduction, before the fix:

```text
-m unittest tests.runtime.test_model_retry.RetryReceiptTests.test_exhausted_budget_precedes_input_or_source_supersession tests.runtime.test_model_retry.RetryReceiptTests.test_missing_budget_during_input_change_faults_without_supersession -v
```

Both cases failed in 5.357s, with seven failed assertions: input/source changes
each bypassed the attempt, token and active-time limits, and a missing budget
account did not raise a storage fault. These are reproduced defects.

Fix: move the existing budget checks before input/source supersession, inside
the same transaction. No limit or budget formula changed. Original committed
receipt replay retains its existing behavior. The public resolver regression
also verifies that a missing account leaves the original step in `retry_wait`,
writes no receipt, starts no additional provider and marks storage unhealthy.

Verification command:

```text
-m unittest tests.runtime.test_model_retry tests.integration.test_model_retry_resolution -v
```

Result: all 13 cases passed in 150.040s, with no skips. This includes the two
actual-owner scenarios for due retry and guidance before due. Strict
normal-import `-m mypy --no-incremental backend/src/devflow/runtime/model_retry.py`
also passed. All test/type-check commands completed.

Current changed-file SHA-256 values:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_retry.py` | `FE740AC321DF31636CB0717E88E2A8CE2504A731EDD66614A7F8EBD84135DC2D` |
| `tests/runtime/test_model_retry.py` | `22B8208211D8C9B6A65B9B2E8ED55B69AE0B0495D44C7EA44B48DEAE052AA037` |

## Follow-Up: Storage Fault Classification

User request: continue repairs. All intake items were closed when this round
started. These two additional reproduced defects are within the existing retry
service and its focused tests. No messages were sent to other chats, and the
reporter-owned intake was not edited.

- `A65-FOLLOWUP-002`: a corrupted stored receipt `request_hash` escaped as
  `IdempotencyConflict`, which the public retry methods exempt from storage
  fault handling. The internal receipt key is itself the request digest, so
  this mismatch indicates corrupt storage. `_prior` now translates it to
  `MODEL_RETRY_RECEIPT_CORRUPT`, covering original replay and later-checkpoint
  history validation.
- `A65-FOLLOWUP-003`: invalid stored step JSON escaped `_facts` before its
  validation handler, and non-object attempt documents failed with
  `AttributeError` inside the Gateway validator. Step parsing errors now
  become `MODEL_RETRY_STEP_CORRUPT`, and attempt documents must be JSON objects
  before validation. These failures reach the public storage fault handler.
  Ordinary step binding and protocol refusals remain `AdmissionDenied`.

Before-fix reproduction, with `PYTHONPATH=backend/src` and
`.venv/Scripts/python.exe` from the repository root:

```text
-m unittest tests.runtime.test_model_retry.RetryReceiptTests.test_internal_receipt_hash_mismatch_faults_during_replay tests.runtime.test_model_retry.RetryReceiptTests.test_internal_receipt_hash_mismatch_faults_at_later_checkpoint tests.runtime.test_model_retry.RetryReceiptTests.test_persisted_model_documents_reject_nonobject_and_invalid_schema tests.runtime.test_model_retry.RetryReceiptTests.test_corrupt_stored_step_faults_public_polling tests.runtime.test_model_retry.RetryReceiptTests.test_corrupt_stored_attempt_faults_public_resolution -v
```

Result: five cases ran in 9.453s with two assertion failures and nine errors
(including seven document subcase errors). This failed evidence is retained;
the failures were not fixture timeouts or constraint failures.

Final verification:

| Invocation | Result |
| --- | --- |
| `-m unittest tests.runtime.test_model_retry -v` | All 17 cases passed in 30.218s, no skips. Six added cases cover corrupted receipt hashes, nine malformed document subcases, public polling/resolution health transitions, and invalid caller steps that must leave storage healthy. |
| `-m mypy --no-incremental backend/src/devflow/runtime/model_retry.py` | Strict normal-import check passed, no issues in one source file. |
| `git diff --check -- backend/src/devflow/runtime/model_retry.py tests/runtime/test_model_retry.py docs/implementation/bugfix-a1-a2-results.md` | Passed. |

The public corruption regressions verify no new receipt or provider request.
Existing valid replay, wait-to-ready, budget, binding and atomicity tests also
pass. Actual-owner integration scenarios were not rerun for this localized
exception-classification change; the previous round's 13-case evidence above
remains separate. All verification commands completed.

These source/test changes are uncommitted on top of `e0d9278` at verification.
This chat did not stage or commit files. Current SHA-256 values supersede the
earlier hashes for these two files:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_retry.py` | `529C00B905FAE0F2CB5667661D0C8F82A0EECACDF97FD8808795D5A0150B2F63` |
| `tests/runtime/test_model_retry.py` | `CBC3A390CA30A1A4E24F8A810FF5D3BA78C22BD98A55E2DEB17D554660465116` |

## Follow-Up: Combined Catalog Startup

On 2026-12-08, the next continued repair addresses the newly reported
`A-BUG-012`. Its independent performance, transaction/ownership regressions,
original Node-owned startup gate and isolated package evidence are recorded in
[bugfix-a12-startup.md](bugfix-a12-startup.md). The retry fixes above are already
incorporated in `0db71d1`; this round does not edit retry code or tests.

The A-BUG-012 repair candidate now passes both required startup paths. Combined
catalog preparation decreased from 27.881s to 5.781s, and the original Node-owned
combined startup passed in 16.072s under its unchanged 20-second gate. The first
isolated package still failed relocated startup; that failure is retained.
Build-time checked-hash Python bytecode then removed repeated source compilation
without caching application validation results or allowing runtime package writes.

The second isolated package, payload
`1a0df52c79b82951b16cd16e4b10ceeed3b837ad870517e81771e40b9ea569e0`, passed the
unchanged `packaged-application.electron.mjs` on its first run: Chinese/space-path
relocation, private runtime, environment isolation, assets, single instance,
managed exit, same-profile restart and unchanged package hashes. Supporting
evidence includes 91 distinct passing Python cases (one existing Windows symlink
skip), strict checks for seven production modules, and eight passing Node build
and package-verifier tests. All commands ended. The candidate is uncommitted and
ready for reporter review; the intake and C-BUG-006's separate source-question
workflow remain unchanged. No other chat was messaged.

The startup repair above was subsequently committed at the user's request as
`41608a7` (`fix(startup): reduce catalog and packaged Python startup costs`).

## Follow-Up: Snapshot Failure Cleanup

Date: 2026-12-08. The user requested continued repairs. No new A1/A2 intake
item had been added, so this round inspected the shared SQLite read lifecycle
adjacent to A-BUG-012. It found and reproduced an existing independent cleanup
defect: `SqliteDatabase.snapshot()` skipped `connection.close()` when rollback
raised. An outstanding WAL read transaction could therefore remain held after
the snapshot scope exited.

Before-fix reproduction, using `PYTHONPATH=backend/src` and
`.venv/Scripts/python.exe` from the repository root:

```text
-m unittest tests.storage.test_sqlite.SqliteTests.test_snapshot_rollback_failure_releases_wal_reader -v
```

Result: one test in 0.345s, with two failing subcases. Real SQLite WAL readers
were retained while a connection subclass injected failure before rollback.
Both a normally completed snapshot body and a failing body left
`PRAGMA wal_checkpoint(TRUNCATE)` returning `(1, 1, 0)` after scope exit,
instead of `(0, 0, 0)`. Fixture cleanup independently closed all connections.
This proves cleanup failure under an injected rollback error; it is not a
reported physical disk fault or a new startup timing failure.

The production change only places `close()` in a `finally` around rollback.
Rollback errors still propagate, with any body error preserved in the exception
chain. Normal snapshot isolation, read-session reuse and write transactions
retain their existing behavior. The regression verifies WAL checkpoint
completion and that the failed reader is closed. Its final exception-chain
assertions also prevent the expected rollback error from masking a failed
assertion inside the snapshot body.

| Invocation | Result |
| --- | --- |
| `-m unittest tests.storage.test_sqlite tests.storage.test_read_session tests.storage.test_catalog_read_session tests.runtime.test_catalog_startup -v` | 63 passed in 33.860s, no skips. Includes WAL release, existing rollback/ownership cases and bounded startup connection counts. |
| Targeted regression above, after strengthening exception-chain assertions | Passed in 0.412s, both subcases. |
| `-m mypy --no-incremental backend/src/devflow/infrastructure/sqlite/database.py` | Strict normal-import check passed for one production module. |

This follow-up changes only `database.py`, `tests/storage/test_sqlite.py` and
this evidence record. It is uncommitted at verification. The prior immutable
package and its installed acceptance remain evidence for `41608a7`; this
localized cleanup fix did not rebuild or rerun the installation test. All test
and type-check commands completed. No intake changes or messages to other
chats were made.

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/infrastructure/sqlite/database.py` | `C0A48281A6E5B286B7C872271522E265FCBBB3E1754B3286ED2B5864EF2F8DE2` |
| `tests/storage/test_sqlite.py` | `3E81653E9E6C22D378F817335FB0A1082B8750AA790B4BD1E582634AC7DF7A52` |

## Follow-Up: Failed Rollback Cannot Commit

Date: 2026-12-08. Continued inspection of the same SQLite transaction lifecycle
reproduced a separate defect in `SqliteUnitOfWork.rollback()`: a rollback error
left the unit of work writable. If the caller caught that error, `execute()`
and `commit()` could still succeed and persist the data it had tried to discard.

The regression uses SQLite's real authorizer to reject `SQLITE_TRANSACTION`
`ROLLBACK` with `SQLITE_AUTH`, then removes that rejection so cleanup can retry.
It first stages a Run, its event and its command receipt in the original
transaction. Before the fix, all five assertions failed: execution and commit
were allowed, and each of the three tables retained one committed row.
This is an actual SQLite rollback refusal in a controlled test, not a reported
physical storage fault.

Reproduction uses `.venv/Scripts/python.exe` with `PYTHONPATH=backend/src`:

```text
-m unittest tests.storage.test_sqlite.SqliteTests.test_rollback_failure_cannot_be_caught_and_committed -v
```

Before-fix result: one test in 1.622s, five failed subcases. The fix marks the
unit of work failed whenever rollback raises, using the same failure handling
as commit. It leaves the transaction active until rollback succeeds so original
scope cleanup can still retry and close the connection. The original error
continues to propagate. Failed connection-close ownership remains unchanged.

Verification:

| Invocation | Result |
| --- | --- |
| `-m unittest tests.storage.test_sqlite tests.storage.test_write_barrier tests.storage.test_provider_configuration_transactions tests.storage.test_read_session -v` | 48 passed in 22.788s, no skips. Includes refusal of post-failure operations/commit, zero persisted Run/event/receipt rows, original connection closure and writer release, plus the preceding snapshot cleanup regression. |
| `-m mypy --no-incremental backend/src/devflow/infrastructure/sqlite/database.py` | Strict normal-import check passed for one module. |
| Scoped `git diff --check` | Passed. |

This round changes the same three files as the preceding cleanup repair. Both
follow-ups remain uncommitted; all commands completed and no messages were sent
to other chats. The intake was not edited. Current hashes supersede the preceding
snapshot-only hashes:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/infrastructure/sqlite/database.py` | `E48D477D109EDC1CE7F6256C481752F7B2B5F6255C94898275C263A93A95FD0E` |
| `tests/storage/test_sqlite.py` | `12D61CEFEB757BFBFA1C88299B4FEB5390150FC359F5099DCCB4D621FBDC190F` |

## Follow-Up: A-BUG-013 Diagnosis

Date: 2026-12-09. The updated intake contains A-BUG-013 and A-BUG-015.
This round investigated A-BUG-013 before modifying its send path. The shared
worktree was based on `4483e5801df6a81f0772c936d8094895cb547a35` and includes
other uncommitted integration changes. These are current-worktree measurements,
not isolated comparisons with the original A108 candidate.

Two independent unittest invocations instrumented the existing
`_OwnedProvider.check` using `cProfile.Profile.runcall` and `time.perf_counter`:

- `tests.runtime.test_compaction_dispatch.CompactionDispatchTests.test_explicit_original_send_uses_owned_attempt_provider_and_default_stays_closed`
  passed in 21.013s. Its three check calls took 0.159131s, 0.157530s and
  0.161937s, with 0.478s cumulative profile time.
- `tests.runtime.test_compaction_adoption.CompactionAdoptionTests.test_actual_stopped_link_adopts_once_and_history_survives_owner_stop`
  passed in 70.694s. This invocation set only the test class attribute
  `dispatch_timeout_seconds = 10` in memory, restoring the original attempt
  bound without editing any file. Its three check calls took 0.210428s,
  0.218027s and 0.243840s, with 0.671s cumulative profile time. The test's
  original assertions retained exactly one offline request, one credential
  resolution and one transport close, plus original adoption/history checks.

The profiled checks still ran their original specification, Provider binding,
same-Provider measurement and input projection checks. The larger test spent
0.534s cumulatively in `measure_dispatch` across the three checks. The previous
10.015s/10.625s synchronous interval was not reproduced. These passing runs do
not establish a root cause, a fix, or a general responsiveness guarantee.
A-BUG-013 remains open and its original failed history remains authoritative.
No timeout, validation or production dispatch code was changed this round.

Both commands used `PYTHONPATH=backend/src;.` and the existing
`.venv/Scripts/python.exe`, and completed with exit 0. Instrumentation was
process-local and did not persist any patch. No paid endpoint or user
credential was accessed, and no other chat was messaged.

A-BUG-015 was inspected next. Its existing environment collector describes the
current process; the frozen workspace selection specifies an interpreter but
does not contain an expected child fingerprint. Choosing how that expected
baseline is established affects formal acceptance. The user was asked whether
to capture/freeze the selected workspace interpreter before approval or require
an externally supplied expected fingerprint. No environment comparison,
uncertainty reason or completion policy has been changed pending clarification.

Source hashes captured after profiling:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_dispatch.py` | `4824E66453A2575028F15D3222E311178CFEA0606BE434FD6D996A1C3A8E906C` |
| `backend/src/devflow/runtime/models.py` | `6FE480300C98F2F517F1B6732CB8ED4607337F97F24B37FD9059D8EA5C0CBDA8` |
| `tests/runtime/test_compaction_adoption.py` | `53C1F782E544226D6833D486BA410B5DC22F0D2AAC8113A0907A18635A09E284` |
| `tests/runtime/test_compaction_dispatch.py` | `9E985605AF3561D960E6805277C83EE41D865FE96E92D6468F5E84DA3302C5FB` |

## Follow-Up: A-BUG-015 Selected Interpreter Binding

Date: 2026-12-09. After the preceding clarification, the user approved capturing
and freezing the selected project interpreter before approval. The bounded repair
now binds new frozen unittest requests to that actual baseline and uses the same
interpreter for current applicability. A healthy separate environment can pass
the existing scope assessment; drift and incomplete evidence remain inconclusive.

See [implementation and actual Windows acceptance](bugfix-a15-validation-environment.md)
for exact scope, original SDK/Gateway/approval/process evidence, negative cases,
Gateway-owned cancellation/cleanup, legacy compatibility and retained failed-run
history. Historical validation observations and the reporter-owned intake are
unchanged. No messages were sent to other chats and no commit was created.
Final acceptance: 117 distinct cases passed without skips, including the 56-case
legacy/policy/API regression in 601.147s. Strict nonincremental mypy passed for
all eight changed production modules. All commands completed.

## Follow-Up: Validation Preparation Fault Preservation

Date: 2026-12-09. Fixed an additional A-BUG-015 preparation defect: caller
cancellation discarded the original worker's storage exception, and the async
entry did not close health on an uncancelled storage fault. The correction
preserves the original storage/SQLite/artifact error after joining, closes the
existing health gate and stops the Gateway. Idempotency conflicts remain caller
conflicts; prior fault reasons and ordinary admission refusals are preserved.

The six-case reproduction failed five cases in 18.114s before correction.
After correction, 16 distinct regression cases passed without skips (13 in
138.927s and three additional cases in 10.904s), including original Windows
execution and real source-artifact corruption. Strict normal-import mypy passed
for `runtime/tools.py`; scoped whitespace checking passed. See the
[detailed follow-up](bugfix-a15-validation-environment.md#follow-up-preparation-failure-during-cancellation)
for error routing, ownership, failed history and updated candidate hashes.

A-BUG-013 remains open; no dispatch validation or timeout was changed. No other
chat was messaged, no commit was created and all commands completed.

## Follow-Up: Commits And A-BUG-013 Request Measurement

Date: 2026-12-09. At the user's request, the preceding repair was committed:

- `41a1cc7` binds approved validation to the selected interpreter. Between the
  shared-index inspection/staging and commit, concurrent supervisor/SQLite async
  transaction changes were also staged and entered this commit. Its 24 files
  include that writer's seven files as well as the 17 intended validation and
  evidence files. The user was informed; shared history was not rewritten.
- `618a738` contains only the SQLite snapshot-close and failed-rollback fences
  and their storage regressions. An independent index limited that commit to
  `database.py` and `test_sqlite.py`; the normal index was then synchronized for
  those two paths.

Historical statements above that these repairs were uncommitted describe their
earlier state. The new request-measurement work is documented separately in
[A-BUG-013 evidence](bugfix-a13-dispatch-responsiveness.md). The reporter-owned
intake remains unchanged and no messages were sent to other chats.

The request's full pure check/remeasurement now runs in an owned thread task.
Cancellation and concurrent closure join it before cleanup completes, and
original input and live Provider/transport bindings are rechecked before send.
No timeout or live admission/revocation policy was changed. Acceptance covers
33 distinct passing cases without skips and strict mypy for `model_dispatch.py`.
This includes the actual original adoption consumer with its dispatch bound set
to 10 seconds in memory, which passed in 72.336s including preparation/adoption.
The original A108 10.015s/10.625s synchronous interval remains unattributed;
A-BUG-013 stays open beyond this bounded repair. The new dispatch changes are
uncommitted and all commands completed.

## Follow-Up: A-BUG-013 Final Specification Validation

Date: 2026-12-09. The preceding request repair still repeated full specification
validation synchronously after joining its worker. A new callback regression
failed in 15.786s with `[True, False]`, establishing this remaining event-loop
block independently of the original A108 timing. Complete validation and
measurement now stay in the retained worker. The final send check retains and
verifies the original immutable specification, Provider and transport identities,
unchanged request bytes and live binding/mode instead of repeating specification
validation. Each request runs its own full check; no cross-request cache is used.

The focused correction passed 18 distinct cases without skips (10 in 77.477s and
9 in 117.187s, with one expanded mutation case repeated), strict nonincremental
mypy for `model_dispatch.py` and scoped whitespace checks. Tests include actual
compactor/adapter/Gateway sending, retained cancellation/closure and refusal of
request, specification, Provider, profile or transport mutation during the worker
wait. See the [detailed follow-up](bugfix-a13-dispatch-responsiveness.md#follow-up-final-specification-check)
for failed history, selectors, boundaries and updated hashes. No timeouts or
retirement policy changed. A-BUG-013's original timing root cause is still open;
the intake remains unchanged. The correction is uncommitted, all commands ended
and no messages were sent to other chats.

## Follow-Up: Original Timeout Reason In Late Cleanup

Date: 2026-12-09. Slow owned measurement exposed a Gateway classification bug:
late cleanup always extracted the result as a user cancellation, even after a
real request timeout. The new paired-dispatch regression failed in 18.781s after
the unchanged five-second request and five-second retirement waits. Before
release, the original worker, unsettled attempt and budget remained retained;
after actual cleanup, the stored timeout had been replaced with `MODEL_CANCELLED`.

The fix passes the original timeout/cancellation facts into late cleanup instead
of hardcoding cancellation. Original partial usage remains intact, exceptions
retain `MODEL_REQUEST_FAILED`, and genuine cancellation remains cancellation.
Unknown attempts stay unknown, cannot adopt a result or gain a retry receipt,
and release their reservation only after actual original cleanup. No deadlines,
retirement proof or conservative charge rules changed.

Four focused cases passed in 25.818s, followed by both Gateway modules: 51
distinct cases passed in 182.118s with no skips. Strict nonincremental mypy for
`models.py` and scoped whitespace checks passed. See the
[detailed evidence](bugfix-a13-dispatch-responsiveness.md#follow-up-original-reason-after-late-cleanup)
for the failed tuple, actual waits, cleanup/accounting assertions, exact selectors
and updated hashes. All commands ended; the correction is uncommitted and no
other chat was messaged. The intake remains unchanged. A-BUG-013's original
ten-second synchronous interval is still unattributed.

## Follow-Up: Cleanup Ownership After State-Write Failure

Date: 2026-12-09. A real SQLite trigger reproduced loss of Gateway cleanup
ownership when the initial unknown-state write failed. Sent and unsent late
cleanup are now tracked before that write; storage failure faults health, and
cleanup retries the marker only after actual original closure. A persistent
write failure retains the reservation and creates no retirement or usage
evidence. A separate legacy Provider rejection also exposed `KeyError: 'role'`
before closure; optional role lookup fixes that path without changing validation.

The two Gateway modules passed 56 cases in 221.569s. An additional persistent
storage-fault case passed in the five-case focused run (7.358s), giving 57 distinct
passing cases without skips. Strict nonincremental mypy for `models.py` passed.
The [detailed evidence](bugfix-model-cleanup-ownership.md) records failed
reproductions, actual retained measurement-worker acceptance and final hashes.
The correction is uncommitted; no other chat was messaged and the intake is
unchanged. A-BUG-013's original ten-second interval remains unattributed.
