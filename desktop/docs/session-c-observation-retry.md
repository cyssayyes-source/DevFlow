# C116: Explicit Task Observation Reconnect

Date: 2026-12-08 (Asia/Shanghai). Status: source UI and main/preload boundary
implemented; isolated build and bounded consumer checks passed.

## Delivered Behavior

After the existing bounded observation retries are exhausted by a transient
read failure, the workbench offers a reconnect icon above the retained task
records. The action calls the fixed `backend:retry-run-observation` IPC with
only the selected Run/Session/Workspace IDs. Main rechecks the original window
and main frame, argument count, current backend readiness and declared
observation transport before consulting the retained observation broker.

The broker validates the exact selected identity and requires an existing
observer plus a blocked, stale store with an explicitly retryable error. It
retries the same store. Original protocol selection, version/event floors,
logical limits binding and stream ownership remain intact. A second click
while refreshing cannot start another read. No command, generation request,
credential upload, new Run or backend process is retried.

Retryable errors are network failure, timeout, temporary transport capacity,
ended stream and HTTP408/429/500/502/503/504. Protocol/identity failures,
authentication errors, mode-conflict409, disconnection and removed/unknown
subscriptions are refused. This is another read in the original protocol,
never protocol fallback. Existing automatic reconnection bounds are unchanged.
The known default two-domain selection rule remains limited to the initial
validated immutable mode-mismatch response.

The notice uses existing workbench styling and localized text. Its pending
state prevents repeated UI dispatch; navigation/unmount or a newer observation
discards late result feedback. Only the authenticated observation can clear
the stale display and restore control availability. A successful IPC receipt
does not itself establish a current snapshot.

## Verification

Final source/test tree: `0d0e5c713a4a61495ced8331d19bbdf28fd5f05d`.
Checks used `.local/c116-staged-source/desktop`, an explicit-path archive that
excludes shared dirty backend/telemetry/native-dialog work.

```powershell
npm run build:desktop
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
node --test tests/run-observation-retry.test.mjs tests/run-observation.test.mjs tests/run-store.test.mjs tests/mixed-run-observation.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1205-1369-0_26.1205.1369.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/generation-send.browser.mjs --reconnect
```

All65 selected Node cases passed in3.326s, without skips. They exercise actual
RunStore/broker/preload code: six exhausted reads, explicit retry and duplicate
click refusal, selected identity/input bounds, original logical limits guard,
protocol refusal and sanitized fixed-channel IPC. Existing store/observation/
mixed-history cases cover sequence gaps, unknown events, stale snapshots,
backpressure, cancellation and actual Node HTTP/SSE. Those original tests do not
constitute a new Electron or production Python reconnect acceptance.

The browser test runs actual Edge with the real renderer and released-codec
fixture projections. It verifies one visible reconnect entry, the exact original
selected identity, read recovery, no second Send, refusal after a protocol
failure and390px layout. Final reconnect test passed8.492s. Desktop/mobile
screenshots were inspected at
`.local/c116-staged-source/output/playwright/run-reconnect-{desktop,mobile}.png`.
The complete final build/contracts/TypeScript checks passed9.864s after the
renderer correction below; the existing Vite chunk-size advisory remains.
The only subsequent fixture change seeds the same blocked state for `--serve`.

Preserved failures:

- First browser command lacked the isolated fixture's explicit Python path and
  exited1 after1.243s before launching the browser. The corrected environment
  uses the same interpreter as the passing Node cases.
- The next run exited1 after9.486s and found two reconnect buttons. The new
  notice and existing facts panel shared the same sibling React key. Assigning
  the notice its own stable key fixed this local implementation defect. The
  browser now permanently asserts exactly one entry; its complete rerun passed.

## Remaining Gates

No backend wire/schema, startup mode, tool policy or distribution changed.
The new production-main sender/readiness branch was compiled and reviewed;
this round's preload test uses the existing isolated VM bridge, and the browser
uses offline bridge fixtures. It does not claim actual Electron IPC reconnect
or installed active lifecycle acceptance. C-BUG-006 and its20s gate remain;
the C115 startup diagnosis is not a repair. C97 remains the verified package,
C111 unaccepted, and full C/G3/G4/G5 remains incomplete.

All build/test commands ended. An offline preview can be started with
`node tests/generation-send.browser.mjs --reconnect --serve`; select Conversation
one to inspect the seeded blocked state. It performs no real model request.
No paid calls, real secrets or cross-chat messages occurred. Preserve staged
source dependency junctions rather than recursively deleting them.
