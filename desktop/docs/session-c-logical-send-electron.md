# C110: Actual Electron Single Send

The source acceptance now launches the original compiled Electron main, sandboxed
preload and renderer against a private Python runtime and immutable A91
`40151b4b4f49b8ae08730f88a982a1f0b401c919` backend. The real CLI still uses fd3,
the original handshake, HMAC channel and 20-second startup gate. Only its SDK
HTTP transport is injected through the existing trusted Python composition hook.
The transport accepts the one fixed fake credential/target, holds the request,
then holds the original close until the test releases it. External model network
connections are prohibited. Production backend, schemas and capabilities were
not edited; A95's internal combined profile is outside this acceptance.

## Source Repair

The real window exposed a startup selection/history race: selecting a Session
invalidates the main generation document while the first history read can still
be pending. Its failed reply left Send disabled even though the backend was
healthy. The retained Send owner now requests one history refresh after the
invalidation acknowledgement. The existing history owner coalesces that read
behind a pending read. It never retries a creation or control command, uploads
a credential or substitutes an unknown attempt. Failed invalidation still blocks.

The permanent offline counterexample failed against the prior implementation
(one history read instead of two, 0.220s command duration). The repaired source
passed 36 selected Send/history/logical-IPC/session-refresh cases in 3.062s,
no skips, and the isolated full desktop build including TypeScript and generated
contracts. The actual Edge `--continuation` browser regression passed again.

## Electron Evidence

`tests/logical-send-source.electron.mjs` creates only a temporary application,
user profile, source archive and workspace. It saves a fake API Key using the
real preload/main vault and Electron encryption, registers a directory through
the main-owned picker result and configures the original non-secret model
settings. The real composer Send performs metadata registration and original
prepare/start, with max_loops=2 and no old budget/deadline. It asserts exactly one
credential read, one Send IPC, one actual LangChain SDK request, no generation
modal and no renderer confirm IPC.

The window submits pause, continue, guidance and cancel through the original
buttons. Main delivers a non-stale streaming logical snapshot with original
Run identity, received input sequence and limits. While SDK close is held,
the original claim remains, no final event exists and native managed exit keeps
the window alive. Releasing close produces one cancelled terminal event and no
claim. Workspace bytes are unchanged. Backend files, encrypted credentials and
generation journals contain neither the plaintext fake key nor its SHA256.
Restart uses the same user directory, restores the original queued creation
receipt and observes that same Run's cancelled snapshot without another key
read, Send or SDK request.

The first complete flow passed in 73.599s. Screenshot review then strengthened
the test to await synchronized guidance and the actual terminal snapshot after
restart, rather than capturing transient refresh/loading UI. Final expanded
acceptance passed in 76.986s. Both synchronized active and restored terminal
screenshots were inspected; the observed user guidance and cancelled Run match
the persisted facts. Verified source tree:
`cb0b8d6bfe0fa2f64da45028357612351bbe6ae7` (production code is unchanged from
the full-build/36-test tree; later edits only strengthened this Electron test).
This remains source Electron acceptance, not ASAR/installed artifact or complete
Agent work. All test command sessions ended.

## Retained Failures

- The initial harness assumed an empty profile already had localStorage
  settings; it now initializes the application's real defaults. Zero sends.
- Two subsequent source starts hit the original 20-second startup timeout.
  The second returned exact BACKEND_STARTUP_TIMEOUT and original process SIGTERM.
  A failure-cleanup fixture initially rejected the backend-crash acknowledgement
  dialog, causing a 60-second close wait; the test now accepts that exit dialog.
- Diagnostic startup on the same baseline later reached Listening in 15.469s
  (imports9.062s, database initialization0.578s, read-only preparation4.704s,
  execution composition0.640s), before reproducing the Send/history race.
  The root cause of intermittent startup slowness remains unverified; the gate
  was not raised. See C-BUG-006 in the shared B/C intake.
- The first expanded snapshot run reached the actual SDK/streaming state but
  its independent SQLite reader failed with SQLITE_BUSY during pause. A
  one-second busy_timeout was added only to this test-owned read connection.

Failure directories remain under `%TEMP%/devflow-electron-send-*`; successful
fixtures are removed only after original shutdown and verified cleanup. Browser
screenshots remain under `.local/c110-staged-source/output/playwright/`.
All assertions use offline/fake credentials. No shared distribution was changed.
The verified packaged artifact is still C97; installed active lifecycle,
broader provider adapters, installer scope and full C/G3/G4/G5 remain open.
