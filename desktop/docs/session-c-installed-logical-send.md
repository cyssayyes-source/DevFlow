# Installed Logical Send Acceptance

## C122: Current Committed Candidate

Date: 2026-12-09 (Asia/Shanghai). The continued C audit found newly merged
`02d0d92` installed-runtime smoke evidence and storage/validation commits
`618a738` / `41a1cc7`. Inspection established that the smoke uses
ApplicationBackend outside Electron with zero Runs; it is not the original
packaged Send/active-exit consumer and cannot supersede C121's failure.
C122 nevertheless consumes all currently committed work in one clean build,
so no claim depends on whether the earlier package omitted that merged work.

Archive commit: `edb19d11e964b35c73af9632618c9db294538810`.
Source tree: `20a2de2d3da2683c8bb3c87e5c50b3d3a5d33e2e`.
The original staging and package scripts ran from `.local/c122-source/desktop`:

```powershell
node scripts/stage-backend.mjs
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
npm run package:win
```

Locked dependency installation, checked-hash compilation, full desktop build,
generated contracts and complete20,822-file package inventory passed. This
archive excludes shared dirty runtime/telemetry/native-dialog work. Existing
application/runtime/user-data directories were not replaced. The isolated
source has `.venv` and `node_modules` junctions; do not recursively remove it
through those dependency links.

```text
.local/c122-source/desktop/release/DevFlow-0.1.0-fc72f559c692-win32-x64/DevFlow.exe
Electron45.6.1, Windows x64, unsigned, 20,822 payload files
payload_sha256=fc72f559c69207407906b5ea2403550149e7448f96d4853765279372e764ace9
python_sha256=7679e53fa969789309e81fdad0d52b8cda5f83c9abf7cb31a3c58bf24b31e264
wheel_sha256=7bc307a76ebc6350d11b47682d1a35e97b3a1a04340f92362a5681d7f9a2a4a9
lock_sha256=79513fb1b5cbebb58c19579e4837bb187ccc7080fe18c68f6be44d053169c268
```

Exactly one original installed consumer ran against this new artifact, with
the same Playwright environment shown for C121:

```powershell
node tests/logical-send-installed.electron.mjs D:/Desktop/python_learn/DevFlow/.local/c122-source/desktop/release/DevFlow-0.1.0-fc72f559c692-win32-x64
```

Exit1 at unchanged20s `BACKEND_STARTUP_TIMEOUT`; original child exited SIGTERM.
Failure reporting began85.002s after the post-inventory timer, including package
copy and launch. Original payload/ASAR prechecks passed. Readiness and downstream
Send, snapshot, controls, active shutdown and restart assertions were not reached.
Main facts: reads=0, confirms=0, dialogs=[], observation=null. There was no SDK
connection, real credential access or paid request. The final diagnostic guard
preserved the original startup assertion, and both failure screenshots succeeded.

Retained fixture: `C:/Users/24586/AppData/Local/Temp/devflow-installed-send-Vh9HOk`.
Its `exit.json` independently preserves those zero counts. The screenshot
`.local/c122-source/output/playwright/logical-send-installed-failure.png` was
inspected and shows the disconnected/backend-startup error. All original
test-owned DevFlow/Python processes ended. No repeated launch of this artifact,
gate increase, shared installation replacement or cross-chat message occurred.

