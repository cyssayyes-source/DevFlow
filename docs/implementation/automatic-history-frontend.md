# Automatic Conversation History

The renderer no longer asks users to select prior messages for a new task. The
conversation timeline and run inspector remain read-only, and the composer sends
the current text and generation settings without message IDs. File/project
attachments remain a separate explicit capability.

The logical generation contract opts into `history_selection=automatic.v1`.
Run creation selects eligible final user messages and formal assistant results
from the same session, ordered by the persisted message ordinal. It caps history
at 100 messages and 1 MiB of message content. The existing creation intent
freezes each selected message and version before confirmation; retries and
receipt resolution use that exact selection. The old budget generation contract
and persisted requests without the marker retain explicit-source semantics.
The frozen `run_inputs` record includes the selected ordered IDs and selection
version, so later pagination and new messages cannot alter an existing Run.

Files owned by this slice: `desktop/src/renderer/features/workbench/PersistentWorkbench.tsx`,
`SessionComposer.tsx`, `ConversationTimeline.tsx`, `ConversationTurn.tsx`,
`RunFactsPanel.tsx`, `MessageSourcesPanel.tsx`, `MessageSourcesPanel.css`,
`sourceSelection.ts`, and `desktop/tests/generation-send.browser.mjs`.

Backend and contract changes: `backend/src/devflow/runtime/runs.py`,
`run_creation_intents.py`, `run_authorization.py`,
`contracts/schemas/logical-run-v1/run.schema.json`,
`contracts/desktop_generation_v1.py`, and generated logical generation/run
contract bundles. Targeted backend tests are in `tests/runtime/test_runs.py`.

Verification: `npm run build` and `npx tsc -p tsconfig.electron.json` pass. The targeted browser fixture is
not run because this workspace has no installed Playwright package. The focused
renderer/IPC tests pass. Fifty targeted backend, creation-intent, and contract
tests pass; strict mypy passes for the six changed Python modules. The complete
`npm run contracts:check` and `npm run build:electron` stop at the shared
worktree's stale generated backend contract bundle; direct Electron TypeScript
compilation passes. The current
mixed worktree was not packaged or launched, so first-turn/second-turn/reopen
desktop acceptance and real-Provider behavior remain unverified.
