# C111: Installed Logical Send Acceptance

Date: 2026-12-08 (Asia/Shanghai).

The new unsigned portable package builds successfully from immutable source
`a7c646df74eaab97674816ebc97646f2047e1597`. Its installed active lifecycle is
blocked at the original 20-second backend startup gate. It is a candidate,
not an accepted replacement for C97. C110's successful source Electron flow
does not make this installed package pass.

## Fixed Build

The build uses a Git archive in `.local/c111-source`, excluding all shared dirty
backend/telemetry and superseded native-dialog files. Full renderer/main/preload
build and contract checks pass. Locked production dependencies are installed
offline with scripts disabled. The original staging and packaging scripts build
and verify the private runtime, ASAR and complete application inventory.

```text
.local/c111-source/desktop/release/DevFlow-0.1.0-dadca8660b9c-win32-x64/DevFlow.exe
Electron 45.6.1, Windows x64, unsigned, 7,085 payload files
payload_sha256=dadca8660b9cd8fd16d8141e5c0c7ba4e827c1e7a9ed48273f50aa018252d018
python_sha256=1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db
wheel_sha256=ab9b89bfc8136854e4e1f4778a19342de150af5efa916746b4bf3052d78a1ded
lock_sha256=3be50247ebd58918d7cb92fbf51784b3ff10bce36787a50a2d408f83d8f7a5a0
```

No existing application directory was overwritten. The package's normal main
still selects `--desktop-logical-agent`, profiles.v2/generation.v2/logical
observation and run.control. A95's internal Python combined composition and
profiles.v3 do not add a normal CLI/main tool mode. The staged source contains
`.venv` and `node_modules` junctions; do not recursively delete this directory.

## Installed Consumer

`tests/logical-send-installed.electron.mjs` verifies the payload and ASAR main,
then copies the unchanged application to a temporary path containing spaces and
Chinese characters. It launches the actual DevFlow executable and bundled Python
with hostile PYTHONHOME/PYTHONPATH values. Test instrumentation counts original
credential reads/confirm uploads and observes original main snapshot delivery;
it does not replace the SDK or backend and changes no packaged file.

The intended active test saves only `c111-offline-key` through real vault
encryption. Its HTTPS endpoint is a test-owned loopback TCP listener that receives
a TLS ClientHello and withholds the handshake response. No certificate checks
are disabled, no response is simulated and no external provider is contacted.
The subsequent assertions cover one composer Send, logical snapshot/SSE,
pause/continue/guidance, original managed exit during that connection, backend
exit before app quit, unique cancellation/claim release and same-profile restart
without a new upload. These downstream assertions have not executed successfully
because startup failed. This is not evidence of a successful model response.

```powershell
node tests/logical-send-installed.electron.mjs <absolute-package-directory>
node tests/packaged-application.electron.mjs <absolute-package-directory>
```

Run from the isolated desktop directory, using its exact compiled source and
release directory; supply the local Playwright module through
`DEVFLOW_PLAYWRIGHT_MODULE` when it is not installed in the project.

## Preserved Failures

- Initial probe failed because Playwright's main-process evaluation context
  lacks a dynamic-import callback. The test now uses Node createRequire to load
  the original ESM modules. No Send occurred. Its original failure-cleanup path
  also waited 60 seconds for close; the process exited and the fixture remains
  at `%TEMP%/devflow-installed-send-JqCbmY`.
- The next unchanged-package launch failed with BACKEND_STARTUP_TIMEOUT and
  original process SIGTERM, before readiness or Send. Counts were zero reads
  and zero uploads. Retained fixture: `%TEMP%/devflow-installed-send-a51TBK`.
- After the bounded startup diagnostic below, one unchanged-package repeat
  failed with the same timeout and zero reads/uploads. Retained fixture:
  `%TEMP%/devflow-installed-send-d1hgio`. Both test commands exited 1. Failure
  cleanup acknowledged the crash and original application exit; the extra
  successful-backend-exit assertion was inapplicable there and is now restricted
  to the acceptance path. It did not turn either failure into a pass.
- The existing `packaged-application.electron.mjs` regression, without the new
  credential/observation probes, independently failed with the same startup
  timeout/SIGTERM and exit 1. Its unchanged cleanup removed its temporary copy.
  Thus the new module probes are not required to reproduce this failure.

The screenshot at `.local/c111-source/output/playwright/logical-send-installed-failure.png`
shows the original service-exit state, not an active Run. Startup reliability
remains C-BUG-006; no timeout was raised and no automatic restart was added.
The screenshot was inspected and all test-owned DevFlow processes exited.
Final failure-reporting/cleanup-only test edits pass `node --check`; they were
not used to claim another successful installed run. No further startup retries
were performed after the independent existing-regression reproduction.

## Bounded Startup Diagnosis

A separate diagnostic uses the exact package's private Python and application
modules, a fresh data directory, the real v2 fd3/HMAC handshake and the same
20-second Listening limit. Test-only wrappers count SQLite connections and time
original synchronous startup stages. It reaches Listening in 16.531s and exits
through original safe shutdown with code 0. No Run or credential is created.

| Stage | Time Since Diagnostic Start | SQLite Connections |
| --- | --- | --- |
| Imports complete | 9.562s | 0 |
| Database initialization complete | 10.046s | 1 |
| Read-only preparation starts | 10.312s | 3 |
| Read-only preparation completes | 15.640s | 351 |
| Execution composition completes | 16.484s | 397 |
| Listening written | 16.531s | 398 |

The scripts and retained data are `.local/c111-startup-diagnostic.{mjs,py}` and
`%TEMP%/devflow-c111-startup-diagnostic-IkCrmK`. This perturbed CLI diagnostic is
not a successful cold relocated Electron launch. It identifies import and
directory preparation costs but does not isolate filesystem scanning, host
contention or another root cause. No performance repair or cross-chat message
is implied; A95 combined-mode A-BUG-012 remains a separately tracked scope.

Installer/clean-machine/upgrade/restore, wider runtime providers and full
C/G3/G4/G5 remain unfinished. There were no real credentials or paid requests.
