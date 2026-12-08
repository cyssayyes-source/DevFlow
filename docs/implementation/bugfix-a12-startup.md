# A-BUG-012: Bounded Catalog Startup Reads

Date: 2026-12-08 (Asia/Shanghai). Writer: the user-assigned A1/A2 bugfix chat.
The user requested continued repairs. The intake's A-BUG-012 was open with no
implementation writer; this round implements a source-verified repair candidate.
Source startup and the unchanged relocated installed startup test now pass for
the second isolated candidate. The first candidate's failure remains below.
The repair is ready for reporter review; no distribution has been published.
No other chat was messaged. The reporter-owned intake is unchanged.

## Reproduction And Cause

An actual `RuntimeFixture` with SQLite, the original data-directory lease and
artifact store ran `prepare_desktop_agent` before source edits. A wrapper around
`db._connect` counted actual opens; `time.perf_counter` measured the preparation.
The fixture was cleaned up by its original `doCleanups` in `finally`.

| Measurement | Before | After |
| --- | --- | --- |
| Combined preparation | 27.881s | 5.781s |
| Combined read-only connections | 1,390 | 3 |
| Combined write connections before repair | 74 | Write transaction code unchanged |
| Read-only preparation | Not measured this round | 1.413s, 3 read-only connections |
| Actual combined Node-owned Listening | Earlier A95 failures retained in intake | 16.072s, within unchanged 20s gate |

These are individual local measurements, not a latency guarantee across hosts.
The prior A95 and C110/C111/C113 failures remain valid historical evidence.
This round confirms a catalog connection-setup cost; it does not attribute all
installed startup latency to SQLite.

## Implementation

`SqliteDatabase.read_session` retains at most one idle read-only connection
during synchronous, lease-owned desktop catalog preparation. Only the new
materializing `read_one` API participates. Each call begins a new transaction,
fetches one row, closes the cursor and rolls back before returning. No row or
artifact-byte cache is added. All original metadata, ownership, schema, digest
and byte reads still run. The catalog/Run ownership pairs now use equivalent
single-query checks within one committed snapshot.

Ordinary `snapshot` and write UoW connections remain independent. FULL
synchronous, foreign keys, query-only mode and busy timeout remain enabled.
Read, cursor-close, rollback and connection-close failures propagate; failed
connections are discarded. Nested setup scopes share the outer scope. Copied
contexts cannot reuse a connection from another thread or after the original
scope closes. All startup read connections close before readiness is published.

Only `prepare_desktop_agent` and `prepare_desktop_readonly` enable reuse. The
original lease checks, activation transactions and disabled/revoked decisions
are retained. No CLI mode, capability advertisement, timeout, migration,
execution owner or component implementation resource was changed.

## Verification

Commands use `.venv/Scripts/python.exe` and `PYTHONPATH=backend/src`.
There are 91 distinct passing Python cases and one skipped case across the
following invocations, not a single combined all-green suite:

| Invocation | Result |
| --- | --- |
| `-m unittest tests.storage.test_read_session tests.runtime.test_catalog_startup -v` | First candidate: 9 cases in 17.752s, 7 connection-lifecycle cases passed and 2 connection-count failures. An additional Run-artifact ownership reader still opened 375 combined / 90 read-only connections. This reader was subsequently routed through `read_one`; the guard and byte verification were retained. |
| `-m unittest tests.runtime.test_catalog_startup tests.storage.test_catalog_read_session tests.storage.test_sqlite -v` | 55 passed in 66.533s. Includes final connection counts and 30 existing artifact/tool-metadata cases rerun under reuse, plus the ordinary SQLite regression suite. |
| `-m unittest tests.integration.test_combined_catalog_startup tests.integration.test_logical_desktop_bootstrap.LogicalDesktopBootstrapTests.test_logical_cli_registers_prepares_and_reopens_original_exact_profile tests.runtime.test_desktop_agent_policy tests.runtime.test_desktop_readonly -v` | 9 passed in 133.232s. Combined cold Listening 16.072s, original HMAC v2 / Node fd3 owner, original safe shutdown and exit, no Run/credential work. Normal logical read-only CLI registration, preparation, original profile restart and operator-disable/revoke cases passed. |
| `-m unittest tests.storage.test_artifact_registry tests.storage.test_artifacts -v` | Isolated candidate: 21 cases in 14.583s, 20 passed and one existing symlink test skipped because Windows denied symlink creation (1314). |

The new combined startup test selects the existing internal Python mode inside
its disposable child. The original CLI and Node owner harness are unchanged;
this is not a new public combined CLI feature. Its 20-second wait is unchanged.

Strict normal-import mypy passed for all seven changed production files in the
isolated candidate. The ordinary artifact suites also ran there. Earlier
six-file mypy success is superseded by this final seven-file result.

## Isolated Installation Candidate

Source: archive of `d884d96fc0092135046af8736fbdefe609593865` plus exactly the
seven production files and four test files listed below, staged in
`.local/a12-startup-source`. Other shared worktree edits are excluded.
The staging directory contains `.venv` and `desktop/node_modules` junctions;
do not recursively remove it through those dependency links.

