# B121 Original Preparation Responsiveness Diagnosis

Status: B-BUG-004 remains open. B157 independently consumed the committed
preparation/replay repairs; the two original preparation notifications now run
before return. Broader late-history and public-control acceptance remains open.
The original B121 diagnosis and failed/slow observations below are preserved.

## Original Execution And Measurement

`tests/agent/prepare_responsiveness_probe.py` is an opt-in diagnostic, outside
normal test discovery. It composes the existing real logical Run factory,
registered Windows BackendOwner, both SQLite stores and AgentExecutionOwner on
immutable `ccf3c8a`. Its original planner completes one offline ChatOpenAI
response. The next actual actor request waits in the fixture transport and is
cancelled through the original cancellation service. No response/source/step
ledger is fabricated and no legacy loop method, production clock, capacity,
per-call timeout or validation function is substituted.

The probe wraps only the async preparation entry and delegates to its original
implementation. A separate Timer thread posts one callback to the original loop
after about 10 ms. Delay is measured from the actual thread posting timestamp,
not the Timer's intended firing time. Wall time and loop-thread CPU time stop
when original preparation returns, before diagnostic join/profile serialization.
The callback must be handled and the original posting thread joined. This is a
ready-notification latency observation, not a public HTTP/control latency test.

Optional cProfile covers only that original preparation call. Its overhead is
reported separately. With the present synchronous entry, these statistics
describe that thread's preparation path; if the original method later yields,
other work on the same thread may be included and attribution must be revisited.
Cold package imports are performed before the test and are not these timings.

## Observed Evidence

All runs used the same locked packages: LangGraph 1.2.25, SQLite saver 3.1.3,
jsonschema 4.26.0, langchain-openai 1.8.7 and langchain-deepseek 1.2.1. No network
endpoint, credential file or paid model was used. Each run has two physical
fixture requests, one planner response, two original HTTP closes and two retired
attempts. The actor is never accepted. Original cleanup produces exactly one
cancelled/not_run event/result and releases the workspace claim.

| Run | Preparation | Wall seconds | Loop-thread CPU seconds | Posted callback delay seconds |
| --- | --- | ---: | ---: | ---: |
| Initial, no profiler | planner | 1.887 | 1.547 | 1.857 |
| Initial, no profiler | actor | 5.966 | 5.328 | 5.943 |
| cProfile | planner | 3.850 | 3.344 | 3.894 |
| cProfile | actor | 15.298 | 13.391 | 15.264 |
| Final, no profiler | planner | 1.884 | 1.656 | 1.879 |
| Final, no profiler | actor | 5.801 | 4.953 | 5.771 |

All six callbacks run after the original preparation returns. Final cancellation
requested after actor preparation completes in 2.008 seconds; this does not
measure cancellation during synchronous preparation. Initial and final tests
passed in 58.712 and 60.973 seconds, respectively. The profiled run passed in
72.708 seconds. Each is one case, without skips. No timing threshold is used
to classify these functional/cleanup checks as performance acceptance.

The actor profile contains the following original calls. Cumulative times
overlap through callers and callees and must not be added together.

| Function | Primitive / total calls | Cumulative seconds |
| --- | ---: | ---: |
| AgentRuntimeService._build | 1 / 1 | 11.209 |
| contracts.validation.validate | 1395 / 1395 | 9.224 |
| ReplaySourceService._stored | 117 / 324 | 7.168 |
| ReplaySourceService._load_stored | 117 / 189 | 7.165 |
| ReplaySourceService._binding | 32 / 32 | 4.997 |
| AgentSourceService._lineage | 31 / 31 | 4.011 |
| contracts.validation._check_json | 3277 / 302403 | 3.550 |
| ReplaySourceService.material | 2 / 2 | 3.432 |
| SqliteDatabase._connect | 77 / 77 | 0.853 |
| ArtifactStore.read_internal | 10 / 10 | 0.282 |

The original planner is the only accepted prior model step in this case. Its
replay/source path is repeatedly reconstructed and validated. Contract traversal
and replay checks are substantial CPU consumers; this is not solely a stalled
network or a slow model response. Registry and schema-validator objects already
use LRU caches, so repeatedly loading all schema files is not the diagnosis.
This two-step observation does not establish exponential growth or explain all
of B119's 92-93 second late-history spans under a different host load.

