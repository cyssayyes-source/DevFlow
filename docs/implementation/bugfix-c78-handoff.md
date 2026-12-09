# C78 Bugfix Handoff

## Latest User Direction And Final Diagnostic

The user replaced native generation review with Send-to-start and in-session
operation approvals above the input. The user then assigned all feature changes
to C, including model/API Key integration and a configurable maximum loop count
instead of production budgets. See [bugfix-send-flow-task.md](bugfix-send-flow-task.md).
All C78 and proposed Send-flow paths are released to C. The bugfix chat and its
subagent made no Send-flow production/test changes. No command remains running.

The last already-running native diagnostic, `node tests/native-generation-window.mjs`,
completed with exit code 0. Its original first page returned response 0 with
aborted=false; native_result and native_cancel_verified both reported cancelled,
credentialReads=0 and providerUploads=0. This verifies that cancellation only;
it does not verify all pages or supported DPI/font configurations. Prior failures
below remain valid historical evidence. Native presentation acceptance is now
superseded for the requested production flow, not retroactively marked passed.

## Latest Increment: Paged Native Review

This section supersedes the single-dialog presentation candidate below.
The bugfix chat releases the following paths after the user's physical Escape
stopped Computer Use. All test commands ended and no matching fixture Electron
process remains. No commit or stage operation was performed.

- `nativeGenerationDialog.ts` now requires an injected Electron Screen with
  getDisplayMatching. Callers must pass the real screen together with dialog.
- The complete summary is paginated into at most 12 lines per dialog. Wrapped
  fields stay on one page; a field exceeding 12 lines is refused. Next and Back
  do not authorize; only the last page exposes Authorize Run. Cancel remains
  the default on every page. All original lines are retained in order.
- Work areas below 640x480 logical pixels are refused. Display identity, scale
  and work-area size must remain unchanged through review. This is a bounded
  layout policy, not a proof for all OS font/accessibility settings.
- `generationBroker.ts` additionally budgets wide ASCII glyphs conservatively.
  C80's context/prepare/current changes are preserved.
- `native-generation-dialog.test.mjs` covers exact paginated content, Back,
  cancellation and navigation between pages, small work areas and changed
  displays. The Electron fixture supplies real screen. Grant/secret/wire code
  is unchanged.

Validation: main TypeScript passed. The following 33 tests passed without skips
in 1.7461124s:

```powershell
node --test tests/generation-broker.test.mjs tests/native-generation-dialog.test.mjs tests/generation-root-binding.test.mjs
```

Actual Windows snapshots showed all digest characters in the original wrapped
single dialog; the first paged dialog was approximately 420x330 logical pixels
with all content and buttons visible. Computer Use's Next action did not advance
the observed modal. Two runs reached the unchanged watchdog and failed, with
not_sent / GENERATION_SELECTION_CHANGED recorded and wrapper exit 1. A subsequent
attempt was stopped by the user's physical Escape; its fixture also reported
not_sent and exited 1. These are retained failures, not manual-cancel successes.

Full final grouped-page native navigation/cancellation and supported DPI/font
acceptance remain OPEN. Do not activate this candidate or call C-BUG-003 closed
based solely on the unit tests. No more Computer Use was attempted after the
user stopped it. No test process or command is left running.

## Ownership

The bugfix chat has stopped editing the three paths below and has no running
commands. C may consume these exact changes and continue C80 without waiting.
No commit was created. C's unrelated source changes are preserved.

## C-BUG-002: Exit Status

`desktop/tests/native-generation-dialog.electron.mjs` now cleans up without
calling app.quit in finally. The outer promise success/failure handlers use
app.exit(0) / process.exitCode=1 followed by app.exit(1). The existing assertions
and 120-second native cancellation guard remain unchanged.

The test-only --verify-failure-exit switch creates a hidden owner window, then
fails inside the same try/finally, before broker preparation or native prompt.
An actual Electron child with a private temporary profile was run using this
switch. It returned code 1, no signal, and TEST_EXPECTED_ENTRY_FAILURE; it never
emitted native_prompt_opening. The child exited and the private profile was
removed. No credential read/upload or visible native dialog occurred.

This verifies failure propagation through the original cleanup path, without
waiting for or changing the real 120-second watchdog.

## C-BUG-003: Presentation Candidate

`generationConfirmationOptions` now wraps every field to at most 48 display
units (ASCII one unit, other Unicode code points conservatively two), preserves
all original escaped characters, and refuses more than 42 resulting lines.
All required fields and digests remain present; oversized legal requests and
large source sets are refused before a native prompt, credential read or upload.
No grant, credential, wire or selection behavior was changed.

The small fixture renders 36 text lines. This is a bounded formatting candidate,
NOT evidence that a Windows native control displays every line at every scale.
Actual Windows inspection at supported display scales remains required before
closing C-BUG-003 or activating this presentation in production. Small work
areas and high DPI may need native geometry checks or a fully reviewable surface.

## Validation

From desktop/:

```powershell
node node_modules/typescript/bin/tsc -p tsconfig.electron.json
node --test tests/generation-broker.test.mjs tests/native-generation-dialog.test.mjs
node --check tests/native-generation-dialog.electron.mjs
```

TypeScript and syntax passed. The selected 23 tests passed with no skips in
1.8887077s. Tests include full digest reconstruction, long model identifiers,
bounded lines, escaped label injection, oversized request/source refusal and
zero credential access on refusal. git diff --check passed.

Observed SHA256 after verification (whole files, before subsequent C edits):

- generationBroker.ts:
  ddd84c57e34d8340f4c0d953a3f0f61e6455bd837da77dd5863499e04dc5a4fb
- generation-broker.test.mjs:
  92432a6c4e02b621e27b8ecbcdf85accb4c703476c96d2c64b978aa4d9c35975
- native-generation-dialog.electron.mjs:
  3653447502a662837f5a05b2a109cf4b323259817c4d06fba223e8e54c8ea110
