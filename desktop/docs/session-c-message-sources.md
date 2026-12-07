# C114: Explicit Message Sources For New Tasks

Date: 2026-12-08 (Asia/Shanghai). Status: renderer/main consumer implemented
and verified with offline fixtures. Actual installed source consumption is not
accepted by this round.

## Behavior

The workbench now lets the user select historical messages as context for the
next task. The conversation, message page and formal-result view share the same
selection. A compact context control beside the model and loop controls shows
the selected message previews and supports individual removal or explicit clear.
No history is included automatically.

Display eligibility follows the existing source subset: final, nonsuperseded
user requests without input/model provenance, or the exact final assistant
`run_result` referenced by a terminal Run. New selections require a current
snapshot bound to the selected Workspace/Session/Run. The original backend
prepare/confirm remains authoritative for source versions, hashes and eligibility.
Stored previews and local metadata do not authorize a source.

Selections are stored per Session under
`devflow.workbench.message-sources.v1`, separately from text drafts. Storage is
strictly bounded to 100 Sessions, 100 distinct sources per Session and 1,000,000
characters. Each preview is at most 160 Unicode code points. No selection is
silently evicted. Corrupt storage blocks new generation until the user explicitly
clears it; the text draft is preserved. A write failure retains the current
in-window selection and reports that persistence failed.

Send copies the ordered IDs before awaiting configuration or main selection,
then passes them through the existing `sourceMessageIds` field. Pending and
unknown requests lock edits. Resolution uses the original request and never
resends with changed sources. A known same-window creation clears only the
exact original ordered selection. A receipt restored after reload has no proven
original selection, so it cannot clear that selection. Session/model/source
changes still invalidate the original main selection through the existing gate.

There is no new schema, IPC route, capability, backend implementation or startup
mode. Normal startup remains the released A91 logical read-only mode. A95's
explicit Python combined composition does not enable a normal tools CLI.

## Verification

Final source/test tree: `88adb7c2c047f099b595087c7989282da6ef8399`.
Checks ran from `.local/c114-staged-source/desktop`, an explicit-path archive
with committed dependencies. Unrelated shared native-dialog/backend/telemetry
edits were not consumed.

```powershell
npm run build:desktop
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
node --test tests/message-sources.test.mjs tests/generation-send.test.mjs tests/workbench-model.test.mjs tests/session-refresh.test.mjs tests/logical-generation-ipc.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1205-1369-0_26.1205.1369.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/generation-send.browser.mjs --sources
```

The complete isolated desktop build, contract bundle freshness checks and
TypeScript compilation passed. The existing Vite large-chunk advisory remains.
All 42 selected Node cases passed in 4.612 seconds, without skips. They cover
source eligibility/storage, original Send/unknown behavior, workbench/session
regressions and the actual main IPC/profile/journal/start fixture carrying two
original source IDs through resolution.

The final actual Edge source workflow passed. It covers selection, per-Session
isolation and reload, exact IDs, unknown locking, secretless resolution, retained
selection after restored receipts, explicit removal, known-send clearing and
corrupt-storage reset preserving the draft. Desktop, 390px mobile, dark theme
and Chinese/English states were inspected. Preview markup renders as literal
text. Screenshots are retained under
`.local/c114-staged-source/output/playwright/message-sources-{desktop,mobile,chinese}.png`.
The existing `--continuation` browser regression also passed in 9.182 seconds
before the final source-panel guard/text adjustments; the full build and source
workflow were rerun afterward.

The initial Node run passed 41/42: the old integration expectation omitted the
new `CreatedSend.sourceMessageIds` field. The fixture was corrected and extended
to assert original source binding. Initial browser attempts stopped at an open
mobile navigation overlay, then an ambiguous Close locator; the test now closes
the navigation using its scoped control. The first Chinese check changed only
the i18n singleton while persisted settings remained English; it now changes the
saved locale and reloads through the normal settings path. These were test
adjustments, not claimed product fixes. All final checks above passed.

## Remaining Acceptance

The browser uses released codecs and offline bridge fixtures. It does not run
an actual backend/model source-selection chain, installed Electron generation,
or context compaction. No real secrets or paid requests were used. C-BUG-006
startup reliability remains open, with the original 20-second gate and C111/C113
failures preserved. C97 remains the verified package; C111 is unaccepted.
Full C/installed lifecycle/G3/G4/G5 remains incomplete.

All test commands ended. A separate offline preview can be started with
`node tests/generation-send.browser.mjs --sources --serve`; it seeds a completed
sample result and performs no real model request. Its localhost URL is printed
by the command. The staged-source dependency junction must not be recursively
deleted during cleanup.
