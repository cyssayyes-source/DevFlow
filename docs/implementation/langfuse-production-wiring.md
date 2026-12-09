# Langfuse production wiring

Owner: A2 telemetry product subtask, 2026-12-08. No schema or public contract change.

## Composition interface in this increment

- `ModelGateway(..., telemetry: TelemetrySink | None = None)` publishes only after original settlement / new usage evidence commits. Exact evidence replay publishes nothing. Default/no-op performs no telemetry SQL.
- `runtime.model_telemetry.publish_model_evidence(database, sink, attempt_id, revision)` reads one exact original retired attempt/evidence projection after the business writer closes. Optional read/projection/sink faults are isolated from business. Missing original segment association remains explicitly absent.
- `integrations.telemetry.worker.TelemetryBinding` carries the exact trusted configuration id/version, endpoint, public key, credential reference, project id and metadata scope. `build_bound_telemetry(binding=None, secret_reader=None)` requires an explicitly supplied full-binding reader returning the original `SecretValue`; disabled selection performs no read/process/network. Failed/revoked/missing secrets return an unavailable no-op and never fall back to files or environment variables.
- Parent owns `execution_owner`, bootstrap, tools, Run/graph/wait finalization and shared dependency/check configuration. This subtask does not edit them.

Exact assembly:

```python
from devflow.integrations.telemetry.worker import TelemetryBinding, build_bound_telemetry
from devflow.runtime.ports.credentials import SecretValue

# The original trusted control plane supplies this binding. None is default off.
telemetry = build_bound_telemetry(binding, secret_reader=resolve_original_telemetry_binding)
# resolve_original_telemetry_binding(binding: TelemetryBinding) -> SecretValue
# AgentExecutionOwner needs an optional telemetry argument forwarded unchanged:
models = ModelGateway(..., telemetry=telemetry)
# After the original owners have actually drained, in bootstrap's owned cleanup:
stats = await asyncio.to_thread(telemetry.close, 2.0)
```

Do not create a sink per Run, close it at Run termination, or scan `APIKEY.txt`/environment in production. Keep `closed=False` as an unresolved optional worker resource and allow a further bounded close; it grants no business claim/lease release. A failed observer cannot affect the original Run result.

`models.py` contains only two import additions, an optional constructor parameter/field, and post-writer calls in `_settle` and `record_usage`. No preparation, source, current-attempt or budget admission hunk changed. No shared config, lock, SQL, contracts, graph or production profile was modified by this subtask.

## Earlier Remote Acceptance Failure

Read-only inspection `.local/langfuse-target/a2-inspect-20261208.json` at 2026-12-08 03:52 UTC confirms target 4.94.0 / DevFlow / healthy, but the original 13-observation trace still returns 14 rows after one absolute usage correction. This is the same duplicate span identity previously recorded by L. The inspection made three reads and zero writes. It is not counted as passing remote usage deduplication, and no client-side filtering is presented as server acceptance.

The existing SDK receipt and paced worker changes belong to L and are preserved. Local production integration and bounded revision deduplication proceed independently of that unresolved remote event-table read/update behavior.

A further single read of the legacy `/api/public/observations` route returned HTTP 404 (`.local/langfuse-target/a2-legacy-inspect.json`); no legacy API fallback or remote write was attempted. The fixed upstream source investigated is `3f5a1bec99be5aadb5b46d95e91bd380faf77052`; its v2 observations builder reads the events table without span-id deduplication. This is supporting diagnosis, not proof of the target's exact deployed commit or a verified server fix. Do not label L3 or remote late-usage replacement complete.

## Verification

- 10 new commit/configuration tests passed in 6.628s, no skip: real original SQLite retirement/evidence, independent writer visibility after commit, stale adoption, absolute correction after owner reconstruction and Run termination, exact replay silence, failed commit/rollback silence, observer read/projection/sink isolation and disabled no-query behavior.
- 32 SDK/worker/configuration tests passed in 19.599s with the installed pinned SDK, no skip: original OTLP payload, bounded process, current revision deduplication, request pacing, ambiguity without retry, hard shutdown and parent sentinel.
- Six focused existing ModelGateway success/late-billing/stale/retry/unknown-retirement/cancellation regressions passed in 7.390s, no skip. No paid model calls or historical SDK matrix rerun.
- Strict mypy passed for `models.py`, `model_telemetry.py` and `worker.py` (three source files, `--follow-imports=silent`). Scoped `git diff --check` passed.
- No stage, commit, push or remote telemetry writes were performed by this subtask.

## Candidate Product Composition

Continued in `C:/Users/24586/.codex/worktrees/a2-product-integration/DevFlow`.
New source files are `runtime/ports/telemetry_product.py`,
`runtime/telemetry_consumer.py`, `integrations/telemetry/settings.py` and
`integrations/telemetry/composition.py`. Root-owned `bootstrap.py`,
`desktop_execution.py`, and `execution_owner.py` were not edited by this subtask.

`TelemetrySettings(binding=None)` is the default disabled configuration.
`TelemetrySettingsFile(explicit_path).snapshot()` reads only the explicitly
selected bounded nonsecret document and rejects substituted/linked files,
unknown fields and duplicate JSON keys. Its `resolve(binding, secret_reader=...)`
revalidates the complete original binding before and after the supplied trusted
`SecretValue` reader. There is no APIKEY/environment discovery or model-provider
binding reuse. A trusted manager supplies the selected settings/reader to
bootstrap; no renderer or Run document may choose that target or secret.

