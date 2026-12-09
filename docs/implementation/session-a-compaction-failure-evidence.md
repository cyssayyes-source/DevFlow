# A121 - Original Final Summary Failure Evidence

Status: implemented internal read-only interface. No fallback decision or new
graph/profile is published in this round.

## Interface

`runtime.compaction_failure.StoppedCompactionFailure(original_coordinator,
original_runtime).inspect(expected: GraphPosition)` returns an immutable
`InspectedCompactionFailure` containing the original stopped proof, error code,
canonical request/result bytes, optional original response reference, retirement
reference and canonical evidence bytes/hash.

The policy is `retired-summary-response-invalid.v1`. Its first supported failure
is exactly `MODEL_RESPONSE_INVALID`. Eligibility requires all of:

- The original stopped/drained `compaction_result` graph proof, a real
  `PreparedLogicalModel` and a `fault` outcome naming the original attempt.
- Exact original registration, complete prepared input and logical receipt,
  step fingerprint and current Run/source/configuration/control authority.
- A failed step with no current/accepted attempt or adopted response; the
  named attempt is the latest, actually started, failed and not awaiting retry.
- Complete `model-attempt.v1` request/result bindings. The result is failed,
  response-incomplete, finish=error and has no continuation; its error equals
  both the original attempt and graph outcome.
- Positive local retirement of that same epoch/worker/attempt, request task
  finished and Provider closed. No unretired attempt exists for the Run.
- For a subsequent attempt, the exact preceding ready retry resolution and
  original receipt/history. A missing or superseded resolution is refused.
- Original initial usage evidence, canonical usage hash and conservative charge.
  Later trusted billing revisions may update current totals without rewriting
  the original result or this initial evidence.
- Actual summary input/source material and, when present, original failed
  response bytes/hash/size. A legitimate null response does not invent a remote
  response. Registered but missing or damaged originals remain storage faults.

SQL/current/source facts are checked before and after artifact reads while the
coordinator retains its actual read task and original driver. Repeated caller
or owner cancellation cannot release the worker before inspection finishes.
The existing lifecycle wrapper broadcasts source SQL/contract/artifact faults;
pause and other `AdmissionDenied` results remain business refusals.

This policy does not classify authentication, credentials, request/source,
storage, retryable network/timeout, cancellation or cleanup uncertainty as a
recoverable summary failure. In particular, `unavailable` currently often means
`MODEL_ATTEMPT_UNSETTLED` or `MODEL_RETIREMENT_UNVERIFIED`, not a final failed
summary. A historical `MODEL_STEP_FAILED` without its original attempt also
does not satisfy this interface.

## Verification

Actual SQLite, actual tracked saver/GraphCoordinator, original source and logical
preparation services, Gateway and offline OpenAI ChatModels are used. The Run
and source-history creation are the established explicit SQL fixtures from
`test_stopped_compaction`; this is not normal desktop creation or installed
acceptance. No paid request or real credential is involved.

Eight distinct new cases passed across the focused runs:

- Original response-format failure, repeat inspection and trusted late usage
  preserve the original evidence and perform zero additional sends/writes.
- A duplicate-member HTTP response is rejected before a response artifact is
  available; its null response and unknown usage are preserved.
- Original rate-limit retry followed by final response-format failure retains
  the ready decision, counts one logical step and uses exactly two requests.
- Pause and changed original input remain business refusals with healthy status.
- Persisted result corruption seals shared health and original owners.
- Missing registered failed-response bytes propagate the original artifact fault.
- Passive caller and repeated read-owner cancellation retain the actual worker.
- Uncertain terminal status, missing retirement, pending retry and active attempt
  all refuse evidence; the fixture originals are restored by transaction rollback.

The first positive case passed in32.037s. The initial seven-case run took172.637s:
five passed and two failed because this new inspector's `ValueError` catch also
caught `AdmissionDenied`. The local fix explicitly rethrows `AdmissionDenied`
before converting persistent decoding errors. The two failed cases plus the
additional uncertainty/retirement case then passed in69.600s, no skips. No
unrelated long matrix was repeated. Four architecture cases plus the existing
accepted-summary read consumer passed in33.604s, no skips. Total:13 distinct
cases ultimately passed. Test method setup was corrected before its first run
to use the original `scheduler.set_pause(PauseCommand(...))` API.

Commands:

```powershell
uv run --no-sync python -m unittest -v tests.runtime.test_compaction_failure.CompactionFailureTests.test_original_failure_repeated_inspection_and_late_usage_do_not_change_evidence
uv run --no-sync python -m unittest -v tests.runtime.test_compaction_failure
uv run --no-sync python -m unittest -v tests.runtime.test_compaction_failure.CompactionFailureTests.test_invalid_body_has_no_fabricated_response_and_cannot_promote_other_outcomes tests.runtime.test_compaction_failure.CompactionFailureTests.test_pause_and_changed_original_source_remain_business_refusals tests.runtime.test_compaction_failure.CompactionFailureTests.test_uncertain_attempt_or_missing_retirement_never_becomes_final_failure
uv run --no-sync python -m unittest -v tests.integration.test_architecture tests.runtime.test_compaction_execution.CompactionExecutionTests.test_original_summary_executes_and_stopped_exchange_is_read_only
uv run --no-sync python -m mypy --no-incremental backend/src/devflow/runtime/compaction_failure.py
```

The ordinary normal-import nonincremental strict mypy check passed the new
production module. An independent read-only analysis of original Gateway,
result/retirement/retry/usage semantics informed the policy; it was not an
independent review or execution of this final implementation.

Tests used the shared checkout with pre-existing concurrent edits. Relevant
SHA256 values remained:

- `infrastructure/sqlite/database.py`:
  `4a865abab0b7936ae125718a00b1f1189e5ac3b364f97dedc3c203d22d8bf06c`.
- `runtime/models.py`:
  `9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`.
- `runtime/model_dispatch.py`:
  `289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.

Those hunks are not part of A121. This is not a clean-build or installed claim.

## Next Boundary

The evidence is not stored as an artifact or command receipt here. The following
business round must independently prove original input capacity, persist the
failure decision and same-source suppression atomically, and recheck current
authority when preparing/sending the ordinary task. It cannot infer fallback
from an exception, missing record or this method merely existing.

B170 `fccd599` designs a separate fault graph/state13 and codec. Published
state12 only accepts the prior accepted-summary fallback and remains unchanged.
This round adds no migration, frozen contract, graph, profile, CLI capability,
dependency, installer or default startup change. B6 and the overall A goal
remain open. Deleted Langfuse was not restored or exercised; no new worktree or
push. Only the new module/test and these A evidence documents belong to A121.
