# A116 State12 Adopted Successor Execution

2026-12-09. Continues A115 `4a7597f` in the shared checkout. This round
connects the existing state12 successor path to the original A services.

## Scope

`ActiveCompactionContinuation` remains the sole state12 route selector. Its
registered useful successor now uses `ActiveSuccessorPreparation`, stopped
`CompactionAdoptionService`, `ActiveSuccessorAdoption`, `SuccessorModelDispatch`
and the original Gateway/retry callbacks to `GraphCoordinator`.

Version groups distinguish original successor routing (state10/11),
preparation and stopped links (state10/11/12), and adopted source/send/retry
(state11/12). State12 explicitly refuses the old `at_successor_route` and
`load_compaction_successor` entry points. The new route still requires the
original durable continuation decision. State10 does not gain sending.

The original current-basis lookup now recognizes an adopted state12 successor.
No ordinary context is overwritten, and no duplicate role request or context
assembly is created for the successor. All original source, logical receipt,
adoption, reserved segment and live checkpoint checks remain in place.

## Verification

The initial actual state12 test failed at `prepare_successor_step` with
`COMPACTION_SUCCESSOR_GRAPH_REQUIRED`: 1 test, 56.337s. The registered summary
and successor existed; no successor request was sent. This was the expected
missing integration, not a passing test.

After the version-specific wiring, the positive actual graph/SQLite/offline
ChatOpenAI test passed: 1 test, 106.139s, no skip. It checks the explicit
continuation route, rejects both old route entries during the active operation,
then prepares/adopts/sends/registers/replays the original successor. The root
ordinary request and original context remain fixed, and the logical count is
two (summary plus successor). The additional current-basis check uses the
original registered successor.

Strict nonincremental mypy passed the six changed production modules.
The next eleven-case batch passed in 577.128s without skips: four new state12
retry/source/close/limit cases, three original state10/state11/fallback cases,
and four architecture checks. Together with the positive test, this is twelve
distinct passing tests. Narrow independent static review found no remaining
definite blocker in the six-file production diff. It did not run tests or
claim production activation.

Commands used `uv run --no-sync python -m unittest` with the five methods in
`tests.runtime.test_state12_successor`, the original preparation-unsendable
case in `test_successor_preparation_live`, the original positive case in
`test_successor_execution`, the original positive case in
`test_fallback_execution`, and `tests.integration.test_architecture`.
Type checking used `uv run --no-sync python -m mypy --no-incremental` on
`compaction_versions`, `compaction_successor_authority`,
`compaction_successor_dispatch`, `compaction_execution`, `agent_sources` and
`dispatch` under `backend/src/devflow/runtime`.

The positive test's final current-basis assertion was simplified to read the
immutable successor record directly, avoiding a second full context inspection.
That final single test passed in 130.402s without skips. Production code is
unchanged since the passing batch and type check. All command sessions and
fixture resources have ended.

The new fixture is
`tests.runtime.test_state12_successor.State12SuccessorFixture`, composed from
the stable A109/A115-era source fixtures and the actual state12 compiler.
It uses real business SQLite, tracked saver, artifacts and original services.
Run/source creation and offline response content remain explicit fixtures.
It is not production Owner, retained RunDriver, CLI or installed acceptance.

## Remaining Boundaries

State12 pump/Owner/profile selection, terminal-limit integration, automatic
selection, final nonretryable failed-summary classification and installed
compaction remain separate work. A6/B6 and the overall A goal remain open.
No old graph/checkpoint migration, public schema, dependency, paid request,
real credential or distribution change occurs. User-deleted Langfuse is not
restored or exercised.

Concurrent model cleanup, telemetry, desktop and design edits are preserved.
The tests run in the shared checkout, not a clean-build acceptance snapshot.
B165 `17e825b` covers A115's separate accepted-result/graph-save failure window;
this round does not repeat that consumer.

The next retained-pump increment must explicitly extend
`CompactionRunBoundary`, `RunDriver`, the stopped limit reader composition and
`RunFailureService` for state12. Its stopped publication must select a durable
useful successor or registered fallback; missing evidence or arbitrary errors
must not become fallback. None of these activation gates is relaxed here.
