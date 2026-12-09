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
