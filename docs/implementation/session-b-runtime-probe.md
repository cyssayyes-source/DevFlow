# Isolated Runtime Read Task

The opt-in entry `tests.agent.live_runtime_probe` runs a synthetic DeepSeek task
over the actual role facade, source/model/tool ledgers, SQLite checkpointer,
Windows read adapter and semantic RunFinalizer. It creates a private temporary
workspace containing one random marker and exposes only read_file to the actor.
The user task requires reading that file and reporting its exact marker. The
probe independently checks both the adopted native read and the formal result.

This is an isolated composition root, not public API or desktop activation. It
does not establish machine acceptance, cancellation/recovery admission, the G3
task matrix, or OpenAI live support. A's terminal event remains not_run for
machine validation even when the semantic task succeeds.

## Bounds And Evidence

- Official DeepSeek HTTPS endpoint, nonstreaming, thinking disabled, SDK retries
  disabled; model defaults to deepseek-flash.
- At most ten model attempts, one per step, 2,048 output tokens per attempt and
  70 bounded graph segments. A's Run budget and source admission are also active.
- No process, patch, shell or arbitrary network tool is installed in the exposed
  actor tool set. The workspace contains only synthetic data.
- The credential is read from the locally ignored APIKEY.txt through the existing
  probe parser, then resolved by the persistent credential binding. Neither the
  key nor request headers are printed or written to the report.
- The temporary directory retains both databases, registered artifacts and
  report.json. The report distinguishes physical requests, ledger attempts,
  charged/native usage, tool results, terminal status and each resource drain.
  Monetary cost is unknown; no estimated price is represented as an actual bill.
- A failed task retains its actual state, original attempts and claim. It does
  not fabricate cancellation or release ownership on failure. Re-running the
  command creates a different task and is not recovery of the failed task.

## Offline Preflight

Dependencies include A b324a73 (facade/questions/history), da25580 (tool progress),
55f6750 (authorized replay) and 6df41b6 (semantic terminal publication).

Two tests passed in 357.724s without skips using SDK MockTransport and actual
Windows handles. Success used five HTTP requests, one physical read, original
provider-call continuation and exact marker publication, with terminal claim
release and all transports closed. The failure case injects a connection error
containing a fake secret: it preserves one physical request/attempt and its local
retirement, retains the claim, drains graph/model/tool resources and excludes
the fake secret from report.json. Fixture callback failures are surfaced instead
of being hidden behind the SDK's connection-error classification.

## Explicit Invocation

```powershell
.venv/Scripts/python.exe -m tests.agent.live_runtime_probe --live --credential-file APIKEY.txt --model deepseek-flash
```

Only use the live flag under the existing user authorization for small DeepSeek
tests. This document records offline preflight only; later live evidence must
record all failed as well as successful physical requests independently.

## Live Attempt 1

2026-12-06 06:14:06-06:14:55 Asia/Shanghai, deepseek-flash, official endpoint,
nonstreaming and thinking disabled. Evidence directory:
`C:/Users/24586/AppData/Local/Temp/devflow-b-runtime-probe-9b1z71gi`.

Three physical requests and three completed/locally retired attempts were charged:
planner, actor native read, actor candidate. Native usage was 8,391 input and 287
output tokens (8,678 total); 1,536 cached input tokens are already included in
input usage. Monetary cost is unknown. One Windows native read succeeded and was
adopted. No formal result was published; Run is recovering and retains its claim.
Graph/model/tool drain checks all succeeded.

The last response was a schema-valid step_candidate citing a tool_evidence
artifact visible in tool history. Its verified agent-state evidence array was
empty, so the existing known-evidence check correctly rejected it with
ROLE_OUTPUT_INVALID. No response bytes or authority were rewritten. The next
instruction version explicitly names the eligible evidence_id array and empty
citation behavior; the parser and source authorization remain unchanged. This
failed task is not counted as a successful runtime loop or G3 evidence.

## Live Attempt 2

2026-12-06 06:17:47-06:22:39 Asia/Shanghai, same official model/profile, with
trusted instruction v2 from ee6d662. A question comparison consumer f8bd490 and
graph version b-runtime-probe-v2 fix the new comparison semantics explicitly.
Evidence directory:
`C:/Users/24586/AppData/Local/Temp/devflow-b-runtime-probe-eem153sk`.

The actual planner/actor/read/actor/evaluator/reporter sequence succeeded. Five
physical requests correspond to five completed, locally retired attempts. One
Windows read succeeded and was adopted; its exact original call/continuation fed
the next actor request. The independently checked random marker appears in the
actual read data and formal result. RunFinalizer committed succeeded, exactly one
formal result and one run.finished event, then released the claim. All graph
segments settled and graph/model/tool drains returned true. A read-only check of
the saved event confirms validation_status=not_run.

Native usage was 17,488 input + 696 output = 18,184 tokens. The 1,664 cached input
tokens are included in input usage. Monetary cost remains unknown. Across both
live attempts there were eight requests, two physical reads and 26,862 tokens;
one task failed and one passed. The failed task was not retried or relabeled.

Report SHA-256 values:

| Attempt | report.json SHA-256 |
| --- | --- |
| Failed 1 | f4320779b882c25eb8d5f4e88a56534edc4e7c335a3c04064ebc6f28f3b03809 |
| Passed 2 | a5fc2e2ed45649cc35fd6d6f452b43f6f7bba3a26124e00ec15ababe984ff64e |

This establishes one bounded real DeepSeek semantic read task over the actual
services. It is not the full G3 task matrix, API/desktop execution, machine-test
acceptance or cancellation/recovery admission. OpenAI live remains deferred.
