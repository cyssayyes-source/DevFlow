# Source Electron Question Consumer

## C120: Published Named-Tool Baseline

Date: 2026-12-09 (Asia/Shanghai). The user resumed the C goal after C119.
Committed `3534236` now publishes the normal named-tool CLI and desktop wiring;
`8fc415a` defers telemetry until the listening pipe closes; `bd9a402` publishes
portable catalog definitions; `0afdb7a` repairs renderer question validation
under the production CSP. These are concrete changes since the blocked A91
consumer. C120 consumes exact backend/desktop baseline
`0afdb7a487f565ca52b0ba8b9ff46268885ab3b1`, excluding later shared dirty work.
It does not change the launcher, startup bound, SDK, production data or package.

The maintained consumer now archives that published backend instead of A91,
and asserts the normal `desktop-profiles.v3`, `desktop-generation.v2`,
`logical-observation.v2` and `run.control` handshake after readiness. It also
asserts that `run.recover` is absent. Startup instrumentation includes the
actual combined `prepare_desktop_agent` boundary. All original question,
paused-answer, checkpoint, cleanup and restart assertions remain in place.

Isolated test tree: `956f7ea911aa4985babc9287c011468d58d90dd4`.
Full `npm run build:desktop` passed, including renderer/Electron TypeScript and
all generated contracts. The existing large-chunk warning remains. JavaScript
syntax passed. The test uses the repository's installed Python dependency
environment through its existing explicit source bridge, not a frozen wheel;
this is source acceptance, not installed-package acceptance.

Exactly one actual Electron question attempt ran against the changed baseline:

```powershell
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1208-852-0_26.1208.852.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/logical-send-source.electron.mjs --question
```

Working directory: `.local/c120-source/desktop`. Exit code1, exact original
`BACKEND_STARTUP_TIMEOUT`, original child exit SIGTERM. Main facts are zero
credential reads, no dialog, no Send/answer call and no observation subscription.
No credential upload or SDK request occurred. The downstream question acceptance
is still unexecuted, despite the separately verified CSP repair. No identical
retry was attempted and no timeout was increased.

Recorded stages from the fixture's import timer:

| Stage | Elapsed |
| --- | --- |
| Runtime imports | 9.376s |
| Checkpoint preflight start / end | 9.429s / 9.432s |
| Business initialization start / end | 9.440s / 10.286s |
| Combined catalog preparation start | 10.510s |

No combined preparation end, composition or Listening record followed. The
stage samples locate the observed interval, not its internal root cause. This
named-tool recurrence belongs with A-BUG-012 and is linked from C-BUG-006; it
does not prove the cause of the older readonly installed failures is identical.

Retained fixture: `C:/Users/24586/AppData/Local/Temp/devflow-electron-send-cKWr0X`.
Inspected screenshot: `.local/c120-source/output/playwright/logical-send-source-failure.png`.
It displays the actual disconnected backend error, not a question. Test-owned
Electron/backend processes ended. The original C113/C111 failures below and in
their linked documents remain valid. The normal named-tool CLI is now published,
but source question, installed active exit and reliable cold startup remain open.

## C113: Historical Attempt

Date: 2026-12-08 (Asia/Shanghai). Status: consumer prepared; actual question
acceptance blocked by C-BUG-006 before Send. No product source was changed.

## Scope

`tests/logical-send-source.electron.mjs --question` extends C110's original
Electron main/preload/renderer and immutable A91 `40151b4` Python CLI fixture.
It keeps fd3, HMAC, the original 20-second startup gate and the real encrypted
fake-key path. The new option supplies exactly one offline OpenAI SDK response
with an `ask_question` proposal and two enum choices. The normal held-request
C110 scenario remains available without the option. No external model network,
real credential, paid call or combined tool startup is enabled.

The downstream assertions are intended to check actual radio options above the
composer, required-answer validation, pause, one original answer receipt, no
resume/application or checkpoint changes while paused, a new observation after
renderer reload, native managed exit cancellation and original history on
restart. These assertions have not run successfully. They are not evidence that
the UI/Human/exit chain is accepted. Existing C84 browser fixtures and A/B internal
Owner tests retain their separate, narrower evidence scopes.

## Attempt And Retained Failure

The isolated test tree was `62d38a0f18caa5a56b5c410776f36cc34da4499a`.
Production desktop sources/package metadata were checked against the fully
built C112 tree `a2fe0638b96e1ef2d63ddcd2cf0de3688b5c5448`; its compiled main,
preload and renderer were reused. Backend inputs came from the fixed A91 archive,
not the shared dirty checkout.

```powershell
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1205-1369-0_26.1205.1369.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/logical-send-source.electron.mjs --question
```

Working directory: `.local/c113-staged-source/desktop`. The command exited 1
with exact `BACKEND_STARTUP_TIMEOUT`; the original child exited SIGTERM.
No Send, credential read, upload, history request or question command occurred.
The rendered failure screenshot was inspected and shows the backend failure
state, not a question. Original fixture and stage timing remain at:

```text
C:/Users/24586/AppData/Local/Temp/devflow-electron-send-DB2GD3
.local/c113-staged-source/output/playwright/logical-send-source-failure.png
imports                         10.672s
checkpoint preflight            10.735s
database initialize end         11.485s
readonly preparation start      11.781s
readonly preparation end        16.625s
```

No composition or Listening stage was recorded before the original gate fired.
Those timings do not establish the startup root cause or a common cause with
A95 combined-mode A-BUG-012. C111's independent installed failures remain valid.
No identical launch was repeated merely to obtain a pass.

## Static Corrections And Offline Check

After the blocked attempt, static review corrected the test's question DTO fields
to `question_id/question_revision`, bound the answer receipt through its `input`
(there is no `receipt.question`), and required a newer original observation
subscription after reload. The close listener is now attached before requesting
BrowserWindow close, so the test cannot miss a quick close event. None of these
test-only changes repairs backend startup or counts as executing the later UI
assertions.

Final test-source tree: `6c5ff9e899d523651abce14c164a5afec9b9af6e`.
JavaScript syntax and scoped whitespace checks passed. A narrow offline check
loaded the final fixture against the archived A91 modules, captured only its
injected transport, and sent one fake request through the installed ChatOpenAI
Responses SDK. It parsed the exact question, passed the released restricted
question-schema validator, retained usage 13 input/7 output tokens and closed
the transport exactly once. Facts were requests=1, closes=1, released=true.
The check started no backend, graph or Electron window. Its script is retained
at `.local/c113-fixture-check.py`; no production test matrix was repeated.

All commands and test-owned children ended. The 20-second gate is unchanged.
The next actual question acceptance requires a resolved startup condition and
must preserve this failure record. C97 remains the verified package; C111 is
still an unaccepted candidate. Full C/installed lifecycle/G3/G4/G5 remains open.