## Retention And Review Corrections

Independent static review of the first probe found two local P2 issues. It read
HEAD/probe bytes only after execution, and cancellation could abandon its Timer
join/callback wait. The final probe snapshots HEAD, tracked backend/contracts/
tests diff digest and probe bytes before/after execution, records both snapshots,
and refuses a passing report if they differ. This does not detect a transient
source change that is reverted between snapshots; use an isolated checkout.

The notification cleanup now retains/shields one original join task through
repeated cancellation. A preparation exception remains the original exception
after successful notification cleanup. Two actual-thread tests passed in 0.224
seconds, without skips, covering repeated cancellation and original failure
retention. Final unprofiled execution then passed on unchanged clean tracked
sources. The profiled measurement body is unchanged; the earlier profile is
retained with its original script hash. No post-repair independent review or
production strict-type run is claimed; repairs were locally inspected.

## Reproduction And Local Artifacts

Run only in an isolated checkout with the repository's locked environment. Each
output directory must be new. From the checkout root:

```powershell
$env:PYTHONPATH = 'backend/src'
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m tests.agent.prepare_responsiveness_probe --output D:/Desktop/python_learn/DevFlow/.local/b121-new-baseline
& 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe' -m tests.agent.prepare_responsiveness_probe --profile --output D:/Desktop/python_learn/DevFlow/.local/b121-new-profile
```

Actual checkout: `C:/Users/24586/.codex/worktrees/b121-prepare-profile/DevFlow`.
Local reports/profile binaries are outside the commit; they contain timings,
function paths/counts and package versions, not model messages or credentials.

| Local artifact under .local/ | SHA256 |
| --- | --- |
| b121-prepare-unprofiled/report.json | 20da866893ab3684efa60fa698acb46af08b5f4b4581fc323badba668d07c783 |
| b121-prepare-profiled/report.json | 5014ced39a02967ac8b39b2e47be49a7d278a252c1b09de8acba6ea30a466308 |
| b121-prepare-profiled/0-planner.prof | 965bbbeb46e3a563930c48d4a48a0b2cd4490e77db535e8716101b3f37edf525 |
| b121-prepare-profiled/1-actor.prof | 051b779008f26be6fd80d8240eb36bcfb78cabcdd06373100bca3af26f0cbd16 |
| b121-prepare-final/report.json | f901962f8fb550965bce77820a7ae12ee9769f70cad469d59e67a52db29178e0 |

Initial probe SHA256: `89d262430a6723b39ea2a65d9c0412d8d6ad56667ea7cf509f40d9e5697d83ad`.
Final shared/isolated probe SHA256: `bbeada6819bb636232059e6ec3c7e6440cd54d1d4653aa7b97cee7147b3d0dfe`.

## Remaining Repair Boundary

Any optimization must retain source/epoch/config/hash/lineage validation at each
authorization and publication boundary. The observations justify investigating
reuse of immutable decoding within a bounded original transaction/operation,
not a global freshness cache or removing independent transaction rechecks.
Off-loop execution also needs explicit retained worker ownership, thread-local
transactions, lifecycle admission, cancellation/fault propagation and shutdown
join. Blindly wrapping preparation in to_thread is not an accepted fix.

The repair still needs before/after ready-notification and actual control
latency, later-history scaling, source-revocation/corruption counterexamples and
original cleanup/usage/claim checks. B-BUG-004 stays on the shared intake with no
repair writer assigned. No bugfix chat was messaged. A's current process Owner
work, B6 activation, live calibration and G3 remain separate.

## B151 Combined-Tool Success Observation

The isolated fbc064f baseline with tests.models.test_deepseek_combined_success
completed its first actual Owner/Windows read-patch-process/five-request
DeepSeek consumer in676.966s,1 passed/no skips. Model HTTP was offline; the
original graph, source checks, journals and finalizer were unmodified. The
1800s test observation bound matches the existing logical success consumer;
no production timeout or model capacity changed.

