# C109: Selected Session Refresh

Sending from a Session on a later catalog page now refreshes that exact Session
through the existing authenticated `listSessions` reader. The selected record
has its own read revision and selection scope. A late catalog response cannot
replace it, and selecting the same row preserves the refreshed current Run.
Changing selection starts a fresh bounded read; prior selection responses are
discarded. The visible catalog page does not move when Send completes.

The reader accepts at most 64 pages of 100 records, checks a five-second work
deadline before and after each awaited page, rejects repeated IDs/cursors and
checks the original Workspace. An already pending bridge request retains its
existing transport timeout. Missing, malformed, expired or unsuccessful reads
show a retry notice without inferring current state from a creation receipt or
automatically restarting pagination. Explicit Refresh retries the selected read
and catalog reads independently. Run observation still supplies live status.

## Verification

C108's original code was reproduced in actual Edge: select the fourth Session
on the second page, send after its old Run finishes, then finish the new Run.
The snapshot displayed succeeded, but the composer stayed blocked on
`Task created, refreshing records`; the browser assertion timed out after 10s.
This was the first-page-only refresh defect, not a backend capability issue.

The isolated C109 source passed `npm run build:desktop` (9.578s), including both
TypeScript builds and every generated contract check. The following 27 Node
cases passed in 0.349s, no skips:

```text
node --experimental-strip-types --test tests/session-refresh.test.mjs tests/generation-send.test.mjs tests/generation-history.test.mjs tests/workbench-model.test.mjs
```

`node tests/generation-send.browser.mjs --continuation` passed in actual Edge.
It covers the original five-Send flow, unknown reload/resolve, unchanged/newer
draft handling, late conversation response isolation, second-page creation,
same-row reselect, catalog navigation, return to the selected Session and
terminal-to-next-task availability without automatic resubmission. The first
extended test used `First page` instead of the existing `Back to first page`
accessible label; that test-only locator was corrected before the passing run.
Desktop, 390px mobile and dark screenshots were generated; terminal/next-task
and uncertain mobile screenshots were inspected with no overlap or overflow.

The verified source tree is `2636a9da4b6f6c073ccb3fb65024c11e52576541` (the full
build/Node tree differs only in the corrected browser locator). Artifacts remain
under `.local/c109-staged-source/output/playwright/`. This is source UI acceptance,
not installed active lifecycle acceptance. No real credential or paid request
was used; no shared distribution or backend public capability was changed.
The verified portable artifact remains C97. A94's optional combined catalog is
internal; normal desktop startup still uses A91's read-only mode.
