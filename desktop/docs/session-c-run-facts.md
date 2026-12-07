# Read-only task facts (Round 24)

`RunFactsPanel` accepts the main-validated `RunStoreState`. Its typed fields match
frozen v2 Run/message and v1 budget/tool/change/validation projections. It renders
overview, messages, tool calls, change summaries and validation records in the
existing workbench typography/theme. Keyboard tabs, wrapped identifiers, bounded
scrollable message bodies and explicit stale/missing states are included.

The view preserves the distinctions needed for review:

- Consumed and reserved counters are separate, with original measurement quality.
  Unknown measurements do not become zero cost or proof of exact accounting.
- Formal results match `run.result_message_id` and `usage_class=run_result`.
  A result outside the current page is not replaced by a process message.
- Message provenance and superseded/partial status remain visible.
- Successful tool execution does not set validation status. Historical validation
  records show their original scope/environment digests beside the current Run's
  separate validation status.
- Change summaries show only published status/file count/call identity. They do
  not invent per-file Diff, journal evidence, rollback or attribution.
- Pagination cursors and content references remain explicit incomplete views.
  No arbitrary content lookup or mutation is exposed by this component.

Verification:

```powershell
npm run build:desktop
node --test tests/human-interaction.test.mjs tests/run-store.test.mjs tests/backend-codec.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE = '<absolute path to playwright>'
$env:DEVFLOW_BROWSER_CHANNEL = 'msedge'
node tests/run-facts.browser.mjs
```

Build and 59 focused regressions pass. Actual Edge exercises frozen-validated
fixtures, Unicode/escaped markup, provenance, unknown/reserved budget, result
identity, tool/change/validation separation, missing pages/references, stale/null
states, keyboard navigation, English/Chinese and desktop/mobile/dark themes.
Screenshots under output/playwright/run-facts-* were visually inspected. The first
browser invocation stalled during Vite dependency optimization; it was stopped,
explicit browser deadlines added, and the second invocation passed.

This is a tested read-only component, not a live workbench workflow. The preview
is `node tests/run-facts.browser.mjs --serve` at its printed URL. Workspace/Session
discovery and control are unpublished; the component does not treat local chat IDs
as backend IDs. Complete collection pagination, reference body loading, detailed
Diff, current validation applicability and actual task integration remain open.

## Round 64: complete frozen budget limits

The overview previously showed the four cumulative budget counters and the
absolute deadline, but omitted the existing per-step attempt cap, per-attempt
output-token cap and original deadline duration. It now renders all three from
the same validated snapshot, beside the unchanged consumed/reserved counters.
All seven frozen limits are visible. These are read-only original limits, not a
budget editor, cost estimate or generation authorization.

`npm run build:desktop` passed, including TypeScript and generated contract
freshness. `node tests/run-facts.browser.mjs` passed on actual Edge on the first
run with the three added fields checked against the frozen-validated fixture in
English and Chinese. Existing unknown/reserved accounting, formal result,
reference paging, keyboard, stale and null-state checks also passed. Desktop
English and 375px Chinese dark screenshots were inspected: labels wrap without
overlap or horizontal overflow. Browser/test-server resources closed normally.

Built renderer `dist/assets/index-BnRR7Osw.js` SHA-256:
`29ea3fdd17505aecb854959ffdd70e058412bd7ffebb6deaa4fc32f997468864`.
The existing Vite chunk-size advisory remains; the build succeeds.

No backend, schema, IPC, capability or shared distribution changed. C62
`31b10c5` remains the latest installed end-to-end evidence; it is not rerun for
this display-only change. A confirmed the user's per-Run native-confirmation
choice after C63 `e4c668d`, but the trusted generation contract and production
creation/control remain pending. Full C/G3/G4/G5 completion is not claimed.