Asyncio reported synchronous work including setup25.391s, logical-model
preparation43.969s/73.578s, evaluator acceptance47.406s, reporter selection
30.578s, completion transition64.938s and final lifecycle40.219s/39.844s.
This is additional later-history evidence, not a fresh profiler or a measured
notification-latency test. Host contention is not isolated by these numbers.
Semantic success,100tokens, exact three-tool replay and original cleanup all
passed, but B-BUG-004 remains open. No optimization or source-freshness cache
was introduced, and no bugfix chat was contacted.

## B152 Desktop Parser Observation

The normal desktop HTTP/profile/Owner parser success consumer passed1/594.707s
on isolated5c87c15 with offline LangChain HTTP. Final-run synchronous warnings
included reporter preparation72.203s, Gateway22.031s, reporter validation41.000s,
completion transition50.593s and final lifecycle29.719s/25.860s. Initial runs
also observed reporter preparation105.968s; their consumer assertion failures
and full timings are preserved in session-b-parser-desktop.md.

Actual Tree-sitter, exact full-result continuation, formal success and original
safe shutdown/lease release passed. These are observed durations, not isolated
host benchmarks or measured user-control latency. The test warning threshold10s
only reduces debug output. No runtime limits changed; B-BUG-004 remains open.

## B157 Committed Preparation Repair Consumption

On immutable36f4aea (including b158353,34017c3 and5593688), reused the existing
b155-fallback-approvals checkout on codex/b157-repair-consumers. No directory,
production source, probe, dependency or timeout was changed. The original B121
unprofiled probe passed1/29.285s/no skips. Its before/after snapshots both bind
36f4aea9b83a183bd60570b7949c67f5705a8bc9 and an empty tracked source diff.
The raw probe SHA256 is352bf82ed0df8a48d8e0c80c81d5d99609bebc8bd827c578e7e8602803b39db2,
matching the repair's same-baseline probe. Installed package versions remain
LangGraph1.2.25, saver3.1.3, jsonschema4.26.0, OpenAI integration1.8.7 and
DeepSeek integration1.2.1. No paid request or credential file access occurred.

| Role | Preparation Wall Seconds | Loop-Thread CPU Seconds | Posted Notification Delay Seconds | Callback Before Return |
| --- | ---: | ---: | ---: | --- |
| planner | 1.338219 | 0.359375 | 0.010070 | true |
| actor | 3.378213 | 0.625000 | 0.002637 | true |

The loop-thread CPU counter now excludes the owned preparation worker and may
include other loop work during the await. It is not total preparation CPU or a
before/after speedup measurement. No profiler was run, no latency threshold was
introduced, and different host loads/baselines prevent a controlled performance
comparison with B121. The material behavioral change is that both ready callbacks
run before preparation returns rather than after the whole synchronous call.

Original cleanup assertions still pass: two physical offline HTTP requests, one
planner response, actor cancellation, two original closes, retired attempts,
cancelled/not_run, one finished event and released workspace claim. Cancellation
after preparation took1.843238s; this is not cancellation during preparation or
public HTTP control latency. The producer's retained-worker/control regressions
remain documented in bugfix-preparation-responsiveness.md.

