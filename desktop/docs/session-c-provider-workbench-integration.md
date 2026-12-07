# C89 Provider Settings And Workbench Integration

Date: 2026-12-08 (Asia/Shanghai).

This round integrates the released frontend refresh described in
`docs/implementation/frontend-interaction-refresh.md`, the provider editor and
its existing encrypted credential vault. It does not publish a new backend
generation adapter or enable first-task Send.

## Delivered Behavior

- Settings retain explicit provider type and opaque credential reference through
  their actual parser. Plaintext API Keys are not copied into localStorage.
  Configuration persistence precedes retirement of an old reference. A browser
  quota-failure case verifies that the persisted old reference is not deleted.
- Twelve provider presets feed model listing and an explicitly selected, bounded
  model probe. OpenAI-compatible, Anthropic and Gemini protocol probes use fixed
  routes, a single-use main binding, bounded replies and cancellation. Existing
  environment consent remains separate from directly supplied or stored keys.
- The conversation has one input for the saved draft or current Run guidance.
  Unknown guidance retains its original body/key, including across reload and
  task termination. Questions and approvals remain above that input; completed
  interactions collapse. Message content is primary and diagnostic facts remain
  available under task details.
- Global session pages no longer hide records from other projects. Search is
  scoped to the displayed list, project identity remains visible, and new-chat
  creation retains unknown-POST handling. Settings navigation protects unsaved
  general, tool and terminal edits.
- A repeatable browser runner now executes both settings/provider flows. The
  Electron integration now exits and launches a second real process with the
  same isolated user directory before resolving the original encrypted key.

## Verification

All verification used `.local/c89-staged-source`, exported from an independent
Git index. Superseded native-dialog repairs and other chats' dirty backend work
were excluded. The isolated directory contains a node_modules junction; it must
not be recursively deleted through that junction.

With `DEVFLOW_CONTRACT_PYTHON` set to the repository's `.venv-contracts` Python:

```text
npm run build:desktop
  Renderer types/Vite, seven contract bundle checks and main types passed.
node --test tests/provider-connection.test.mjs tests/provider-credentials.test.mjs tests/run-actions.test.mjs tests/workbench-model.test.mjs tests/human-interaction.test.mjs tests/generation-history.test.mjs
  88 tests, 2.671s, no skips, passed.
node --test tests/generation-ipc.test.mjs tests/generation-selection.test.mjs
  54 tests, 3.663s, no skips, passed.
```

The first test command also named nonexistent `generation-configuration.test.mjs`;
this Node version ignored that argument. It is not counted as coverage. The
second command exercises the actual selected-model controller in the IPC suite.

Using the bundled Playwright library and installed Edge, these eight commands
passed, comprising nine browser flows:

```text
node tests/provider-settings.browser.mjs
node tests/interaction-ux.browser.mjs
node tests/workbench-controls.browser.mjs
node tests/generation-history.browser.mjs
node tests/human-interaction.browser.mjs
node tests/run-facts.browser.mjs
node tests/run-actions.browser.mjs
node tests/workbench.browser.mjs
node tests/provider-desktop.integration.mjs
  Separate actual Electron integration passed.
```

The Electron test uses only a local HTTP fake provider and a unique test user
directory. It verifies actual preload/IPC, encrypted-file bytes, no plaintext in
metadata, process restart, exact restored provider/reference, a second model
probe and credential deletion. Its three local requests are one model list and
two selected-model probes. No real credentials, paid requests, installed package
replacement or user-data upgrade occurred.

Desktop, 390px and 320px layouts, light/dark variants and English/Chinese were
checked in the suites. Inspected screenshots include the desktop workbench,
mobile interaction dock, actual Electron provider editor and 320px editor.
Artifacts are under the isolated source's `output/playwright` and
`desktop/output/playwright` directories.

## Preserved Failures And Limits

- Settings tests initially counted provider-filter options as models and later
  targeted the removed multiline model editor. They now target the model listbox
  and actual per-model remove button. No product behavior was weakened.
- The added quota-failure test initially used an ambiguous API Key locator that
  also matched the reveal button; it now targets the existing input ID.
- Two browser launches omitted `DEVFLOW_BROWSER_CHANNEL=msedge` and failed before
  opening a browser because bundled Chromium was absent. Both passed with Edge.
- A settings run concurrent with other Vite services timed out before finding
  the permission menu. Shared optimizer interference was suspected, not proven;
  the final sequential run passed. No timeout was extended.
- Vite retains its existing large-bundle warning. No independent subagent review
  is claimed: that task returned empty output and was stopped.

Twelve configuration presets do not imply twelve production SDK adapters.
Current generation registration remains explicitly OpenAI/DeepSeek. C87's exact
model/profile controller is still awaiting mounting with the real loop-only
creation/observation wire. The latest A73 work is internal dispatch only; no
hidden seven-budget values or fabricated unlimited limits are supplied. Normal
startup stays metadata-only, installed acceptance stays at its prior baseline,
and the full C/G3/G4/G5 goal remains active.

The built browser-only preview is available at http://127.0.0.1:54795. It does
not expose the Electron credential bridge or connect a production backend.
