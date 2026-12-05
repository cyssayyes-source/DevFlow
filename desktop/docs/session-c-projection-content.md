# Restricted projection content

Date: 2026-12-06 (Asia/Shanghai).

The main process exposes one readProjection IPC operation. It accepts only the
desktop-v1 run_id, artifact_id, expected sha256 and bounded code-point offset/
limit. ApplicationBackend uses its existing verified lifecycle connection;
renderer input cannot supply a host, token, path or classification. The server
remains responsible for same-Run access, committed registration, source/hash
integrity and redacted_projection classification.

The IPC validates request and response against the formal lifecycle schema,
binds each returned page to the request, allows at most two simultaneous reads,
and aborts old renderer requests on navigation/process loss. Failures return
fixed public codes without exception text. The existing lifecycle transport
provides byte/deadline limits and leaves capacity for shutdown/readiness.

The text viewer retains one page of at most 16,384 Unicode code points, has
explicit previous/next/reload controls, and checks reference size and stable
pagination metadata. Late reads cannot replace a newer selection. Content is
React text, never HTML or executable markup. A reference-mode approval now shows
the projection but remains unapprovable until A supplies and validates the
complete trusted approval-display producer. A generic display read is not an
approval-completeness proof; denial remains available.

Validation:

```powershell
npm run build:desktop
node --test tests/projection-content.test.mjs tests/run-observation.test.mjs tests/lifecycle.test.mjs tests/human-interaction.test.mjs
node tests/projection-content.electron.mjs
node tests/run-observation.electron.mjs
node tests/human-interaction.browser.mjs
```

Build and 59 focused tests pass. Actual Electron reads a registered artifact from
the installed backend/storage through production preload and main. It verifies
an astral character at the 16,384-code-point boundary, final-page reconstruction,
raw/foreign-Run/hash/path rejection, reload and managed exit. Fixtures are prepared
by a separate test-only process using the installed storage implementation.
The first fixture attempt omitted the terminal Run's finished_at and was rejected
by SQLite; the fixture now supplies that fact. The initial Electron assertion
also raced startup; it now polls awaited actual status before content requests.

Actual Edge validates escaped content, both paging directions, continued approval
gating, desktop/mobile and dark/translated existing interaction views. A first
cold browser navigation timed out; the complete rerun passed. Screenshots are in
ignored output/playwright and inspected. The runtime hashes are unchanged from
session-c-owner-v2.md. These tests do not establish live Run observation/control
or complete reference-argument approval behavior.
