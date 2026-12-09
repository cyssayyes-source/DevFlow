# A117 - State12 Retained RunDriver

Status: implemented and verified; no production profile selection.

## Scope

This round builds on A115 `4a7597f` and A116 `afa4f9f`. The original
`CompactionRunBoundary` now accepts the explicit state12 fallback graph as well
as state11. At the stopped `compaction_ready` boundary it registers the original
ready candidate and replacement measurement. A useful result registers the
original successor. Only explicit `no_benefit` or `capacity_exceeded` results
enter the original fallback service.

The only handled candidate error is `COMPACTION_CANDIDATE_INVALID` from the
original ready service. State12 then asks `CompactionFallbackService` to prove
that rejection independently, including accepted exchange, current sources,
retirement, original input and capacity, before committing its receipt. No
other exception or missing record grants fallback. State11 retains its
non-useful-result refusal, and nonaccepted `compaction_result` remains refused.

`RunDriver` requires the exact original boundary/runtime/coordinator for
state11/12. It retains the original serial turn, watcher and cleanup tasks. Its
state12 retry polling uses `ModelRetryService.should_advance`; only the actual
graph retry gate can commit a retry decision. Polling does not resend or count
another logical loop.

State12 recognizes `loop_limit_gate`, `compaction_limit`, `successor_limit` and
`fallback_limit`. The compactor limit uses the original compaction reader;
successor/fallback limits use the existing typed loop reader. Failure settlement
still requires the exact original logical receipt, settled segment, checkpoint
and drain evidence before its atomic terminal transaction. State10 has no new
failure or send authority.

## Verification

The actual retained-pump useful-successor consumer passed in 107.550s without
skips: ready pause/continue, original publication worker retained across passive
waiter cancellation, adopted successor send and role registration, then original
Run cancellation with one terminal result and released claim. This uses the
existing state11 consumer against the actual state12 compiler and services.

The four changed production modules passed strict nonincremental mypy. Narrow
independent static review found no definite blocker in the production diff and
did not run tests or claim activation. The final thirteen-case batch completed
in 508.106s: twelve passed, one fixture error, no skips. Passing cases include
candidate-invalid fallback with retained HTTP close/cancellation, fallback and
successor last-slot terminal settlement, source invalidation refusal, original
compactor limit/drain/replay, corrupted limit receipt, state11 non-useful refusal,
state10 authority exclusion and four architecture checks.

The failed retry test had already completed its retry/pause path, then indexed
the versioned fallback checkpoint envelope as a bare DTO (`KeyError: result`).
The fixture now uses `decode_compaction_fallback_document` with its exact expected
type; no production code or gate was changed. The final single-case rerun passed
in 111.657s without skips: original-input fallback, passive polling before due,
same-step retry without recounting, role registration, pause and unique cancel
settlement. Together the focused runs cover fourteen distinct passing tests
(eight new, two compatibility, four architecture). All command sessions and
original fixture resources have ended.

Commands:

```powershell
uv run --no-sync python -m unittest tests.runtime.test_state12_run_driver.State12SuccessorPumpTests.test_useful_publication_retains_worker_then_adopts_sends_and_cancels
uv run --no-sync python -m unittest -v tests.runtime.test_state12_run_driver.State12FallbackPumpTests tests.runtime.test_state12_run_driver.State12CompactorLimitTests tests.runtime.test_state12_run_driver.State12SuccessorPumpTests.test_last_summary_slot_settles_original_successor_limit tests.runtime.test_compaction_run_driver.NoBenefitRunDriverTests tests.runtime.test_compaction_loop_failure.PriorCompactionGateTests tests.integration.test_architecture
uv run --no-sync python -m unittest -v tests.runtime.test_state12_run_driver.State12FallbackPumpTests.test_no_benefit_retry_is_passive_until_due_then_uses_original_input
uv run --no-sync python -m mypy --no-incremental backend/src/devflow/runtime/compaction_driver.py backend/src/devflow/runtime/run_driver.py backend/src/devflow/runtime/failure.py backend/src/devflow/runtime/dispatch.py
```

## Fixture And Remaining Work

`tests.runtime.test_state12_run_driver` uses actual business SQLite, tracked
saver, retained RunDriver, activity watcher, Gateway, offline ChatOpenAI and
original ready/replacement/successor/adoption/fallback services. Run/source
creation, summary selection and response content are explicit fixtures.
`configure_from_run` is replaced only to use those SQL-created original role
settings; no state12 production profile is published. A constant monotonic
clock isolates control semantics, not a claim about real-time accounting.

Production `AgentExecutionOwner`, `FrozenRunProfile`, normal CLI/desktop
selection, automatic compaction selection and final nonretryable failed-summary
classification remain separate work. Owner composition still needs the exact
summary/successor/fallback dispatch and retry verifier instances, the original
boundary and graph services, and explicit versioned profile admission. B6 and
the overall A goal remain open.

No public schema, migration, dependency, graph/checkpoint migration, paid model
request, real credential, distribution, new worktree or push. Langfuse is not
restored or exercised. Concurrent model cleanup, telemetry, desktop and design
work is preserved; verification uses the shared dirty checkout, not an
immutable clean-build acceptance snapshot.

The four production files and concurrent model files retained the same source
SHA256 values throughout the thirteen-case batch. Concurrent commits after
A116 only affected documentation, desktop tests and the B responsiveness probe.
The unchanged dirty model inputs were `models.py`
`9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`
and `model_dispatch.py`
`289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.
They are not part of this round's commit.
