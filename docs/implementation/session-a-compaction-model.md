# A101 - Active Compactor Logical Preparation

Status: implemented and verified in the focused groups below. B6 remains closed.
Dependencies: A100 `b535f6c` and B129 `b2f2295`. The latter is the stable
compaction-request compiler and original checkpoint reader consumed here.

## Scope

`ActiveCompactionPreparation(original_coordinator, original_runtime)` implements
the two plain A100 capabilities for the explicit compaction-request graph/state9:

```python
await active.load_compaction_request(identity, original_role_request)
await active.prepare_compaction_step(identity, original_compaction_request)
```

The first reads an optional original registration. Only a genuinely absent
registration returns None; a malformed or incomplete registered chain fails.
The second returns the original PreparedLogicalModel or ModelLoopLimit through
the existing ModelGateway/LogicalModelSteps transaction. The step, count receipt
and accounting event commit together. The summary step counts once; reentry
does not count again. No ordinary role request or per-Run compactor configuration
is fabricated.

## Ownership And Sources

The original coordinator checks B's actual active route or child preparation
position before and after a retained synchronous worker. The worker and actual
checkpoint reads remain owned through passive and repeated cancellation. A
plain dataclass or stopped proof is not a substitute for the active original
driver, current reserved segment and bound checkpoint store.

The DB-only compaction record reader binds the original request, context,
selection, material, seed and ordinary role records. The summary basis retains
the original plan, evidence, input watermark and epoch, replacing only the
source guard with the exact registered summary input. Source freshness checks
reuse the original ordinary context and selected formal-result sources. They
do not reuse the settled-only selection admission test during an active graph
operation, and do not weaken new-operation admission or physical sending.

The model output schema identity is explicitly the candidate compaction schema
SHA-256, not one of the four ordinary role schemas. Pure immutable step binding
is separated from dispatch permission. Version2 compactor dispatch remains
unsendable; ModelGateway.request_once rejects before any attempt reservation,
credential lookup or HTTP. Existing ordinary dispatch checks remain in place.

## Limits

This round does not select a production profile or expose desktop compaction.
It does not send, validate/adopt a model summary, publish ready, measure a
replacement, link a successor or publish adopted memory. Those stages still
require their original business receipts and graph evidence. State8 and older
Run/checkpoint identities are not migrated or silently switched.

## Verification

All commands used `PYTHONPATH=backend/src` and the repository `.venv` interpreter.
Sixteen distinct new cases passed in separate groups, without skips; this is
not a claim of a single combined final run:

- `tests.runtime.test_compaction_records`: six initial new cases plus two
  selected existing regressions passed as eight tests in116.240s. The added
  new-epoch source case passed separately in15.643s, for seven new cases.
- `tests.runtime.test_compaction_model`: nine real state9/coordinator cases ran
  in188.334s, with eight passing and one test assertion failing. The cancellation
  assertion expected asyncio cancellation, while the actual graph propagates
  LangGraph NodeCancelledError. The corrected single case passed19.854s. The
  existing stopped-compaction fixture regression also passed23.451s.
- Four architecture checks plus existing logical-limit and A100 request
  consumers passed as six tests in35.831s. Existing compactor sending refusal,
  ordinary atomic last-slot and ordinary source-swap cases passed as three
  tests in26.952s.
- Final nonincremental strict mypy passed for all nine production modules:
  compaction_records, compaction_model, compaction_selection, agent_sources,
  dispatch, logical_steps, models, model_dispatch and sources_v2. Compile and
  whitespace checks passed.

Earlier integration setup attempts exposed the not-yet-complete source binding
and a fixture adapter/protocol mismatch. The final fixture selects
langchain_attempt_v1 and ATTEMPT_V1 explicitly. These failed attempts and the
NodeCancelledError assertion correction are not counted as successful runs;
no production guard was relaxed to make the fixture pass.

The source cases exercise canonical/full receipt binding, rehashed Boolean
substitution, malformed dispatch, missing registration, current source change
and changed epoch. The actual graph cases exercise active route and child
proofs, the same count receipt after rebuilding services, the ordinary None
route, N+1 typed limit, foreign request rejection, source invalidation, atomic
receipt/accounting SQL failure and repeated cancellation while the original
worker remains held. All actual model-attempt, HTTP and credential counters
remain zero. The Run creation fixture uses SQL helpers; it is not a production
creation/owner or installed desktop acceptance test.

The final A static review checked original owner/position revalidation, retained
proof/worker lifetime, corruption classification and the still-closed send path.
No concrete remaining blocker was found in that scope. This was not an
independent final review and did not repeat the graph or Provider matrices.
Both implementation subagents and all owned commands have ended.

## Next Boundary

Actual compactor execution requires a separate explicit dispatch/source path:
the original B129 verify_compaction_step proof, attempt and retry binding,
complete accepted-output validation and separation from ordinary role replay.
Version2 dispatch and request_once remain closed in this commit. Business ready,
replacement measurement, successor link and adopted publication follow that
work; none is inferred from the compaction_ready graph node.
