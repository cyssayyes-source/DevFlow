# A65: Original Model Retry Decisions

Status: verified internal A65 delivery; not a desktop preset.

## Scope

The explicit `devflow-run-graph-controlled-v1` / state `5` profile consumes
B89's combined graph. `AgentExecutionOwner` constructs it with the same runtime,
model Gateway, source service, checkpoint store and retained RunDriver. Existing
profiles still use their original compiler. The normal desktop preset remains
the original read-only profile; no persisted profile or checkpoint is rewritten.

`ModelRetryService` implements the plain `ModelRetryResolver` boundary. It
records decisions in the existing business `command_receipts` table. Each key
binds the original full identity, prepared input, retry outcome and the exact
expected position of the currently reserved graph advance. Receipt facts also
bind the original request/result and successful local retirement. A committed
decision is reused at that origin; a later retry checkpoint can make a new
decision without rewriting the old receipt.

The retained driver polls without writing repeated wait receipts. The graph's
original retry node performs the transactional decision. `ready` does not
reserve or send another request: the existing Gateway still performs its full
reservation and physical-send checks. Explicit input/source supersession returns
through the original model child to input synchronization, preserving the old
attempt and fee while requesting a fresh role input only after synchronization.
Pause, stop, revocation, exhausted budget, unknown execution and storage failure
are not source supersession.

## Integration Contract

The explicit selector is the immutable profile's graph/state pair. This round
does not change the registered desktop preset, public profile API, native tool
definitions or existing Run configurations. The new service uses the same
ModelGateway and AgentSourceService as AgentRuntimeService. No additional model
factory, retry loop, credential source or external call is introduced.

The `model_retry:<attempt_id>` receipt scope is internal. A decision reference
identifies the recorded resolution; it is not authority to send, recover an old
owner or replace a model input. The actual graph gate consumes the resolution;
the retained driver uses the service only to determine whether to advance that
original gate. The new suites are discovered by the existing `runtime` and
`integration` CI entries. No migration or dependency change is needed.

| Original boundary | Intended result |
| --- | --- |
| Retired attempt, backoff not due, unchanged input | One `wait` receipt, then read-only polling at the new retry checkpoint |
| Exact same origin after a committed decision | Return the original receipt without redeciding its disposition |
| Backoff due at a later retry checkpoint | A new `ready` receipt; the Gateway still checks the actual next send |
| Original input or positively verified source superseded | Atomically supersede the step and record the decision; return through the model child to input synchronization |
| Paused, stopping, revoked, exhausted, unretired or unverifiable | Refuse without turning the condition into source supersession |
| Failure before the decision transaction commits | Neither its receipt nor the step supersession is committed |

Receipt replay preserves the original decision. It does not bypass control at
the next graph segment, authorize a new model request or clear an unknown graph
operation. Existing coordinator retirement and recovery rules still apply.

## Original Checkpoint Proof

`GraphCoordinator.verify_model_retry` reads through the original active driver.
The adapter requires the exact controlled graph/state, dispatch origin and
`retry_gate` leaf, verifies the full durable prepared step and outcome, and
rechecks owner, pending writes and failures after reading. The decision
transaction compares this position with the original reserved advance. A
stopped or historical reader cannot authorize a decision. The old
`request_once` verifier shares the checkpoint reader and retains its existing
admission contract.

Receipt replay validates strict types and all original request, result and
retirement facts, including earlier decisions at other retry checkpoints.
Plan/evidence supersession requires registered original lineage and positive
current facts. Missing or corrupt records are not evidence of supersession.

## Verification

The repair writer released the completed changes and all commands on
2026-12-07. A1 checked all nine recorded file hashes against the final tree.
Exact commands, hashes and retained failures are in
[bugfix-a1-a2-results.md](bugfix-a1-a2-results.md).

| Verification | Result |
| --- | --- |
| `tests.runtime.test_model_retry` | 9 passed, 17.014s: strict original facts, replay, rollback, retirement, control and final-send checks |
| `tests.integration.test_model_retry_resolution` | 2 passed, 125.986s: actual original owner, bounded wait, exact due retry and guidance before due |
| `tests.runtime.test_model_retry_sources` | Both cases passed in targeted reruns: registered plan/replan and evidence lineage, including corruption refusal |
| `tests.agent.test_model_retry_gate` | 3 real saver cases passed: exact active leaf, pending write and stop-during-read refusal |
| `tests.agent.test_prepared_model_gate` | All 8 existing request-once cases passed in the combined graph invocation |
| Final source-plan plus due-owner case | 2 passed, 96.092s; includes rejection of an owner changed after the original saver read |
| Strict normal-import, nonincremental mypy | All 5 final repair modules passed; initial five A65 modules also passed before repair |
| Existing owner, architecture and Gateway checks | 2 in 16.591s, 4 in 1.230s and 4 in 7.628s respectively |

The repair evidence covers 24 distinct passing cases, with no skips, verified
across targeted invocations. It is not a claim that the initial combined run
passed. The receipt suite uses real SQLite/Gateway facts with a fixture proof;
the adapter and integration suites separately exercise the actual saver and
original coordinator. Integration uses the registered Windows BackendOwner,
AgentExecutionOwner and offline HTTP. Semantic clocks isolate backoff/control;
these tests do not replace active-time accounting evidence.

B's narrow static review found no definite remaining blocker in the active
proof. A1 reviewed the final integration diff and verified unchanged file
identities; no additional independent full review is claimed.

## Retained Failures And Limits

Initial integration setup reused an occupied Session and failed before HTTP in
8.572s. Initial receipt tests used dataclass tuples instead of the graph codec
and failed in 6.684s. Both fixture errors were corrected. Later owner tests
failed in 193.664s because the fixture competed with the retained driver's
stopped-boundary reader; it now observes the driver's own completed read. The
90-second waits were not increased. Source corruption fixtures initially hit
immutable SQL triggers or plan-generation constraints; only rollback-scoped
test injection changed. One source setup timed out under the combined run;
serial targeted reruns passed with the original SDK timeout. Full failure
history remains in the linked repair record.

No public operation, native grant, tool catalog, migration, dependency, real
credential or paid request is added. Old executed-owner recovery and G3 remain
outside this delivery. B88 observation/pause was fixed separately by A2 in
`34fce81`; it is not counted as A65 coverage. Selecting the controlled graph for
normal desktop profiles remains a separate explicit publication step.
