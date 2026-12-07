# C90 Conversation Model Configuration

Date: 2026-12-08 (Asia/Shanghai).

The conversation now mounts C87's existing `GenerationConfigurationModel` from
the workbench owner. The compact model-options panel uses the existing model
selector, FloatingPanel, profile IPC and receipt history. It adds no backend
route, creation request, credential read or model probe.

Streaming and DeepSeek thinking are visible checkbox options stored as strict
booleans in workbench settings. Legacy settings without these fields migrate to
visible defaults of streaming on and thinking off. OpenAI always supplies its
published `thinking=false` constraint; the DeepSeek preference remains stored.
The actual provider family must be explicit, as before. Unsupported configured
providers remain selectable in settings but cannot register a generation profile.

An explicit Apply command synchronizes nonsecret metadata through the original
main inspection and CAS registration. Registered state includes the authoritative
provider/model/version. An unknown result offers only original receipt resolution.
This optional configuration operation is not another confirmation requirement
for future Send. The future Send path must synchronize its selected configuration
as part of the already requested single-send flow, without adding a modal.

The model owner survives conversation/local-history navigation. Component scope
changes invalidate old publication: session switch, settings navigation, unmount,
capability loss or option changes cannot publish a late result as current. The
retained main mutation is still available for exact inspection/resolution. This
does not cancel or undo a configuration already committed by the backend.

## Verification

An independent index/source at `.local/c90-staged-source` excludes unrelated
backend work and superseded native-dialog repairs. That directory contains a
node_modules junction and must not be recursively removed through the junction.

```text
npm run build:desktop
  Complete renderer/main types, Vite and seven contract checks passed.
node --test tests/generation-ipc.test.mjs tests/generation-selection.test.mjs tests/generation-history.test.mjs tests/workbench-model.test.mjs
  65 tests, 4.832s, no skips, passed.
node tests/generation-configuration.browser.mjs
  Final 9.709s, passed.
node tests/workbench-controls.browser.mjs
  Passed, including original controls/unknown receipts and mobile/dark layouts.
node tests/provider-settings.browser.mjs
  Both settings and provider flows passed.
node_modules/.bin/tsc -p tsconfig.app.json --noEmit
  Final renderer types passed.
```

The new browser fixture uses schema-validated ProfileRecord data and the actual
Workbench, settings parser, selector and configuration controller. It covers:

- Original saved vault reference and exact selected model/options; no secret,
  Run request, probe or preparation method is invoked.
- Fresh registration and unchanged-profile reuse, exact expected versions and
  active-Run refusal using `DESKTOP_PROFILE_IN_USE`.
- Full page reload preserving options and consulting the original profile.
- Lost registration receipt across reload followed by its original resolve
  handle without another registration.
- Delayed inspection while changing model; delayed registration response while
  navigating to settings and back, then original-record reuse.
- Session changes, capability withdrawal, unsupported provider refusal and
  disabled task Send; desktop and 390px dark layout/overflow checks.

The browser fixture is not actual installed backend acceptance. Existing main
IPC tests cover encrypted journals, credential binding and backend replacement.
No real key, paid request, model HTTP or installed package was used in C90.

## Failed Attempts And Limits

The first browser flow passed before the added navigation case. That added case
initially waited for a cumulative browser call count after page reload had reset
it, causing a 10s assertion timeout. It now waits on an explicit held original
registration response. A second run completed the navigation assertions but
tried to close the mobile sidebar after Escape had already closed it; the test
now checks that closed state. The final complete flow passed. Screenshot review
found and fixed the missing English Version label. Review also corrected the
initial fixture's invented active-Run error name to the actual published code.
No product timeout or authoritative check was weakened. Vite's existing bundle
size warning remains. No independent agent review is claimed.

Public loop-only creation, observation and finalization remain unavailable in
the stable backend. A74's new accounting document is not an HTTP producer or
negotiated RunSnapshot. C90 creates no hidden budgets and does not enable Send.
Normal startup remains metadata-only and installed acceptance remains pending.
The full C/G3/G4/G5 objective remains active.

Interactive fake preview:
http://127.0.0.1:52153/tests/ui/generation-configuration.html
It uses the same fixture without real credentials or model calls.