The current package remains an unaccepted candidate. C120 source, C121
precompiled package and C122 current committed package reproduce the startup
blocker across three resumed goal turns. Later shared commits inspected before
this report change compaction continuations and documentation, not the startup
entry/catalog/launcher. No further equivalent build or launch is justified
without a relevant stable change. C's full objective remains incomplete and is
marked blocked with the concrete remaining conditions in
[the delivery gates](session-c-delivery-gates.md#c122-blocked-checkpoint).

## C121: Precompiled Named-Tool Candidate

Date: 2026-12-09 (Asia/Shanghai). Status: built and integrity-verified candidate;
original installed Send/lifecycle acceptance still fails before readiness.
This is one new immutable candidate, not a repeat of the old C111 package.

Inspection after C120 identified committed startup repair `41608a7`, including
bounded catalog read reuse and checked-hash Python precompilation. Its separate
earlier package pass is recorded in
[the repair evidence](../../docs/implementation/bugfix-a12-startup.md).
C120's source bridge does not use packaged bytecode, so its failure alone could
not establish the behavior of this changed installed path. C121 built and tested
the actual distribution to resolve that remaining question.

The clean archive uses backend and desktop commit
`0afdb7a487f565ca52b0ba8b9ff46268885ab3b1`, which includes the repair, normal
named-tool mode, telemetry pipe-order fix, portable catalogs and question CSP fix.
Test tree `deaf130e66669b30ceb6041b76e609d3a3327167` changes only the installed
consumer's expected mode/capabilities: profiles.v3, generation.v2, logical
observation.v2, run.control and `--desktop-logical-tools-agent`. It still refuses
run.recover and keeps original Send/control/cleanup/restart assertions.

Build from `.local/c121-source/desktop`:

```powershell
node scripts/stage-backend.mjs --download-dependencies
$env:DEVFLOW_CONTRACT_PYTHON = 'D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
npm run package:win
```

The first offline staging attempt failed because the cache lacked hash-locked
CPython3.13 wheels, including mmh3. The explicit download-dependencies build
then passed without changing any locked version/hash. It uses CPython3.13.9,
the current installed base interpreter, unlike C111's earlier interpreter hash.
Original staging precompiles source with checked-hash invalidation; no source
overlay or application-validation cache is used. Full renderer/main/preload
build, generated contracts and complete package verification passed. Shared
runtime/application/user data were not replaced. Do not recursively delete the
archive through its `.venv`/`node_modules` junctions.

```text
.local/c121-source/desktop/release/DevFlow-0.1.0-51bba0c9b152-win32-x64/DevFlow.exe
Electron45.6.1, Windows x64, unsigned, 20,815 payload files
payload_sha256=51bba0c9b1523b71c48502158c4d7b52895dd944d79a3ec664775d87bd697416
python_sha256=7679e53fa969789309e81fdad0d52b8cda5f83c9abf7cb31a3c58bf24b31e264
wheel_sha256=ab5ee0babdfcea9b3fd27d7a22b84cd99bc4357963fc77c4e5d42e12e65dd8ed
lock_sha256=79513fb1b5cbebb58c19579e4837bb187ccc7080fe18c68f6be44d053169c268
```

Exactly one installed attempt ran with the existing Playwright runtime:

```powershell
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1208-852-0_26.1208.852.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/playwright'
node tests/logical-send-installed.electron.mjs D:/Desktop/python_learn/DevFlow/.local/c121-source/desktop/release/DevFlow-0.1.0-51bba0c9b152-win32-x64
```

Original package inventory and ASAR main equality checks passed, followed by
relocation to a fresh Unicode/space path. Actual DevFlow/private Python failed
at unchanged20s `BACKEND_STARTUP_TIMEOUT`; original child exit was SIGTERM.
Failure reporting began80.665s after the consumer's post-verification timer
started, which includes copying and launching, not just Python startup.
Readiness/capability assertions and all later Send/control/exit assertions were
not reached. Main facts are reads=0, confirms=0, dialogs=[], observation=null.
No original SDK connection, secret lookup or paid call occurred.

Failure screenshot capture then timed out after15s and masked the final thrown
exception; the earlier console output retains the exact startup failure. No
screenshot was created or inspected for this attempt. The consumer now prints
the retained fixture before optional diagnostics and catches diagnostic errors
separately, preserving the original exception. That test-only change passes
syntax/scoped whitespace checks; it was not used to rerun the failed product.

Retained fixture: `C:/Users/24586/AppData/Local/Temp/devflow-installed-send-Ge9jyh`.
Its `exit.json` preserves zero reads/confirms and no observation. Main's separate
backend-exit probe was only attached after readiness, so its null value is not
evidence of missing cleanup; the original lifecycle status observed child exit.
Final command exited1 and all fixture-owned processes ended. No equivalent
package launch was repeated. C-BUG-006/A-BUG-012 remain open with scopes retained;
these results do not prove a shared root cause. This package is not a release,
and full C/G3/G4/G5 acceptance remains incomplete.

## C111: Historical Candidate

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