`compose_telemetry(original_database, settings=None, secret_reader=None)` owns
one reader and the existing one exporter process. It returns
`CommittedTelemetryConsumer`, which implements the plain
`RunTelemetryObserver` (`enabled`, `watch_run(run_id)`, `offer(event)`) and the
existing lifecycle. ModelGateway keeps its exact post-commit evidence callback
into `offer`; the observer samples original committed Run, settled/unknown
graph, terminal tool, approval/question wait, pause/continue/cancel metadata.
Root's owner registers each original scheduled Run once. Disabled observers
must be forwarded to ModelGateway as `None`, so no optional model SQL occurs.

The reader is optional lossy observation, not a second business scheduler or a
mandatory outbox. Defaults are 64 watched Runs, 32 recent rows per entity type,
4096 revision digests, and a one-second reader interval. Control bursts beyond
the sample bound are dropped; intermediate Run/wait phases may be missed.
No old history, body/artifact, durable replay cursor or business writer is
added. Exact original model usage revisions remain immediate and absolute.
The bounded revision cache rejects older/equal revisions and conflicting same
revision/time anchors before offer, including failed/ambiguous exports.

Original retired/terminal facts are read with read-only SQLite, zero busy wait,
and a 50ms VM deadline per Run. Rows/cursors close before offers. Original graph
association for models/tools stays absent when not present in the original
metadata; it is never guessed by time. Tool→model parent uses only the original
`role_tool_mappings` binding. Waiting/unknown state never releases claim/lease.

After the actual business drain, `consumer.close(timeout=2.0)` requests one
bounded final sample, joins its original reader, then closes the exporter within
the remaining bound. A still-running original reader yields `closed=False`,
permanently refuses new events, and permits another bounded close. Root's
existing resource stack should retain its cleanup callback on that result;
this optional resource result is not a Run result or execution retirement proof.

The exact root injection patch is
`docs/implementation/langfuse-product-injection.patch`. On the current candidate,
`git apply --recount --unidiff-zero --check` passes. It adds only optional
bootstrap settings/secret-reader parameters, a shared stack cleanup positioned
after original owner drain, an observer forwarding parameter on desktop/owner,
and original scheduled Run registration. Root applies/reviews it as the sole
writer and adds these source files to its owned strict/check lists.

New product validation: 12 real-runtime/settings cases passed in 10.862s with
no skip, including actual original Gateway, approval, question, graph and model
facts; duplicate/revision behavior; committed visibility and rollback; bounded
capacity; actual reader thread, final sample and incomplete close retry;
full-binding settings revalidation and disabled no-read behavior. The first
run had one test-only fixture attribute error (`root` instead of `repo`), fixed
without production semantics change. Four new production files pass strict
mypy. A final two-case disabled/model recheck after exposing `enabled` passed
in 1.329s. No long SDK matrix or remote write was performed in this continuation.
One additional actual thread-start failure test passed in 0.012s; it verifies
the already-created exporter closes and composition returns unavailable
without blocking business startup. The one modified consumer module passed
strict mypy again. Thirteen distinct new product cases are accepted in total.

Remote usage duplication was recorded as A-BUG-014 in the candidate
`docs/implementation/bug-list-a1-a2.md`, retaining the exact old trace and
read-only evidence. L-owned main dirty SDK receipt/pacing hunks were inspected
read-only and preserved. There is no demonstrated safe local SDK fix for the
remote event-table duplication, so this increment does not claim L3 passed.

## Local Startup Configuration

The existing DevFlow Langfuse project is now explicitly provisioned in the
original desktop backend data directory, with its secret held in current-user
Windows Credential Manager. The fixed local settings document contains only
binding metadata and a credential reference. No startup APIKEY scan or network
request is required to resolve that binding. Root's exact normal-startup
injection, safe explicit provisioning callable, 15 local tests and mandatory
L receipt/pacing consumption boundaries are recorded in
`docs/implementation/langfuse-local-provision.md`; the corresponding root-owned
bootstrap change is `docs/implementation/langfuse-local-startup.patch`.
Remote A-BUG-014 is now resolved for the existing target: public API13 identities
/106 tokens, original physical rows preserved. The authorized server profile
change and rollback evidence are in `langfuse-server-dedup.md`. This does not
replace the local SDK receipt/pacing integration requirement above.

## Integrated Production Binding Acceptance (2026-12-09)

Main includes A2 `3534236` through merge `6a59d86`. Existing L-owned SDK receipt
and worker pacing bytes were preserved, without committing those dirty hunks.
After installing the locked telemetry extra, the original provisioned local
settings and Windows Credential Manager binding created the production worker.
The unchanged retained original model correction was offered twice: the worker
exported exactly once, counted one duplicate and closed successfully. The fixed
remote public API returned13 identities /106 tokens with complete original
metadata/parent/time/usage comparison and empty input/output. No new model or
business Run executed. The one update used the same observation identity and
absolute usage; no original remote rows were deleted.

Report: `.local/langfuse-target/a2-production-replay-20261209.json` (one export,
one bounded trace read). Secrets came only from the original credential store;
the report and command contained no key. This accepts the current local working
tree's production binding/exporter and existing server, while preserving the
separate requirement that L publish its remaining SDK/worker source changes.
