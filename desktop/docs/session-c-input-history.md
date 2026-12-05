# Input history consumer (Round 27)

RunFactsPanel now displays the frozen input ledger: guidance, submitted answers,
skipped answers and their received/applied/not_applied outcomes. Submitted values
retain false, zero, empty strings and empty containers. Original input/message
IDs, receipt timestamps, payload hashes and question revisions remain inspectable.
Not-applied reasons come directly from the backend. Initial task text remains in
message history; it is not invented as an input-ledger entry.

The existing readRunPage capability now accepts the inputs collection. Main uses
the selected validated snapshot's next_after_input_seq and never accepts a
renderer sequence cursor. Pages must start at the exact next sequence, match the
Run and counters, and pass the frozen schema/semantic codec. A subsequent getRun
read verifies the original snapshot version/event sequence before publication.
Duplicate advancement, foreign owners, skipped heads, empty false-end pages,
changed counters and injected cursors fail without advancing the main position.
Existing concurrency, deadline and navigation cancellation bounds still apply.

Verification:

```powershell
npm run build:desktop
node --test tests/run-pages.test.mjs tests/run-store.test.mjs tests/run-observation.test.mjs
node tests/run-facts.browser.mjs
node tests/run-observation-installed.electron.mjs
```

Build and 57 focused tests pass without skips. Actual Edge checks guidance,
skipped/submitted answers, all three application outcomes, values and source
metadata, paging and desktop/mobile layouts. The inspected screenshots are
output/playwright/run-inputs-desktop.png and run-inputs-mobile.png.

The actual installed Electron test reads 55 persisted input fixtures through
snapshot/SSE and the real listInputs route, rejects repeated advancement and
renderer cursors, then closes and restarts with the same profile. All 55 inputs
retain their identities/text/hashes and become not_applied with the actual
RUN_CANCELLED_BEFORE_START reason. Message paging still finds the formal terminal
result beyond page one. The first run used an incorrect expected reason code;
after aligning the assertion with the backend definition, the full rerun passed.

Input fixture insertion is test-only and does not prove public InputService
reception or graph consumption. Product code makes no business writes and does
not publish run.control. The installed runtime retains Round-23 hashes; the
distribution was not rebuilt or replaced. Product discovery/creation/control,
detailed Diff, active execution shutdown and installer/upgrade remain open.