The original `node scripts/stage-backend.mjs` completed using locked offline
dependencies. Runtime identities:

```text
python_sha256=1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db
wheel_sha256=a4aaef30ae807c496fb8a247427fe98bcac6843829c226cabef6f4ef8608d22a
lock_sha256=3be50247ebd58918d7cb92fbf51784b3ff10bce36787a50a2d408f83d8f7a5a0
```

The original `node scripts/package-windows.mjs` completed successfully,
including renderer, main/preload, contract and complete payload checks. It
created a new unsigned candidate with 7,105 payload files:

```text
.local/a12-startup-source/desktop/release/DevFlow-0.1.0-7acaa933c995-win32-x64
payload_sha256=7acaa933c995831c811364db05cfea1d67b338e14848ce78ae8ed1117483546c
```

The unchanged installed-consumer command, run from the isolated desktop:

```powershell
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
node tests/packaged-application.electron.mjs D:/Desktop/python_learn/DevFlow/.local/a12-startup-source/desktop/release/DevFlow-0.1.0-7acaa933c995-win32-x64
```

Result: exit 1 at the first relocated launch, before readiness or Run/credential
work. The original 20-second main-process gate reported
`BACKEND_STARTUP_TIMEOUT`; the original child exit was observed with `SIGTERM`
and `runtimeSafety=unverified`. The existing test's cleanup completed. It did
not reach single-instance, managed-exit or same-profile-restart acceptance.
No identical installation retry was performed merely to obtain a pass.

A separate, unchanged diagnostic then sampled the same immutable package:

```text
node tests/backend-startup-diagnostic.mjs D:/Desktop/python_learn/DevFlow/.local/a12-startup-source/desktop/release/DevFlow-0.1.0-7acaa933c995-win32-x64
```

This completed with exit 0, Listening 15.196s, safe shutdown, original child
exit 0 and zero stderr bytes. Python wall time was 15.110s and CPU time 12.656s,
including sampling overhead. The complete package inventory/hashes remained
unchanged before and after use. Of 126 samples, 48 top frames were import path
stat checks, 29 were `rfc3987.match`, and 9 were SQLite `_connect`.
These are remaining investigation targets, not a proven explanation of the
relocated launch failure. The diagnostic warms package reads during inventory
verification and does not use the relocated Electron launcher.

Raw evidence is retained at
`C:/Users/24586/AppData/Local/Temp/devflow-startup-profile-sx3tw7`:

```text
startup-profile.json SHA256 5AF9323C665E6225502B750234A2488EF8963A62B384E1EC28022ACF547EFAB8
result.json          SHA256 88D243DFDF65BDAC8F6119B4C05598B92B453C005DA29C1F93F197AC596C4346
```

No existing release was replaced. This first isolated candidate is not an
accepted distribution. At this point A-BUG-012 had passing source
performance/owner-gate evidence but its installed check remained open; the
second candidate's passing result is recorded below. C-BUG-006 and its separate
source question workflow are not closed by this work. All commands and their original
test child processes completed. No live provider call or user credential access
occurred. Final scoped `git diff --check` passed, and the 11 source/test files
were hash-compared with the isolated candidate.

## Candidate Identity

