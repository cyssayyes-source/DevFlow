# Desktop Startup Repair (2026-12-09)

The actual user-data directory reproduced `INCOMPLETE_HANDSHAKE`, exit code 1.
The startup wrapper redacts exceptions; a local diagnostic retained the traceback
privately and showed a migration checksum rejection before the listening frame.
No Computer Use, paid request, user task or secret output was used.

## Legacy Empty Database

The existing database was version 16. Migration 0016 had the exact earlier hash
`4cd1bc99fb4e63d38f6e9652413791055b9e64d9392d2d474ca2f294da5303dd`.
It is reproduced exactly by omitting the later `dispatch_spec` and `dispatch_hash`
columns from the current file. This is an earlier schema, not a line-ending issue.
The other 15 history rows and all schema objects matched their original scripts.
Every business table was empty; one backend lifecycle evidence row existed.

With the original data-directory OS lease held, the recovery helper verified
integrity/history/schema/empty business tables, made a checked SQLite snapshot,
and retained the original database plus WAL/SHM in:
`C:/Users/24586/AppData/Roaming/DevFlow/backend/legacy-v16-20261209-114940`.
It then allowed ordinary startup to create the current empty business database.
Local UI history/drafts, provider configuration/credentials, checkpoint files,
artifacts and telemetry settings were not changed. This is an explicitly bounded
local recovery, not a general migration or an automatic reset on checksum errors.

## Telemetry Startup Ordering

After database recovery, startup wrote its complete 729-byte handshake but the
parent did not observe stdout EOF before its unchanged 20-second deadline.
An otherwise identical diagnostic without the configured telemetry process
reached `ready/healthy` and drained normally. The optional worker was created
before the exclusive startup pipe was closed.

The composition now defers exporter construction/credential resolution and reader
start until after `write_listening_pipe` closes stdout. The same consumer is held
by the execution owner, so later committed events retain the original telemetry
binding. An unstarted consumer closes without spawning or reading credentials;
repeated starts create one worker. Optional activation failure remains nonfatal.
The desktop log now distinguishes window creation from backend readiness using
only phase/health/fixed error code.

Validation: 16 settings/provisioning tests passed, including actual current-user
credential-store roundtrip and deferred start/close checks; strict mypy passed
for both changed telemetry modules. Electron contracts and types passed.
The original installed runtime against the real repaired data directory, with
telemetry still configured, reached `ready/healthy` with all original capabilities
and then returned safe exit. No startup gate or handshake verification changed.

The three changed Python modules were applied as a local source overlay to the
previously staged runtime to avoid packaging other writers' ongoing edits.
The original wheel hash therefore describes its base, not this overlay. A future
normal staging build consumes the committed source fix. Diagnostic scripts and
stderr are in ignored `.local/`; neither credentials nor trace payloads belong
in published logs.

## Renderer Send Capability Repair

The next actual screenshot showed a healthy backend but disabled Send. The
renderer still required `desktop-profiles.v2` exclusively; the normal named-tool
backend declares `desktop-profiles.v3`. The existing main bridge already supports
both. PersistentWorkbench now accepts either supported profile capability while
still requiring healthy readiness and `desktop-generation.v2`.

The Single Send browser consumer passed separately with v3-only capabilities
and legacy v2 capabilities, including enabled-button clicks, one submission,
unknown-outcome locking/reload/resolve, draft preservation and mobile layouts.
The default fixture now uses v3 so the normal product capability cannot silently
fall outside this test again. Renderer production build/types passed. The running
healthy backend is retained; renderer refresh loads the newly built fix.

## Shared Build Output Repair

Vite previously removed `dist/electron` during renderer-only builds, including
the Send repair's final renderer build. This caused the user's subsequent
`start:desktop` to fail with a missing main entry. Vite now retains the shared
output directory. A real `npm run build` preserved the Electron entry's exact
SHA256 `e4f0fc5da6999fa16a8549d3ffdcdb32bd869d6ed39ffca98f4083234a9b1c43`.
Renderer types/build passed. The initial validation
command accidentally ran npm from the repository root and failed before a build;
the desktop-directory repeat passed.

The user also reported a later startup timeout after a full desktop build.
Same-data diagnostic readiness/safe exit and the subsequent normal desktop
launch both passed; the normal log explicitly reports `ready healthy null`.
This is a current healthy launch, not proof of a fixed intermittent timeout.
A-BUG-012 retains that limitation. The build change does not alter the runtime,
database, credentials, catalog validation or original startup timeout.
