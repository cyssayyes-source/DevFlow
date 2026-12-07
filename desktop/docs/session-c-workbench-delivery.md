# Workbench receipt ownership

Round 61, 2026-12-07 (Asia/Shanghai).

## Reproduced defect

With one surviving WorkbenchIpc, a createSession response delayed until after
resetRenderer returned accepted and its Session to the original caller. Reusing
that requestId after the write capability became unavailable also returned the
cached accepted receipt. Only one POST occurred: the defect was delivery and
authority checking, not a second server mutation. Workspace creation had the
same path. List responses already checked renderer ownership but omitted the
original connection and current read capability after awaiting HTTP.

The new regression cases were run against the unchanged compiled C60 code
first. All four selected top-level tests failed, including ten create-boundary
and four list-boundary subtests: 18 reported failures, zero skips, 1.415s. The
real HTTP case also reproduced the late accepted receipt before the fix.

## Behavior

Each retained create entry now binds its original main-owned connection. Every
request, including an exact cached lookup, requires the current write capability
and that same connection. Each waiter captures its own renderer lifetime and
rechecks sender, connection, capability and closure after the original task
settles. A sent outcome whose delivery lost ownership returns only the existing
WORKBENCH_OUTCOME_UNKNOWN result, without Workspace or Session metadata.

Main retains the real task result. A current authorized caller with the exact
original request can retrieve that receipt without another POST. An actual lost
HTTP reply remains unknown, and a pre-dispatch refusal remains not_sent. Existing
request fingerprints, bounded history, native selection consumption and explicit
creation behavior are preserved. There is no same-title inference, automatic
retry, server idempotency claim or retention across a full main-process restart.

Both metadata list routes now recheck their original connection and read
capability before delivering a page. This uses the existing WORKBENCH_CANCELLED
result. No IPC channel, public schema, route or capability was introduced.

## Verification

```powershell
cd desktop
npm run build:electron
node --test tests/workbench-ipc.test.mjs tests/workbench-transport.test.mjs tests/workbench-model.test.mjs tests/workspace-directory.test.mjs
```

Electron TypeScript compilation and all five contract freshness checks passed.
The final suite passed 57 reported tests, including subtests, in 2.067s with zero
skips. It covers Session and Workspace creation across renderer reset, sender
revocation, capability loss, backend replacement and close; separate old/new
waiters; cached receipt gating; both list routes; native selection and existing
unknown-result/no-replay behavior.

The new integration case uses actual authenticated loopback HTTP and the actual
frozen codec/transport. A barrier holds an already decoded response before IPC
delivery. The old caller receives no metadata, the authorized original-request
lookup returns the known receipt, and the server observes exactly one POST. A
second barrier rejects the original list page after connection replacement. IPC
registration and the connection selector are controlled test boundaries; this
is not a new installed-backend or actual Electron-window acceptance claim.

Compiled main/backend/workbenchIpc.js SHA256:
08ecb8525ccfe4cba9bae282ab8d913ac4ba796c271723d930e9ae0f75eb9dc8.
Test-owned directories, HTTP connections and servers were closed; all commands
exited. Scoped diff checking passed. No UI, shared runtime or distribution was
changed, and C59 installed evidence is reused without another history chain.

## Remaining delivery

A51 remains unpublished. A's next planned frozen Artifact producer and
artifacts.read handshake will need actual installed positive consumption after
its stable fixture/hash arrives. Current production still lacks artifacts.read,
validation.read and run.control. Trusted generation/Run creation, detailed
Diff/log bindings, active installed shutdown, restore/upgrade and the remaining
C/G3/G4/G5 requirements remain open. No paid request occurred.
