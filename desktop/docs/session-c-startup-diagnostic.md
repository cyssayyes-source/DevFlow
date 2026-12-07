# C115: Packaged Backend Startup Samples

Date: 2026-12-08 (Asia/Shanghai). Status: bounded diagnosis completed;
C-BUG-006 remains open. No production source, timeout or package was changed.

## Reproduction

`tests/backend-startup-diagnostic.mjs` verifies an immutable Windows package
before and after use, runs its own private Python/application against a fresh
test data directory and performs the original v2 fd3/HMAC handshake. It requires
the released logical read-only capabilities and preserves the 20-second
Listening limit. Successful readiness is followed by original safe shutdown
and child exit verification. Only a pre-Listening launch may be terminated on
timeout; the test does not force-terminate an established owner.

The test-owned Python entry samples the main thread every nominal 100ms, with
at most 600 samples and 32 frames per sample. Each sample contains only relative
module paths, function names, source lines, wall time and process CPU time.
It never captures local variables, model bodies, environment secrets or tokens.
Reports are bounded and periodically published to the retained test directory,
including when a startup timeout prevents orderly Python teardown.

```powershell
node tests/backend-startup-diagnostic.mjs D:/Desktop/python_learn/DevFlow/.local/c111-source/desktop/release/DevFlow-0.1.0-dadca8660b9c-win32-x64
```

Working directory: `.local/c115-staged-source/desktop`.
Diagnostic source tree: `d48119574eeba43066dd0da9a3e0c6080f08e32e`.
Compiled desktop dependencies were reused from verified C114 only after checking
the original `desktop/src`, scripts and package files were identical. Node
syntax and Python AST checks passed. This round has no product build or new
application UI, so the existing product matrices were not repeated.

## Observed Result

The one instrumented run passed the handshake and shutdown assertions:

| Measurement | Observed |
| --- | --- |
| Package payload | `dadca8660b9cd8fd16d8141e5c0c7ba4e827c1e7a9ed48273f50aa018252d018` |
| Listening, measured by Node from spawn | 17.034s |
| Python diagnostic duration | 16.968s |
| Process CPU time, including sampling overhead | 14.984s |
| Samples | 145 |
| Safe shutdown / original exit | true / code 0 |
| Stderr bytes | 0 |
| Complete installation inventory and hashes | Unchanged before/after |

The top observed frames were:

| Frame | Samples |
| --- | --- |
| `devflow/infrastructure/sqlite/database.py:_connect` | 44 |
| Python import machinery `_path_stat` | 40 |
| `rfc3987.py:match`, through jsonschema URI-reference checking | 22 |
| Python import machinery `get_data` | 6 |
| `database.py:_initialize` | 4 |

Of the 44 `_connect` samples, 41 stopped at the installed line 100,
`connection.execute("PRAGMA synchronous = FULL")`; three stopped at the
`sqlite3.connect` call. Thirty-nine of those stacks include
`prepare_desktop_readonly`, and four include `compose_desktop_execution`.
Repeated routes include `NativeReadCatalog.install` through schema publication,
`ToolMetadataStore.prepare_registration/read_artifact`, and catalog artifact
publication/read verification opening their own snapshots. This makes the
read-only directory setup and nested metadata/artifact reads concrete repair
investigation targets. It does not establish that FULL itself is unnecessary or
authorize weakening durability, identity/digest checks or source freshness.

The URI samples traverse `jsonschema._format.is_uri_reference` and nested schema
validation. Their sampled stacks hit the 32-frame limit before the outer caller;
no exact count of validation calls or caller attribution is claimed. Likewise,
sampling import-path functions does not distinguish filesystem/antivirus work
from Python import overhead. Sample counts are not exact elapsed-time shares.
The high process CPU total means this particular run cannot be explained solely
as the child waiting to be scheduled, but it does not exclude host contention.

## Evidence And Repair Boundary

Raw files are retained at
`C:/Users/24586/AppData/Local/Temp/devflow-startup-profile-IpkZNp`:

```text
startup-profile.json SHA256 b4e17a8bfc5c9aeeaf25352cdd9e5c2aa5667f47e03e09c5bb185aa0e7ca5385
result.json          SHA256 3d762d53d98d9ed881dc9c205891c98b64ffd9fed1e479be59cae97a7e18f0b7
```

This diagnostic uses the real packaged Python/backend and original protocol,
but a test-owned sampling entry instead of the relocated Electron launcher.
It also verifies all package files before launch, warming filesystem reads.
It is not cold-start/installed Electron acceptance and does not repair or
supersede the C110/C111/C113 failures. The sampler can perturb performance.
No identical application acceptance run was retried merely to obtain a pass.

C-BUG-006 remains a shared backend startup problem with no assigned repair
writer. Any proposed read reuse or narrower startup validation must retain
transaction ownership, committed source identity/hash/freshness, catalog
availability and persistent operator disable/revoke behavior. Do not remove
FULL, broaden caching or extend the 20-second gate on the strength of samples.
After a concrete repair, revalidate the original source question and relocated
installed consumers, preserving all earlier failures. A95 combined-mode
A-BUG-012 remains a separate case until a common cause is demonstrated.

The command and original child exited; no model request, credential access,
paid call, direct bugfix message, distribution replacement or recursive cleanup
occurred. The overall C goal and installed lifecycle/G3/G4/G5 remain open.
