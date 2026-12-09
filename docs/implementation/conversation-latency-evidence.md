# Original Desktop Request: P0 Evidence

Observed 2026-12-09 13:26-13:31 Asia/Shanghai. Read-only SQLite URI connections
(`mode=ro`) were used for the active business and checkpoint databases. No
request was retried, no provider was contacted, and no database or runtime
source was modified. User message bodies, prompts, credentials and model output
were excluded from this evidence.

## Finding

The original request failed before model preparation completed. It did not spend
its visible wait in a provider call. The checkpoint error at the real compiled
node `require_confirmed_inputs` is:

```text
TypeError("ValidationAgentSources._state() got an unexpected keyword argument 'preparation_check'")
```

This exact compatibility defect has already been fixed in stable commit
`5593688895e8a7f2ee550fb899e6c0bedad92b09`. The installed desktop backend still
has the old specialization signature. Its parent source service passes the
new keyword, including when its value is `None`. This explains the original
failure and the absence of model attempts. It does not explain every second
of preparation preceding that failure.

The independent evidence and existing offline verification are in
[bugfix-validation-preparation.md](bugfix-validation-preparation.md): two
actual SQLite regressions and the unchanged four-request logical Owner
consumer passed. Do not duplicate this repair in another writer's files.

## Original Facts

- Active business database: `%APPDATA%/DevFlow/backend/business.sqlite3`.
- Checkpoint database: `%APPDATA%/DevFlow/backend/checkpoints.sqlite3`.
- The active database contained one Run:
  `run_ba8581bac7414fda9132ee1c96f3053d`.
- Frozen model: `deepseek` / `deepseek-flash`, API profile
  `deepseek.chat-completions.v1`.
- Frozen graph: `devflow-run-graph-loop-only-v1`, state schema 7,
  `controlled_local`, null Run deadline. No fallback/new graph was selected.
- Final status: `cancelled`, validation `not_run`, event sequence 240.
  A formal result message reference exists and workspace claims are empty.
- `model_steps`, `model_attempts`, `model_retirements`, `model_usage_evidence`,
  `agent_loop_states`, `agent_loop_events`, both context-assembly tables and
  agent context snapshots all contain zero rows.

All times below are local Asia/Shanghai on 2026-12-09. Deltas are measured from
durable Run creation, not from an unrecorded renderer click.

| Fact | Local timestamp | Since creation |
| --- | --- | --- |
| Run created, queued; first finalized message event | 12:57:45.113681 | 0.000s |
| queued -> running | 12:57:47.672840 | 2.559s |
| Original start segment reserved | 12:57:59.044217 | 13.931s |
| Start settled at boundary, next `input_sync` | 12:57:59.504825 | 14.391s |
| Original advance segment reserved | 12:57:59.820936 | 14.707s |
| Advance unknown; running -> recovering | 12:58:00.124526 | 15.011s |
| recovering -> cancelling | 12:58:44.331811 | 59.218s |
| Formal terminal message; cancelling -> cancelled | 12:58:44.648320 | 59.535s |

The original advance segment has `GRAPH_OPERATION_UNVERIFIED` and no position
or drain document. Checkpoint writes show `input_sync` dispatching to
`require_confirmed_inputs`, followed by that node's `__error__` write containing
the exact TypeError above. Its segment remains historically unknown even after
the Run's formal cancellation; this investigation did not rewrite or resume it.

The 11.371s from running admission to start-segment reservation is not yet
attributed to a measured subphase. The 44.207s after the failed advance is
durably a recovery interval, not a model-response interval. Cancellation to
terminal publication took 0.317s. There is no evidence for click/configuration
timings, provider first byte, or renderer-visible answer timing.

There are 232 `accounting.updated` events between 12:57:59.036697 and
12:58:44.444511, plus eight lifecycle/message events. These accounting updates
do not mean 232 requests, graph steps, or successful progress. Zero model
requests is corroborated by the attempt/context/checkpoint evidence rather
than inferred from a screenshot counter alone.

## Installed Source Gap

