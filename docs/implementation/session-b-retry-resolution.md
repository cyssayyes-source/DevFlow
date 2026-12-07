# B79: Explicit Retry Resolution Candidate

This is an internal graph candidate. A has not implemented its transactional
resolver or selected it in a Run profile/RunDriver. Existing Runs continue to
use the original boolean retry gate. No frozen schema or public capability is
changed, and no provider or credential is used by these tests.

## Plain Runtime Boundary

`runtime/ports/model_retry_resolution.py` defines immutable
`ModelRetryResolution(identity, step, original_outcome, disposition, decision_ref)`
and `ModelRetryResolver.resolve_model_retry(identity, step, outcome)`.

The original outcome must be `retry_wait` for the exact prepared step. Every
decision includes its complete original identity, input reference/hash, role,
attempt, retry reference and error, plus a nonempty runtime decision receipt.
The graph requires full value equality with its persisted inputs; a different
epoch, prepared input or retry receipt is rejected before further work.

A owns the decision and receipt. It must check original request/attempt,
retirement, retry facts, source/input state, control, authorization and budget in
its transaction. Only explicit input/source invalidation can yield `superseded`.
Pause, stop, storage faults and uncertain work do not become supersession.
After receipt commit but before checkpoint save, A must return that same
committed decision on reentry. A wait can later have a new ready/superseded
decision receipt; this does not rewrite the previous receipt. Ready does not
replace final Gateway send admission.

## Graph Behavior

The new entry is
`compile_retry_resolution_run_graph(runtime, saver, retry_resolver=..., max_tool_calls=...)`.
It requires graph version `devflow-run-graph-retry-resolution-v1` and state
schema version `4`. The adapter rejects both new compilation with an old
identity and old compilation with the candidate identity before graph I/O.
There is no migration or reinterpretation of existing checkpoints.

The original nested `retry_gate` consumes the result:

- `wait` parks at the same gate without dispatch or sleep.
- `ready` parks at the original `request_once`, retaining the prepared input.
- `superseded` produces a stale outcome with the original attempt ID and returns
  normally through the parent dispatch node to `input_sync`.

The new `model_retry_resolution` channel keeps the full original retry outcome
and decision receipt. The stale outcome remains compatible with its existing
shape and does not acquire a retry reference. The graph does not infer a
decision from error strings or directly jump/update a checkpoint. Each newly
prepared model child clears its resolution channel; historical checkpoint
facts remain available. Parent output carries this channel explicitly.

A's current retained RunDriver still calls the original boolean Gateway gate
and can refuse invalidated retries. A must explicitly select the new graph,
resolve/admit its original gate, and construct the next fresh role request from
confirmed input/source facts before this candidate can close that production
path. B's graph alone does not authorize that operation or finish a Run.

## Verification

The fixture uses the actual tracked SQLite saver, nested RunGraph and a second
SQLite receipt ledger. It is deliberately not A's admission implementation.
Tests cover wait/reopen/ready, supersession/reopen/parent input sync, full binding
counterexamples, resolver failure without fallback, compiler version separation,
and unchanged legacy boolean behavior. A real child process commits a resolution
receipt and is killed before saving its graph result; reopening retains the
exact original position and reuses the receipt without another request.

The first seven-case run passed six cases but the version-separation test called
the thread-unused reader without its required original driver hold. That test
now uses the existing exclusive absence context; its rerun passed in 5.559s.
The earlier run completed in 54.027s. Strict mypy passed all four production
modules with an isolated, nonincremental cache; the first shared-cache invocation
failed inside mypy's dependency fixup before returning code diagnostics.
All 26 existing workflow, stopped-boundary and prepared-step gate regressions
passed together in 92.900s without skips. Scoped whitespace checks passed.

This is a saver/graph protocol test, not production retry authorization,
cross-epoch recovery, model acceptance, public generation or G3 evidence.
