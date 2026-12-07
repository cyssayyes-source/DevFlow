# C113: Source Electron Question Consumer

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
