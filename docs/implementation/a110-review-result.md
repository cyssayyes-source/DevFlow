# A110 Compaction Driver Review

Review scope: read-only static review of `compaction_driver.py`, the `run_driver.py` changes, and `test_compaction_run_driver.py` in isolated `codex/a110-compaction-driver`, based on `a1f5ea9619c45f93b8d53c03838d375fa6a1e882`. The review followed the existing publication, reader, retry, and failure services only as needed to assess their composition. No production file was changed and no test suite was started during this review.

The reviewer previously owned the supporting `dispatch.py` / `failure.py` implementation verification and the new loop-failure tests. The pump review is independent of its implementation; the supporting implementation and its tests are not presented as independently authored review work.

## Result

No definite blocking issue was found in the reviewed A110 pump changes.

- The constructor requires the exact state11 graph/state pair together with an explicit original `CompactionRunBoundary`. It rejects that boundary for other graph/state pairs and checks the original runtime and coordinator identities. There is no implicit profile, compiler, or old-Run switch.
- Existing health, maintenance, terminal, cancellation, failure, deadline, and pause handling precedes compaction publication. The publication services then recheck their original source, owner, and admission facts in their transactions; the initial pump state read is not the sole authorization.
- At `compaction_ready`, the pump awaits original ready registration, replacement evaluation, and successor registration in that order. A non-useful evaluation explicitly refuses without advancing or silently falling back to the ordinary task. A nonaccepted `compaction_result` is inspected and explicitly refused.
- At the nested `successor_adoption_gate`, the pump awaits conditional adoption before graph advancement. The existing graph gate and active successor send/retry checks still require that original adoption. The new helper does not directly send a request or fabricate a link.
- Publication remains inside the original retained turn. `RunDriver.wait()` shields the original loop, the loop shields its turn, and coordinator reader tasks remain registered until their original work completes. The existing join helper retains synchronous publication workers through cancellation. `capture_idle()` rejects an active turn or cleanup, and drain joins the retained turn even if its outer loop was cancelled.
- For state11 retry positions, polling uses `ModelRetryService.should_advance`; the original graph retry gate remains responsible for committing the actual decision. The old Gateway boolean path is not used for state11.
- The three limit gates are handled before generic advancement. The new compactor limit conversion requires the original stopped compaction result and complete typed limit. Failure origin validation allows the additional compactor/successor gates only for exact state11 and retains the original logical receipt, segment, and drain checks. No counter-only or fabricated limit proof is introduced.

## Test Review And Evidence

The pump fixture starts from an empty checkpoint store and lets the original pump perform graph advancement. Its SQL-created Run/profile configuration, source selection, fixed semantic clock, and offline responses remain explicit fixture inputs. `configure_from_run` is replaced for the unpublished state11 fixture, so these tests do not establish production profile selection or owner/bootstrap integration.

The reviewed assertions cover pause before ready publication, cancelled passive waiting while an actual ready worker is blocked, busy capture refusal, original successor adoption and send, final-slot successor refusal, and explicit no-benefit refusal. The positive case now expects the actual cancellation outcome `("cancelled", None)`. Final pump execution results are supplied by the implementation owner; this reviewer did not rerun those cases.

Earlier verification performed by this reviewer in the same isolated worktree:

- `tests.runtime.test_compaction_loop_failure`: 3 tests passed in 56.209 seconds, no skips. These cover original compactor limit settlement, cancelled settlement waiting, corrupt original limit receipt, and state10 rejection.
- The following three old regression methods passed together in 96.256 seconds, no skips:
  - `tests.runtime.test_loop_failure.LoopFailureTests.test_current_position_and_original_reader_required_before_stop`
  - `tests.runtime.test_loop_failure.LoopFailureTests.test_missing_logical_receipt_faults_before_failure_intent`
  - `tests.runtime.test_loop_failure.LoopFailureTests.test_cancellation_has_priority_over_original_limit_intent`
- Nonincremental mypy passed for `backend/src/devflow/runtime/dispatch.py` and `backend/src/devflow/runtime/failure.py`; compileall and `git diff --check` passed.

No additional retry-wait pump case, direct retained-turn cancellation case, or `compaction_result` pump execution was run by this reviewer. The corresponding existing service and ownership paths were checked statically. This narrow review does not establish full production owner composition, automatic selection, desktop acceptance, or B6 release readiness.

## Reviewed Source Digests

SHA256 values observed during the final static review:

| Path | SHA256 |
| --- | --- |
| `backend/src/devflow/runtime/compaction_driver.py` | `7de378a3f376c473b2a0ca3261ccf33a35a6880f0f34337d643ea5c9bbd41cbd` |
| `backend/src/devflow/runtime/run_driver.py` | `8821f70ebe97e7d8a5a7cbdd9d4537fa23008b23d679231c853798f52fe30db3` |
| `backend/src/devflow/runtime/dispatch.py` | `7ee02ecf55e1116ec58c4ae10097c4bb4f364bea006fbcc31bb013543811dff6` |
| `backend/src/devflow/runtime/failure.py` | `cebc4b82510c4e04b9aa9f9e6a3c6aecb5dc5fa037c738efe984d2cbca986cf4` |
| `tests/runtime/test_compaction_run_driver.py` | `0b9b78522c0124e3487eeb91bad553ca07664fd6f3e315769eabec482fb8fa47` |
