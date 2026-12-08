# A102 - Original Compactor Execution

Status: internal execution and stopped exchange inspection only. Depends on
A101 `8aa8dbc` and B129 `b2f2295`. Full A and B6 remain open.

## Explicit Composition

`CompactionModelDispatch(sources, scheduler=original_scheduler, ...)` reuses the
original artifacts, credentials, Provider, same-object request measurement and
HTTP close ownership. It requires `model-attempt.v1`, `langchain_attempt_v1` and
the original version2 compactor dispatch. The ordinary `GenericModelDispatch`
and `FrozenModelDispatchSpec.require_sendable()` continue to reject version2.
No production profile, owner, CLI or desktop selection is changed.

The original `ModelGateway` receives an optional `compaction_checkpoint_check`
with `(identity, CompactionRequest, PreparedModelStep) -> GraphPosition`. Bind
it to the original coordinator's `verify_compaction_step`. Without it, the
existing compactor refusal still precedes attempt reservation. With it, the
Gateway checks the complete original preparation receipt and original reserved
graph position before reserving and before sending.

`ModelRetryService` separately accepts `compaction_checkpoint_check` with
`(identity, request, step, outcome) -> GraphPosition`. Its composition calls the
same coordinator verifier with `outcome=outcome`. The state9 compiler receives
this original retry service explicitly. It retains the existing backoff,
retirement, source and receipt rules. A retry does not prepare another logical
step. Supersession uses the original ordinary source basis when proving a
positive source/plan/evidence change, while the full summary source check is
still required. The old graph/protocol combinations are unchanged.

`compaction_attempts.require_compaction_preparation` verifies the original
request/context/selection chain, immutable logical receipt, full step request,
strictly decoded basis, expected schema and original measurement. The source
loader additionally checks the real dispatch ContextVar, original namespace,
unique reserved segment, attempt and worker. It repeats these facts after raw
input loading and request measurement, before allocating Provider resources.

The original reservation survives pause. Source loading does not perform a
second new-operation pause admission; the original cancellation/authorization/
source send fence remains in the Gateway. Confirmed source SQL/artifact faults
in compactor construction or send preparation synchronously seal shared health
and propagate. They are not converted into a healthy generic send refusal.
Original close work is still retained, and unresolved attempts/claims remain
unresolved rather than receiving invented retirement evidence.

## Stopped Exchange

The coordinator exposes `inspect_compaction_result(expected)` and
`at_compaction_result(expected, inspect_callback)` over the original stopped
driver and B129 proof. A retained worker keeps the read owner and store proof
until the callback completes, including repeated cancellation. The exact
driver/proof is checked again afterward.

`StoppedCompactionExchange(coordinator, runtime).inspect(expected)` returns
`InspectedCompactionExchange(proof, exchange)`. It requires an accepted original
attempt, original worker/epoch retirement, full original request/result,
registered response/continuation, original prepared step and, when present,
the exact committed retry decision. It reconstructs the original material and
formal-result facts from the same authoritative receipts, verifies input and
output bytes with B's pure parsers, and repeats current facts afterward.

Malformed model summary semantics yield `COMPACTION_RESPONSE_INVALID` without
changing health. Corrupt original input, result envelopes, registrations and
retry receipts, or unavailable source artifacts, are storage failures. Missing
or unverified retirement is refused. Known storage failures seal shared health.
The inspector does not publish ready, replacement,
successor links or adopted memory. Repeated successful inspection performs no
new durable writes. `compaction_ready` remains a graph gate, not business ready.

Compactor responses cannot enter the ordinary role-candidate path. The original
runtime replay query excludes them, so the complete raw summary exchange is
not accidentally inserted into later ordinary role contexts.

## Verification

Commands use `PYTHONPATH=backend/src` and the repository `.venv` interpreter.
The new tests use temporary real SQLite stores, the actual state9 graph and
GraphCoordinator, and explicit offline ChatOpenAI. Run creation is a stated SQL
fixture; this is not production AgentExecutionOwner or installed acceptance.
Only fake fixture credentials and local mock HTTP are used.

- `tests.runtime.test_compaction_dispatch`: three new cases passed in 82.023s.
  The expanded damaged-basis case and two existing dispatch regressions passed
  together in 58.609s. These focused dispatch tests deliberately use a SQL
  attempt fixture and do not claim Gateway retirement. The first 76.944s run
  failed on missing fixture `ModelOutcome.error_code` and an incorrect cleanup
  expectation for an unowned SQL attempt; both were corrected without weakening
  production checks.
- Initial six `tests.runtime.test_compaction_execution` cases passed in groups:
  accepted exchange 49.008s, retry 48.789s, and four source-change/invalid-summary/
  partial/close-cancellation cases 128.410s. The initial 14.924s fixture run
  queried a nonexistent column; the redundant assertion was removed.
- Four added safety cases passed together in 126.739s: pause after reservation,
  real source SQL fault with unknown/claim preservation, no active proof/no send,
  and repeated cancellation of the stopped inspection worker.
- The new ordinary replay/role refusal and damaged result registration case,
  the invalid-summary regression and four architecture checks passed together
  as six tests in 74.076s.
- Two old retry admission/receipt cases and A101's default closed compactor
  Gateway passed together as three tests in 27.922s.
- The final accepted-retry consumer, strengthened to check the committed
  original ready receipt and reject its later corruption, passed in 62.009s.
- Nonincremental strict mypy passed for the eight changed production modules.
  The new helper is included in the repository mypy list. The stopped exchange
  module was checked again after the source-result classification change.

These are grouped targeted results, not a claim that the complete backend or
Provider matrix was rerun. Fourteen distinct new tests are in the two new test
files. No new dependency, migration, public contract, user-data migration,
production profile selection or shared distribution build is included.

Final A static review covered owner/proof retention, source fault classification,
the original pause/send fence, retry receipt binding and exclusion from ordinary
roles/replay. No independent final review or extra Provider matrix is claimed.
Final compile/whitespace checks and the focused strict check after retry receipt
binding passed. Both implementation subagents and all owned test commands ended.
The round commits only 13 explicit A-owned paths; concurrent changes are kept.

## Remaining Work

Business ready, canonical history/replacement bytes, strict replacement
measurement, successor link and adopted memory still require their own original
transactional receipts. B132's new pure candidate rendering can be consumed in
that next round after its stable handoff; it is not an A102 dependency. Old Run
and checkpoint identities must never be silently switched to state9. B6 remains
closed. Startup items A-BUG-012/C-BUG-006 and the existing 20-second gate are
unchanged.
