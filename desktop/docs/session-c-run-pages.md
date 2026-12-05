# Bound collection pages (Round 25)

`RunPageIpc` exposes only `readRunPage` for messages, tools, changes and validation.
Requests contain Run identity, snapshot version/event sequence, collection and a
first/next page intent. Renderer-provided cursors, URLs and arbitrary routes are
rejected. Main derives cursors from its validated snapshot or last delivered page.
Each next-page request also names the previously displayed page number, so a
duplicate click cannot silently skip a page. First-page requests reset position.

Only the currently observed, fresh Run is readable. Main checks original Run,
Session, Workspace, version and sequence before publishing a fetched snapshot
page. A Session message page is filtered to this Run, retains the backend's Session
cursor for further traversal, then performs another getRun read to verify the
original revision. It never treats a different Run's message as this Run's result.
Existing snapshot cursor properties are part of the public frozen projection;
this IPC does not accept them back as authority.

Reads are limited to two concurrent operations and one per collection, with a
15-second deadline. Navigation aborts old reads, resets cursor state, and suppresses
late deliveries. Errors contain fixed public codes. Full schema and semantic
validation remain in force; 409/410 or changed revisions require a fresh snapshot.
No page read executes a tool or changes a business record.

The React view/model retains one current page, discards it when the selected
snapshot or tab changes, and offers next/first controls. It resets main position
on remount. Unknown or stale results do not append to other pages. A page can
contain zero current-Run messages while the Session cursor still has more history.

Verification:

```powershell
npm run build:desktop
node --test tests/run-pages.test.mjs tests/run-observation.test.mjs tests/run-store.test.mjs
node tests/run-observation-installed.electron.mjs
node tests/run-observation.electron.mjs
node tests/run-facts.browser.mjs
```

Build and 54 focused cases pass. Actual installed Electron reads more than 50
persisted messages, rejects a repeated page/injected cursor, reloads, and obtains
the formal cancelled result beyond the first page after same-profile restart.
Actual Electron also rejects foreign-window paging. Edge verifies next/first page
controls, frozen fixtures and desktop/mobile/dark layouts; screenshots are checked.
The installed runtime retains Round-23 hashes; this round changes only C consumers
and test fixtures, without rebuilding or replacing the earlier distribution.

The UI component still awaits real product Session/Run discovery. Input-history
paging, content-reference metadata, detailed Diff and validation applicability
remain distinct work; this does not publish run.control or a Run creation flow.
