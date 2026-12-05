# Referenced message content (Round 28)

The Run facts view now opens referenced message bodies on demand through the
existing authenticated K6 projection capability. Closing the body unmounts its
reader. No message page automatically fetches every reference. Only one bounded
16,384-code-point page is retained per open reader, with previous/next/reload
controls and plain escaped text. Source details include the original digest.

Message DTOs contain the artifact ID, SHA-256 and character count rather than a
byte size. The shared reader therefore accepts this exact identity and expected
total_code_points, then retains the authenticated first page's byte size as
immutable metadata. Later pages must preserve size, total and projection rule.
Existing approval references still require their declared byte size. The change
does not weaken complete approval verification or grant an approval proof.

The backend checks same-Run registration, redacted_projection classification and
the whole artifact's byte hash before serving each page. Main retains its fixed
request/response validation, sender checks, deadlines and two-read bound. The
renderer model also binds the original message's complete character count;
incomplete or changed metadata removes the old displayed text. No raw artifact,
path, URL or token capability was added.

Verification:

```powershell
npm run build:desktop
node --test tests/projection-content.test.mjs tests/approval-review-ipc.test.mjs tests/human-interaction.test.mjs tests/run-pages.test.mjs
node tests/run-facts.browser.mjs
node tests/run-message-content-installed.electron.mjs
```

Build and 41 focused tests pass without skips. Actual Edge verifies lazy opening,
astral character boundaries, both pages, escaped HTML, changed-length rejection,
clearing failed text, reload and close/reopen. Inspected desktop/mobile images
are output/playwright/run-message-content-*.png. The first browser navigation
timed out during page loading; the complete rerun passed.

Actual installed Electron observes a registered referenced Message through the
real Run snapshot, then uses the production reader model over real preload/K6
requests. The two pages exactly reconstruct the Unicode text and match the
message digest/length. Raw, foreign-Run, wrong-hash and injected-path reads fail;
reload still reads the immutable body. Test-only fixture preparation was corrected
to commit raw registration before publishing its derived projection. Readiness
polling follows the existing installed test's explicit status/deadline pattern.

This is read-only observation. It neither creates a public Run flow nor enables
run.control. The installed backend and prior distribution retain their existing
hashes. Discovery/control, detailed Diff, active shutdown and installer/upgrade
remain separate gates.
