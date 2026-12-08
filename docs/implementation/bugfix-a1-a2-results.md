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
