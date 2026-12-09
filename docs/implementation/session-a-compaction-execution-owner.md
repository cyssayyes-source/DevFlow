# A118 - Profiled Automatic Compaction Owner

Status: implemented and verified through the original execution owner. Normal
CLI and desktop profile selection remain unchanged. Builds on A117 `ecd808c`.

## Frozen Profile And Composition

`FrozenRunProfile.create(..., loop_policy=None,
compaction_policy=CompactionPolicy(...))` explicitly selects profile version3,
`devflow-run-graph-compaction-fallback-v1`/state12 and
`langchain_attempt_v1`. Existing v1/v2 profile bytes and graph choices remain
separate. The new profile still consumes `logical-run.v1`; its Run configuration
uses the existing schema version2 and nullable budget/deadline projections.

`CompactionPolicy` freezes `formal-history-auto.v1`, `trigger_percent` (default80)
and `retain_recent_groups` (default4). The profile also fixes the compactor
instruction version/hash. Historical instruction fingerprints remain readable;
new execution requires the original profile's instructions to match the current
implementation. No old profile or checkpoint is rewritten.

The original `AgentExecutionOwner` constructs the state12 compiler, automatic
boundary, original ready/replacement/successor/adoption/fallback services, and
the exact active preparation/send/retry readers. Its role-preparation reader is
bound to the original adapter and saver. `CompactionModelRouter` chooses ordinary,
summary, successor or fallback dispatch from durable original step/request facts,
rejects conflicting classifications and retains the same artifact, credential,
HTTP and cleanup owners. Exceptions never select another dispatch mode.

At the original stopped `compaction_route`, `AutomaticCompactionPreparation`
builds or reuses the ordinary context without counting a model step. It selects
only contiguous selected optional formal-result units, retaining recent eligible
groups and at most128 units/512KiB of complete originals. The trigger uses
measured input against the effective input budget after output and margin.
Existing selections are reused. Only independently verified
`COMPACTION_SAME_SOURCES_SUPPRESSED` prevents another summary; missing evidence,
source/storage errors and control refusals do not become fallback.

## Verification

Thirty-two distinct tests passed in focused runs without skips:9 new profile,
11 existing profile,3 automatic-selection,4 architecture,3 actual new Owner and
2 existing Owner cases. Strict nonincremental mypy passed all9 owned production
modules. The final profile/policy rerun also passed after adding the compactor
instruction fingerprint. Narrow independent static review covered original
reader binding, durable dispatch routing and ownership. The final additive
instruction-fingerprint diff also received an independent static review with no
definite finding; that review did not rerun tests.

The ordinary state12 Owner case passed in62.839s. The useful-summary/successor
and invalid-summary/original-input-fallback cases passed together in258.677s.
They use actual Windows BackendOwner, business SQLite, tracked saver,
`create_profiled`, AgentExecutionOwner, retained RunDriver and offline ChatOpenAI.
Each proves two logical steps/two attempts/40tokens, unique terminal settlement,
zero remaining reservations, released claim, original transport close and
receipt replay. Historical failed/cancelled formal results are explicitly seeded
fixture rows; active Run creation and all selection/execution services are real.
The fixture's1% trigger and zero recent retention shorten the deterministic test
and are not new product defaults. There are no real secrets or network calls.

The three Owner cases preceded the final additive `compaction_instruction`
profile field. Final actual profile creation/historical-fingerprint tests and
strict checks cover that addition; this is not a claim that the long cases ran
again against an immutable final snapshot. The old Owner compatibility cases
and corrected byte-preservation case passed together in66.002s.

Initial failures and corrections:

- The first19-case profile batch passed18; actual v3 creation exposed the old
  state7-only `runs.py` admission. Exact state12 pairing was added.
- The next profile/Owner batch passed8 profile cases, then refused the Owner
  with `AGENT_LOOP_MODE_MISMATCH` (14.568s). The ledger's explicit logical
  configuration gate now includes state12.
- The next Owner run refused with `GRAPH_ROLE_PREPARATION_READER_REQUIRED`
  (14.632s). The original reader factory was bound, then the case passed.
- Selection/architecture7 cases passed in4.078s.
- Final profile/legacy-profile20-case batch passed19 in67.657s. Its byte fixture
  removed only the policy field when constructing expected v2 bytes; it now
  also removes the new instruction field. That case passed in the final batch.

Commands (from repository root):

```powershell
uv run --no-sync python -m unittest -v tests.runtime.test_run_profiles_compaction tests.runtime.test_run_profiles
uv run --no-sync python -m unittest -v tests.runtime.test_compaction_automatic tests.integration.test_architecture
uv run --no-sync python -m unittest -v tests.integration.test_compaction_execution_owner.CompactionExecutionOwnerTests
uv run --no-sync python -m unittest -v tests.integration.test_compaction_execution_owner.AutomaticCompactionOwnerTests
uv run --no-sync python -m unittest -v tests.runtime.test_run_profiles_compaction.CompactionProfileTests.test_explicit_v3_keeps_complete_profile_and_old_v2_bytes tests.integration.test_logical_execution_owner.LogicalExecutionOwnerTests.test_created_run_uses_original_profile_and_reaches_limit_with_two_actual_requests tests.integration.test_execution_owner.ExecutionOwnerTests.test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts
uv run --no-sync python -m mypy --no-incremental backend/src/devflow/runtime/run_profiles.py backend/src/devflow/runtime/compaction_policy.py backend/src/devflow/runtime/compaction_automatic.py backend/src/devflow/runtime/compaction_owner.py backend/src/devflow/runtime/compaction_driver.py backend/src/devflow/runtime/execution_owner.py backend/src/devflow/runtime/agent_runtime.py backend/src/devflow/runtime/agent_ledger.py backend/src/devflow/runtime/runs.py
```

## Ownership And Remaining Work

This round owns9 production paths listed in the mypy command,3 new test modules
and this evidence/progress entry. Concurrent changes remain outside its commit.
Shared model cleanup bytes stayed fixed during validation:

- `models.py`: `9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`.
- `model_dispatch.py`: `289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.

This is shared-checkout evidence, not clean-build acceptance. All command
sessions and fixture resources ended. No migration, public schema, dependency,
distribution, paid request, new worktree or push; user-deleted Langfuse was not
restored or exercised.

Desktop preset/registry/API and normal CLI still require an explicit versioned
publication before choosing profile3/state12. Automatic selection currently
requires an ordinary context that can already be built and registered. Summary
context-capacity failure and final nonretryable/nonaccepted summary outcomes
remain refusal paths. Installed desktop compaction, full B6 activation and the
overall A responsibilities remain incomplete.
