# A122 - Retired Summary Failure Decision

## Scope And API

This round consumes A121 `eeeab16` and records a durable original-input
decision after its original retired summary failure. It does not enable a
failure route, prepare/count another model step, send, or switch a profile.

```python
from devflow.runtime.compaction_failure_fallback import FailedCompactionFallbackService

decision = await FailedCompactionFallbackService(
    original_coordinator, original_runtime,
).register(original_stopped_position)
```

The caller must still hold the original stopped/drained `compaction_result`.
Only `MODEL_RESPONSE_INVALID`, as defined by A121's
`retired-summary-response-invalid.v1`, is eligible. Unknown, unavailable,
cancelled, unretired, pending retry, source and control failures do not become
normal fallback. A prior ready retry remains part of the original evidence;
the latest failed attempt must itself have positive local retirement.

The result is the existing internal `RegisteredCompactionFallback` with:

- `disposition="summary_failed"` and `evidence_code="MODEL_RESPONSE_INVALID"`;
- the complete original `StoppedCompactionResult`;
- `original_input_ref` pointing to the ordinary task input, not summary input;
- `evidence_ref` for the original A121 canonical failure bytes;
- `evaluation_ref=None`, because this is not a replacement evaluation;
- `decision_ref="compaction_fallback_" + sha256(binding)`;
- the complete canonical `binding` and Run-local `suppression_sha256`.

The binding format is `devflow.compaction-failure-fallback.v1`, policy
`original-input-after-retired-summary-failure.v1`. Its exact seven fields are
`format`, `policy_id`, `evidence`, `evidence_ref`, `evidence_sha256`, `original`,
and `suppression`. `original` fixes the original input/manifest/assembly/tool
exposure references, source basis, frozen dispatch hash, measurement and capacity.

## Persistence And Ownership

Migration `0049_failed_compaction_fallbacks.sql` adds an immutable failure
decision table and extends the existing fallback receipt guard. No old rows or
definitions are rewritten. Ready, replacement, successor, accepted-summary
fallback and failed-summary fallback are mutually exclusive. The SQL origin
requires the original summary role, Run/epoch, latest started failed attempt,
complete local retirement and no unretired attempt in that Run.

Artifact registration, the decision and the command receipt commit in one UoW.
The receipt retains scope `compaction_fallback:<run_id>`, key equal to the
original summary request ID, original `fallback_command(proof)`, status201,
and response `{binding, sha256, decision_ref}`. A publication before a failed
transaction may leave an unregistered content-addressed file; it does not leave
an artifact row, decision, receipt or suppression authority.

Before registration or replay the service rechecks A121's original attempt,
result, initial usage and retry history, original source material and all current
control/configuration authority. It reads the complete ordinary input and uses
the same Provider projection/meter as its original frozen dispatch. Measurement
must match exactly and fit actual token/request/message capacity. No credential
or HTTP access occurs during this measurement. No artificial unlimited limits
or refunds are introduced. Later usage corrections retain the original initial
evidence without recreating the decision.

The historical loader is separate from current admission. It checks original
SQL records, logical preparation, immutable request/result/retirement, initial
usage, original ready-retry receipts, artifact registrations and complete receipt
binding. A paused Run's historical decision remains readable; that fact does
not permit a new registration or send. The aggregate loader detects conflicting
families and orphan receipts. Suppression validates every retained decision
before index filtering, so it cannot silently lose a damaged index projection.
It uses the existing ordered formal-source key, independent of role/request/unit
IDs; changed source validity or frozen policy produces a different key.

The coordinator retains the actual worker through publication and commit even
when the passive caller or read-owner is cancelled repeatedly. Advance/capture
remain unavailable until the worker exits. Replay reads the original evidence
and does not publish again. Storage/artifact faults seal original shared owners;
ordinary pause/source changes remain business refusals.

## Validation

Twenty-three distinct focused tests ultimately passed, no skips:

- Eight migration cases:13.060s; the strengthened old candidate-receipt
  preservation case was then rerun in1.913s. These use real Run creation and
  SQLite constraints with explicitly synthetic downstream model metadata.
- Nine actual failure-service cases: the first positive/replay/suppression/late
  usage case took39.969s; the next seven cases passed in181.680s. They cover
  nullable response, full SQL rollback, source/pause after measurement, capacity
  refusal and measurement drift, damaged receipt/artifact, and cancellation.
- The final new retry-history case plus four architecture cases and the old
  non-useful accepted-summary fallback case passed in a79.728s command that
  also had one unittest loader error from a nonexistent candidate test name.
  No executed case in that command failed.
- The old invalid-candidate fallback case passed in37.370s after correcting
  its class name. The intermediate command used the correct method but the
  wrong class and failed at loading in0.000s, before fixture execution.

The capacity test uses a pure narrowed-policy fixture for the capacity limit;
the actual service test separately changes the meter result and verifies refusal,
zero decision and shared storage fault. It does not manufacture a stored overfull
original context. Actual service fixtures use SQLite, original graph/source
services and offline ChatModels/HTTP. They do not claim a normal CLI/Owner or
installed failure-continuation run.

Commands used `uv run --no-sync python -m unittest -v` with the individual
methods in `tests.runtime.test_compaction_failure_fallback`, the two retained
cases in `tests.runtime.test_compaction_fallback`, all of
`tests.storage.test_failed_compaction_fallback_migration`, and
`tests.integration.test_architecture`. No old full SDK matrix was repeated.

Normal-import, nonincremental strict mypy passed all three changed production
modules. Its first run found two `Any`-to-`Row` return annotations in the new
historical loader; explicit checked casts fixed them. The command was:

```powershell
uv run --no-sync python -m mypy --no-incremental backend/src/devflow/runtime/compaction_failure_fallback.py backend/src/devflow/runtime/compaction_failure_records.py backend/src/devflow/runtime/compaction_fallback_records.py
```

CI's existing runtime/storage discovery covers the new tests. The default strict
module list now includes these failure modules and the A121 inspector. Migration,
historical-loader and test implementation were delegated with separate ownership;
the root reviewed their integration. This is not an independent final review.
All fixture owners and command sessions have ended.

Tests used shared pre-existing concurrent source changes. These SHA256 values
were identical before and after:

- `infrastructure/sqlite/database.py`:
  `4a865abab0b7936ae125718a00b1f1189e5ac3b364f97dedc3c203d22d8bf06c`.
- `runtime/models.py`:
  `9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`.
- `runtime/model_dispatch.py`:
  `289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.

Those hunks are excluded from this commit. No clean-build or installed claim.

## Next Consumer

B170's proposed independent state13 must preserve state12's accepted-only
semantics. The future failure route must load this exact registered decision,
match the original full stopped result and ordinary input, and prove its own
active dispatch. Preparation must recheck current authority/capacity and count
only the ordinary new logical step; send/retry requires its own exact active
proof and the original receipt. This round supplies no state13 compiler/reader,
runtime method implementation or fallback preparation/send permission.

B6, final-failure product routing and installed compaction remain open. The
overall A goal stays active. No schema release, dependency, profile/CLI switch,
real credential, paid request, distribution, new worktree or push. Deleted
Langfuse was not restored or exercised. Concurrent files remain untouched.