Changes are uncommitted at this record. This chat did not stage or commit files.
SHA-256 values of the source copied into the isolated candidate:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/infrastructure/sqlite/database.py` | `44801432642A4102438186FE86031CE8069672202110BDA60D7510A0125ACABE` |
| `backend/src/devflow/infrastructure/sqlite/artifacts.py` | `81267AE20EAC15FABCA6EFE610B47D4C347F238CB8F0F3B996CE9EFA6D5F8E68` |
| `backend/src/devflow/infrastructure/sqlite/tool_metadata.py` | `5C75233F8E129F127FE73A7F57A1C60073A94C712894D11E1A66B4A163350946` |
| `backend/src/devflow/infrastructure/artifacts/catalog.py` | `572DF1D3F247CF66E8CB7509876D8708D0515AE5C35402E97221FDB8F57F302A` |
| `backend/src/devflow/runtime/native_catalog.py` | `7C4EAB736790909BAD0620A66E7E91501D27D37CACDA7C291AD2EE2F918EEF26` |
| `backend/src/devflow/runtime/desktop_agent.py` | `A7527F0BADF5AC94B01D2F13313AF119EA03926660FAC0DF7A12AC6BFA90659D` |
| `backend/src/devflow/runtime/desktop_readonly.py` | `396956349D17A77803B027D077EFE7B7F5B3A3B27AF955D6782485A3C099DDDF` |
| `tests/storage/test_read_session.py` | `27580974ABEEFC811698E0F3EB5C67B5D9AF2B625C49009DB02E20387FA335FC` |
| `tests/storage/test_catalog_read_session.py` | `42D96CDA202D5594D3FF1A73250EE88479829319F4A2608FF5122EDCD08B4260` |
| `tests/runtime/test_catalog_startup.py` | `41B05357E2CF810DEEF944CCF266D57CF91553F86580EE602D0E7247DE947B6E` |
| `tests/integration/test_combined_catalog_startup.py` | `FBA453A6D552DD64C395816D915008D1C3CF17DFE5A357EEF4315B7EE73ECF7F` |

## Follow-Up: Packaged Python Compilation

The user requested continued repairs after the relocated installation failure.
The first candidate and its failed installed result above are retained.

The private runtime originally had no precompiled Python files: interpreter
staging excludes `__pycache__`, and `uv pip install` does not compile bytecode
by default. The production launcher deliberately disables writing bytecode,
so every new process parsed and compiled its Python modules again. A cProfile
run of bootstrap/desktop imports from the private runtime recorded 2,354
`open_code` calls taking 7.486s and 4,791 `compile` calls taking 4.217s inside a
24.605s profiled import. Full registry schema checks also took 7.491s in that
instrumented run; these checks remain unchanged. Profiler overhead and warm
filesystem reads preclude interpreting these as exact startup time savings.

The build now runs Python's standard `compileall` after dependency and wheel
installation, using `checked-hash` invalidation and relative code filenames.
Source files remain in the distribution, and Python verifies the source hash
before using cached bytecode. No application validation result or business
fact is cached. The launcher still disables runtime writes, and package
inventory/digest verification covers the generated bytecode as ordinary files.
Compilation failure aborts staging before its existing publication step.

Only `desktop/scripts/stage-backend.mjs`, its new `compile-backend.mjs` helper,
and a focused build test changed in this follow-up. Neither the original CLI,
Electron launch path, startup timeout nor contract validators changed.

Follow-up verification:

- `node --test tests/compile-backend.test.mjs`: two passed, no skips. Tests
  verify checked-hash headers, source hashes, relative filenames, Unicode/space
  relocation, actual cache use without source recompilation, unchanged files
  during `-B` imports, stale cache rejection after a same-length source change
  with its original modification time restored, and build failure for invalid
  Python source. The strengthened final run passed in 0.928s.
- `node --test tests/windows-package-verifier.test.mjs`: six passed, no skips.
- `node --check` for the new helper/test and scoped `git diff --check`: passed.
- Original offline backend staging completed in `.local/a12-bytecode-source`.
  All 690 standard-library and 3,425 application/dependency `.py` files have
  checked-hash bytecode with hashes matching the current source bytes.

The second isolated source is the same fixed `d884d96` archive plus the first
candidate's 11 source/test files and these three build/test files. It also
contains dependency junctions and must not be recursively removed through them.
No existing package was replaced. The wheel hash is
`366b57b000ebc53b200013904925728959cbc60b4b2563a13e02759c6ad54bb5`;
Python and dependency-lock hashes are unchanged from the first candidate.

| Additional File | SHA-256 |
| --- | --- |
| `desktop/scripts/compile-backend.mjs` | `E2F4FA660FF3398BA61A88A366C212E8C073612461264125D79DAD7CAB1910AF` |
| `desktop/scripts/stage-backend.mjs` | `5A0C1712358BC60FCF15E8600DA974F55A65AA656BD9208C31BA759833319385` |
| `desktop/tests/compile-backend.test.mjs` | `907B42AFEFB85725F9346EE312B8811057CD7DEE04967EF03532A33E295671EF` |

The original `node scripts/package-windows.mjs` completed with exit 0, including
renderer, main/preload, contract and complete payload verification. The second
unsigned candidate contains 11,220 payload files:

```text
.local/a12-bytecode-source/desktop/release/DevFlow-0.1.0-1a0df52c79b8-win32-x64
payload_sha256=1a0df52c79b82951b16cd16e4b10ceeed3b837ad870517e81771e40b9ea569e0
```

The unchanged installed-consumer command ran once against this candidate, from
`.local/a12-bytecode-source/desktop`:

```powershell
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
node tests/packaged-application.electron.mjs D:/Desktop/python_learn/DevFlow/.local/a12-bytecode-source/desktop/release/DevFlow-0.1.0-1a0df52c79b8-win32-x64
```

Result: exit 0. The test reported all 11 checks passed:

```text
manifest_hashes, asar_allowlist, relocated_unicode_space_path, packaged_mode,
private_runtime, environment_isolation, loaded_renderer_assets, single_instance,
managed_exit, same_profile_restart, unchanged_installation
```

The package launched from a new Chinese/space path and fresh profile using its
own executable and private Python, then restarted the same profile after
managed exit. Both launches retained the production 20-second startup gate.
The test does not report exact Listening durations, so no new timing is claimed.
The complete relocated installation retained the expected payload hash after
both launches. Its original processes exited and temporary test files were
removed by the test's existing cleanup. No live provider call or user credential
access occurred.

All 14 source/test files were hash-compared with the second isolated candidate
and match the values recorded above. Scoped `git diff --check` passed. All build
and test commands completed; this chat did not stage, commit, publish, or message
another chat. The A-BUG-012 repair and its required installed startup evidence
are ready for reporter review. The reporter-owned intake remains unchanged;
this does not close C-BUG-006's separate source-question workflow.