Inspection baseline: main HEAD `36f4aea`, with separately owned dirty repairs.
The desktop uses `desktop/.backend-runtime/application/devflow`, not a live
import of `backend/src/devflow`. Its build manifest has wheel SHA-256
`35ffc7fd3340932863d0ad054411dfd4c263e683eabd3fc1a77f2cff38101540`
and lock SHA-256
`59a6346e752af8e52c49b7fc6939f1669caff154333063f24cea2323712ef973`.
Local source overlays mean the wheel hash alone is not the identity of every
currently installed module.

The following SHA-256 prefixes are sufficient to locate the measured gap;
compare full source hashes when producing the replacement bundle.

| Relative devflow path | Installed SHA-256 prefix | Worktree SHA-256 prefix |
| --- | --- | --- |
| runtime/model_dispatch.py | 4824E66453A25750 | 12D04AA74016F75CA |
| runtime/models.py | 6FE480300C98F2F51 | 26D9CC8247A4CE17 |
| runtime/replay_sources.py | 939C384C389D91B8 | 8C84D4D509A77D71 |
| runtime/sources_v2.py | 0E8DFF748358574C | 72E7FA9825CCD9E67 |
| runtime/agent_sources.py | 987F2E6CB3B72DE4 | 5B31C2C06A4A4D4F |
| infrastructure/sqlite/database.py | E48D477D109EDC1C | C0044839A4745902 |
| agent/graph_adapter.py | E25143DB1ED37D4F | 6791DC782EF5DDE6 |
| agent/run_graph.py | B1849255CBBF8DCE | 4FE021A55AAFE80D |

`runtime/agent_runtime.py`, `runtime/agent_ledger.py`, `bootstrap.py` and
`runtime/telemetry_consumer.py` matched the worktree at inspection. Installed
`SqliteDatabase` also lacks the current `async_transaction` method; this is a
separate bundle compatibility gap, not the exception saved by this request.

The `model_dispatch.py` responsiveness and `models.py` cleanup-ownership
repairs remain dirty and have another owner. Their latest evidence is
[bugfix-a13-dispatch-responsiveness.md](bugfix-a13-dispatch-responsiveness.md)
and [bugfix-model-cleanup-ownership.md](bugfix-model-cleanup-ownership.md).
They must not be described as committed fixes or as this request's proven
cause. Telemetry SDK/worker dirty changes are also separately owned.

## Bounded Next Actions

1. Consume stable `5593688` and its existing tests. Rebuild the desktop's
   private backend from one coherent committed source snapshot and verify
   installed source identity, rather than only rebuilding Electron/renderer
   or overlaying one subclass into an otherwise mixed bundle. Preserve the
   separately owned dirty repairs and do not silently ship them as stable.
2. Verify the fresh packaged preparation path offline with the original
   Gateway/Owner and pinned profile, then restart only after the existing
   desktop/backend owners have closed normally. No silent retry of the
   cancelled original Run and no new paid test is needed for this evidence.
3. Display `recovering` as an interrupted/needs-recovery state, not waiting
   for the model. Keep the cancelled formal result in this conversation
   round. Render accounting events as accounting, not model progress.
4. Add later versioned phase timestamps at the original scheduling/context/
   adapter/result boundaries so the 11.371s unmeasured interval can be
   attributed. Do not infer it from role labels or invent node animations.
5. A controlled direct-answer branch remains a later measured optimization.
   This Run never reached even its first model step and therefore does not
   demonstrate that planner/evaluator round trips caused the visible delay.

Only this evidence document was created by the P0 investigation. No production
files, tests, locks, claims, leases or existing chat ownership were changed.

## Integration Follow-Up

The preceding scope describes the read-only P0 investigation. Subsequent
P0/P1 integration installed the coherent `7923ee2` package, published portable
catalog versions (`bd9a402`) and registered a new configuration version via
the original service. Existing-data startup and normal desktop restart now
report ready/healthy. See `conversation-first-stage.md` for package identity,
offline Owner validation, unchanged historical records and the remaining
unmeasured interval. This does not establish live provider latency or repair
the unrelated dirty model/telemetry changes owned by other writers.
