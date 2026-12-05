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
