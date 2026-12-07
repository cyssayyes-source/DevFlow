# Frontend Interaction Refresh

Date: 2026-12-07

The frontend design chat reviewed the complete desktop interaction flow and
implemented a focused presentation and navigation pass. Existing main-process
command validation, approval review, storage and generation contracts remain
the source of truth.

## Implemented

- Persistent workbench: one-click chat creation, focused composer, chat search
  within the current page, global chat list with project labels, conditional
  pagination and the account menu. The backend currently pages sessions
  globally; filtering those pages by project previously hid valid chats.
- One shared SessionComposer for saved drafts and live-task guidance. Unknown
  guidance retains its text and retries the original request. First-task
  generation remains unavailable pending the separate Send implementation.
- Messages appear first. Technical IDs, versions, budgets and diagnostic
  collections are behind Task details. Completed questions and approvals
  collapse; pending actions stay immediately above the composer.
- The local-history view no longer exposes a second editable task composer.
  The browser-only preview keeps its existing draft capability and accurately
  disables unavailable generation. Resource panels default to closed.
- Project form selects a folder before its optional name adjustment.
- Provider form prioritizes provider, API Key and models; endpoint, display
  name and authentication source are under Advanced settings. Custom endpoints
  and environment authentication reveal advanced fields automatically.
- Settings navigation protects unsaved form edits. Fake disconnected badges
  were removed. Local-only tools, terminal and memory preferences describe
  their actual applicability, without changing or removing stored preferences.
- English resources and responsive layouts cover the new controls.

## Integration Boundary

The active chat `开发工程C` owns Send-to-start and generation persistence, as
recorded in `bugfix-send-flow-task.md`. This refresh does not fabricate budgets,
enable unsupported providers for execution, or bypass that work. Integrate
first-send and retry into SessionComposer, retaining the single-input layout,
explicit pending outcomes and exact-request handling. A future backend-scoped
chat query can replace the global list without client-side page filtering.

Backend project IDs are not merged into the old local-only memory settings.
Runtime consumption of tools, terminal and memory settings remains outstanding.

## Verification

- `npm run build:desktop`: TypeScript, Vite and contract checks passed.
- `node --test tests/run-actions.test.mjs tests/workbench-model.test.mjs`: 18 passed.
- Workbench browser regression and interaction-ux.browser.mjs passed.
- Workbench controls regression passed, including unknown requests, reload,
  capability revocation, approval integrity and narrow/dark layouts.
- Run facts, run actions and human interaction browser suites passed.
- Provider browser regression passed (12 providers, secrets, models, i18n).
- Isolated Electron provider integration passed using only a local test server.
  Real user data, API keys and provider accounts were not used.

Screenshots: `output/playwright/interaction-workbench-desktop.png`,
`interaction-workbench-mobile.png`, `provider-desktop-verified.png`.
Use the full desktop build when rebuilding: the Vite build clears dist and
must be followed by build:electron before starting the desktop client.
