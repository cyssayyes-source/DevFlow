# B121 Original Preparation Responsiveness Diagnosis

Status: B-BUG-004 remains open. This round supplies a bounded reproducer and
measured hotspots; it does not change production scheduling or remove checks.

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