Raw report: `.local/b157-preparation-recheck/report.json`, SHA256
09772394f26fcd2ae1443db6328db6b048b8c83c6bef520b7f3bb95ece8aa155.
It contains timings/identities/package versions, not credentials or model text.

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys; sys.path[:0]=["backend/src","."]; from tests.agent.prepare_responsiveness_probe import main; raise SystemExit(main())' --output D:/Desktop/python_learn/DevFlow/.local/b157-preparation-recheck
```

B-BUG-004 stays open for later-history/other synchronous nodes and full actual
control-latency/installed acceptance. This round accepts the narrow preparation
repair without extrapolating to all graph work. No A dirty dispatch/telemetry
changes were included and no other chat was messaged.

## B167: Full Four-Role Notification Measurement

Added opt-in tests.agent.role_responsiveness_probe. It delegates to the existing
DeepSeekLogicalOwnerSuccessTests consumer without reducing its assertions:
original logical Owner/RunDriver, four offline streaming ChatDeepSeek responses,
actual source/role/ledger services, two SQLite stores and formal finalization.
No tools, public HTTP controls or installed UI are involved in this probe.

Ten runtime methods are wrapped solely for measurement. The unchanged B121
notification mechanism posts from a real timer thread after10ms, records when
the original loop handles it, retains/joins that thread and callback, and then
returns the original method result. It does not move business work to another
thread or alter production clocks, timeout, schema or admission. Samples record
wall time, loop-thread CPU, notification delay and whether delivery happened
before the original method returned. This mechanism adds small per-call overhead
and is not a complete loop-lag distribution or public control-latency benchmark.

```powershell
.venv/Scripts/python.exe -m tests.agent.role_responsiveness_probe --output .local/b167-role-responsiveness
```

First run: one actual consumer passed233.500s/no skips; no cProfile enabled.
All32 samples completed. Four original responses/80 measured tokens, four
retired attempts, four original HTTP closes, one succeeded/not_run formal
result, no remaining workspace claim and original terminal release assertions
passed. Functional success does not imply acceptable responsiveness.

| Runtime Method | Calls | Maximum Posted-Notification Delay (s) | Delivered Before Method Return |
| --- | ---: | ---: | ---: |
| prepare_logical_model_step | 4 | 0.040408 | 4 |
| load_role_decision | 8 | 9.456195 | 0 |
| current_decision_basis | 8 | 1.035386 | 0 |
| plan_snapshot | 5 | 3.396517 | 0 |
| load_plan_proposal | 1 | 0.449880 | 0 |
| accept_plan | 1 | 0.512230 | 0 |
| acceptance_evidence | 1 | 3.089185 | 0 |
| accept_step | 1 | 4.385184 | 0 |
| completion_ready | 2 | 3.147659 | 0 |
| stage_completion | 1 | 5.781585 | 0 |

First role-result loads after planner/actor/evaluator/reporter responses delayed
notification1.262157/2.581476/9.456195/8.742759s respectively. The evaluator load
used8.4375s loop-thread CPU over9.467831s wall; final stage_completion used5.65625s
CPU over5.792744s wall. The repaired preparation calls yielded in all four roles,
even when reporter preparation took31.570001s wall. These distinguish responsive
owned preparation from the remaining synchronous role/acceptance/completion work;
they do not isolate its internal algorithmic hotspots or prove host-independent
timings.

Static source agrees with the measured boundary. AgentRuntimeService's
load_role_decision awaits RoleCandidateService.load_role_decision, which performs
prepare/register and its transactions synchronously without an await. The facade
then synchronously registers the decision in AgentLedger. AgentLedger's
completion_ready and stage_completion likewise run original _basis/_complete/
_decision checks and transactions synchronously inside async methods. A repair
must retain original lifecycle admission, owned worker/drain, thread-local UoW,
current-source checks and post-commit replay; blindly wrapping graph nodes or
individual SQL calls in to_thread is not sufficient.

B-BUG-004 remains open and now has exact later-role notification evidence. Per
the user's complex-defect workflow, this was appended to bug-list-b-c.md without
editing A's runtime or directly messaging the bugfix chat. The next repair can
target the measured entry points instead of rerunning only preparation. No new
worktree, dependency install, paid request or performance threshold.

The run used shared main455699f with other chats' dirty source intact. Before/
after source snapshots match, including tracked diff SHA-256
ee7cc927da712757f2b3cd3c35feab51f3ccd106f54813fbfbf741764590b146.
Relevant source hashes collected during and after the run also match:

- agent_runtime.py: `c05e7caff6d50f3a4fafa2d9b16c120d834944b970f219696cec9914cb19cd4b`.
- agent_ledger.py: `5b4bd773639b9732f0e5e0c23f4447e8cad01f69b290a4902e383505ca30fc6a`.
- agent_sources.py: `ec4ff8585d385844e35587ae2911b4f52d2477fa73283f06a311b2fb79ef49e0`.
- role_candidates.py: `f3e178dd9c867d91dd0a9435a31d892c01447d7743930ea2a5cf86c89266e0eb`.

Raw report: `.local/b167-role-responsiveness/report.json`, SHA-256
`866848a387428327c711677f91e9dc414d7501ce4dc90c27aebba5f910362dc8`.
New runner: `bbb8dd4c0bd1fbc39b5fd239f566b1d4d998c0c837a48f5c0bffe9ced84d6566`.
The report's source_snapshot.probe_sha256 identifies the reused B121 helper,
not this new runner. Neither these measurements nor the unchanged shared diff
constitutes clean-build, installed, whole-history scaling or machine validation.
