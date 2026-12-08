# A107 Successor Preparation

Status: verified original state10 preparation, based on A106 `efd1319` and
B137 `6f9a085`. The isolated `codex/a107-successor-preparation` checkout uses
equivalent B137 cherry-pick `20176ef`. Stable B136 supplies the plain port and
codec. This round publishes preparation/count and typed limit only; adoption
and successor sending are separate work.

## Candidate Boundary

`ActiveSuccessorPreparation(original_coordinator, runtime)` implements the
two plain runtime methods: `load_compaction_successor(identity, request)` and
`prepare_successor_step(identity, successor)`. Both use the original retained
coordinator reader and synchronous worker. Before and after the worker, the
coordinator rechecks the same owner and exact GraphPosition. The worker's
storage-fault handling does not depend on a passive caller remaining alive.

Loading refuses absent registration. Existing registration is reconstructed
from its original SQL records and receipts, then A106 verifies the original
bytes and exchange. Preparation checks the complete successor and retains the
original reserved segment ID and position. In the final transaction it repeats
those facts, current sources/control, original dispatch, measurement and full
model-step request.

There is still one ModelGateway step insertion and counting transaction.
The explicit successor branch shares its original logical receipt lookup,
limit, INSERT, accounting and commit path. It creates no synthetic ordinary
role request or generic-context row. The source check for preparation uses the
verified pending representation while retaining the normal identity, Provider,
tool, claim, input-watermark and activity checks. Ordinary entry points keep
rejecting pending successors.

`_attempt_limits` checks for successor registration before either preparation
lookup or existing-attempt handling, including request_once's default call.
It returns `COMPACTION_SUCCESSOR_NOT_ADOPTED`. No adoption table, send/retry
capability, public API, CLI/profile selection, migration or dependency changes
are included. State9 remains supported; exact state10 is added only at the
explicit compactor/successor boundaries.

## Verification So Far

Eight changed production modules passed strict nonincremental mypy. Seventeen
compatibility checks passed in 155.155s, without skips: eleven original logical
preparation cases, one actual state9 compactor retry case, the original pending
successor reconstruction case and four architecture checks. Tests ran from
this isolated checkout using the main virtual environment and local imports.
The standalone actual state9 pending/old-graph refusal test passed in 51.219s,
without skips. It checks both new runtime methods, a deliberately constructed
non-live preparation value and the generic Gateway entry. Original SQL rows,
checkpoints, artifacts and the single prior summary request remain unchanged;
shared health stays healthy.

An independent narrow static review found no definite blocker in the candidate
transaction, pending-send gate or retained-reader structure. It did not run
tests or claim actual state10 ownership/rollback/limit integration. One duplicate
read-only check in the same transaction was removed; the initial full check
and post-insertion check remain.

Commands use `PYTHONPATH=backend/src` and the repository virtual environment:

```text
python -m mypy --strict --no-incremental backend/src/devflow/runtime/compaction_successor_steps.py backend/src/devflow/runtime/compaction_versions.py backend/src/devflow/runtime/compaction_attempts.py backend/src/devflow/runtime/dispatch.py backend/src/devflow/runtime/logical_steps.py backend/src/devflow/runtime/model_retry.py backend/src/devflow/runtime/models.py backend/src/devflow/runtime/sources_v2.py
python -m unittest tests.runtime.test_successor_preparation -v
```

The combined compatibility command loaded `tests.runtime.test_logical_preparation`,
`CompactionExecutionTests.test_original_retry_wait_ready_reuses_preparation_and_sends_only_when_due`,
`SuccessorContextTests.test_final_slot_reconstruction_is_read_only_and_remains_unsendable`
and `tests.integration.test_architecture` into one unittest suite.

## Remaining Work

Conditional adoption of the actual saved link and dedicated adopted sending,
retry and role-result verification remain separate work. B138's adopted graph
uses independent state11; state10 and existing checkpoints remain unsendable.
No successor execution, production Owner/profile/desktop or complete B6 claim
is made. The actual consumer below uses the existing SQL Run fixture, original
services and one offline accepted summary request, not production Run creation.

Keep A2's telemetry settlement/late-usage hunks and the separate preparation
repair's `preparation_check` hunks when integrating models.py. Main's other
graph, storage, desktop and telemetry changes remain with their writers.
No A2 catalog version or assembly file is occupied by this round.

## Actual State10 Consumer

`tests/runtime/test_successor_preparation_live.py` uses stable B137's exact
`compile_compaction_successor_run_graph` signature.
It reuses the actual original summary/ready/replacement/successor fixture and
the original GraphCoordinator, saver and ModelGateway. Five cases target one
count plus same-active receipt reuse, original saved link and pending-send
refusal; final summary slot returning a typed successor limit; actual SQL
rollback after receipt insertion; source invalidation before final count; and
two cancelled passive callers while the original preparation worker is held.

The original preparation/saved-link case passed in 96.265s without skips. It
proves ordinal2/max2, exact original preparation position and complete link,
same-active rebuilt-service replay with zero writes, preservation of the root
ordinary request, no fabricated role/context row, and pending-send refusal.
The next four-case run took 208.751s: limit, real SQL rollback and source-change
cases passed; the cancellation test incorrectly cancelled the actual advance
owner and then tried to reenter it. Its expected passive-wait behavior was not
the operation it invoked. The production busy gate correctly refused reentry.

The corrected cancellation case holds the original advance task, cancels two
shielded passive waiters, checks capture/ingress and concurrent-advance refusal,
and only releases the worker afterward. The original task saves one exact link
and one count; the case passed in 55.803s without skips. No production change
was needed for that test correction. All five distinct state10 cases now pass.

Main prerequisite `2c20c76` publishes the unchanged shared historical receipt
validator; its newer three tests are retained. Migration45 is separately stable
at `499b554`; it does not enable adoption. Normalized source/test Git blobs are
checked against the isolated candidate. `models.py` is staged from the exact
verified candidate while its working file retains the independent preparation
repair and A2 telemetry hunks; those hunks are not part of this commit.
Final strict nonincremental mypy also passes all eight changed production
modules on the merged main working files. Staged whitespace checks pass.
