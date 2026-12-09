# R0 Candidate Convergence

2026-12-09. R0 complete with a reproduced startup defect; R1a is not passed.
Writer: this delivery chat. Execution queue: [delivery reset](delivery-reset-plan.md).
Other engineering chats remain paused. No push, publication or paid model request is authorized by this record.

## Work Package

User result: preserve existing work, then build one committed source candidate with a complete identity manifest.
The user explicitly selected a WIP commit followed by development in the original worktree.
Original root: `D:/Desktop/python_learn/DevFlow`; initial HEAD: `82511dcfe84a2d11e4bb2d28cd96b13844333ef3`.
WIP checkpoint: `3b58237`. This checkpoint is preservation, not product acceptance.

The [file inventory](evidence/delivery-r0-worktree.json) records all 97 changed source/test/document files,
their original byte hashes, base blobs, changed hunk locations, dependency groups, provenance limits,
existing evidence and disposition. Individual authors are not inferred from file ownership.
All listed files were explicitly staged and their bytes checked against that inventory before the checkpoint.
Runtime output, `.local`, credentials and the old runtime backup were excluded and remain local.
Two historical task documents retain pre-existing blank lines at EOF; no source was reformatted to make the snapshot.

The temporary `codex/delivery-r0` worktree contained only nine exact copies now saved in the checkpoint.
Its attachment was removed. Automatic approval rejected forced directory removal with only `blocked by policy`;
the unused directory remains at `C:/Users/24586/.codex/worktrees/delivery-r0/DevFlow`.
It is not the execution or build root. Its `.venv` is a junction and must not be recursively followed.

## Source Disposition

| Group | Treatment |
| --- | --- |
| Startup | Reuse existing bootstrap read scope, leased catalog write scope and connection/cursor guards. |
| Models | Preserve owned measurement and cleanup fixes with their historical evidence; validate the product path in R1b. |
| Desktop | Preserve readiness UI and existing first-stage conversation UI. Legacy dialog code has no production main caller; direct Send remains selected. |
| Telemetry | Preserve SDK fixes and evidence; default disabled, remote target work remains frozen. |
| Compaction | Preserve verifier/design work; no new wiring, no default compaction and no state13 expansion. |
| Queue/history | Reset plan controls execution; historical task documents do not resume old assignments. |

Exact new source ownership for R0: `tests/runtime/test_catalog_startup.py` and this record/evidence.
The existing startup code is consumed without another rewrite. Build artifacts are generated separately from source.

## Frozen Configuration

Source/build candidate: `77d2e7d90638a71a9974792ba4b3be7ce5c9cadc`;
tree: `3df175f884443ad88b96faf06c794ed161bca5fc`.
Normal main selects `--desktop-logical-tools-agent`, policy `desktop-agent-logical-v1`,
graph `devflow-run-graph-loop-only-v1`, state schema 7, combined catalog 5 with the existing 11 tools.
Business schema is 49. Compaction and telemetry are disabled. Historical profiles retain their recorded graph.
The identity fixture uses an explicit `.invalid` endpoint and an unbound credential reference;
it registers a profile through the existing service without creating any Run, model attempt, tool call or claim.
This proves a supported ordinary configuration shape, not real Provider authorization or model quality.

| Existing configuration | Supported handling / remaining acceptance |
| --- | --- |
| Same exact profile/catalog/instructions and valid migration history | Load original immutable profile; apply only existing checksum-verified forward migrations. |
| Intentional model/Provider/preset/catalog change | Explicit registration with expected config version and idempotency key creates a new version. Preserve historical profile, Run and ToolRefs. |
| A different supported execution mode | Preserve its records; registry selects only the explicit current mode, never silently converts it. |
| Disabled/revoked tool or revoked configuration | Preserve operator decision; do not re-enable during startup. Explicit refusal remains required. |
| Same published version with different implementation bytes, corrupt/newer DB or invalid profile head | Reject. No clearing data, rewriting digests or bypassing source verification. |

`desktop_profiles.py::snapshot` still refuses an outdated current preset with
`DESKTOP_PROFILE_PRESET_CHANGED`; a maintenance-script update is not a normal desktop upgrade result.
The old-configuration-copy desktop path and actionable recovery presentation remain R1a exits.

P04 is frozen for the future controlled R2 refusal case: max_loops=3; planner proposes the fixed
single-file plan, actor reads the file, actor proposes one patch, user sends `deny` with the original
approval revision/version. Original tool-cycle consumes the persisted decision and records `denied`,
then reaches the ordinary loop limit. Expected Run status is `failed`, reason `MODEL_LOOP_LIMIT_REACHED`;
approval and tool status are `denied`, with no patch authorization, file write, successful validation or
successful repair claim. Duplicate denial reuses its receipt. No further model decision or approval is
allowed by this script. This is an exact future fixture expectation derived from the existing graph,
not current P04 acceptance; R2 must verify it before using the result.

## Verification And Exit

Initial isolated-source startup/storage run: 70 tests in 55.659s, 69 passed.
The sole failure asserted five combined tools, while the committed catalog already defines eight.
R0 changes that stale assertion to the exact existing eight names, retaining the original connection bound.
The five new write-session cases and actual named-tool composition/connection-close case passed.
That run is source evidence, not packaged desktop readiness.

Corrected catalog tests: 2 passed in 7.063s; combined preparation 4.449s / 3 read connections,
readonly preparation 1.035s / 3 read connections. These timings are not application startup times.
Current `contracts.check --base-ref 82511dc`: 42 schemas, 18 baselines, 236 tests passed in 7.954s.
`npm run build:desktop` passed, including generated-contract checks.
Generation/native-dialog, bytecode and package-verifier tests: 34 passed, no skips, 2.197s.
Strict nonincremental mypy for `database.py` passed.
The startup browser test passed at 1440x1000 and 390x844, including nonblank/changing canvas,
readiness/failure/reconciliation, lazy loading and cleanup. Its screenshot was inspected.

Installed identity probe: 101 distributions, 6,216 Python/extension module files, 477 wheel payload files
matched byte-for-byte. It used only the newly staged private Python and application, never the source
PYTHONPATH. The isolated registry reopened its exact profile and all four execution table counts were zero.

Full Windows package built from the committed candidate using the existing staging and packaging scripts.
The 190 installed frontend build dependencies match their locked versions; no required dependency is missing.
Python 3.13.9, Node 24.22.1, uv 0.12.12 and Electron 45.6.1 were used.

| Identity | Value |
| --- | --- |
| Wheel SHA-256 | `93013045a520f027984563b7aafc9cae135eb4db16aa3364dab7df88a2484803` |
| Desktop payload SHA-256 | `590dad26b8041ef5be5fd7c1eb0a4e63894f0046bee84aa06bf65751565ddc37` |
| Python executable SHA-256 | `7679e53fa969789309e81fdad0d52b8cda5f83c9abf7cb31a3c58bf24b31e264` |
| uv.lock SHA-256 | `59a6346e752af8e52c49b7fc6939f1669caff154333063f24cea2323712ef973` |
| npm lock SHA-256 | `d549e5bb6c559d83a975c05ccda79e36daa8bcca97b595e87ba5da0bb810ac40` |
| Candidate manifest SHA-256 | `6c96d1e7ee2aba9d479827f7876f481e0ec2cf990013ff2fc5beb3b8cf38f034` |

The [complete candidate manifest](../../.local/delivery-r0/candidate-manifest.json) binds Git SHA/tree,
locks, wheel, all installed distributions/modules, frontend files, schema, catalog, ToolRefs,
profile, graph/state version and startup mode. Its linked package manifest covers all 20,846 payload files.
The installed-module inventory is [installed-identity.json](../../.local/delivery-r0/installed-probe/installed-identity.json).
All 477 wheel payload files match committed source with only explicit CRLF-to-LF comparison;
the wheel, installed application and packaged application bytes match exactly. All frontend dist files
match their ASAR copies. Full package identity was reverified after the failed Electron test.
Bit-for-bit rebuild reproducibility across ZIP timestamps/platform line endings is not claimed.

Artifact directory: `desktop/release/DevFlow-0.1.0-590dad26b804-win32-x64` (unsigned application-directory package).
The development backend was rebuilt in full; its prior complete runtime remains in
`desktop/.backend-backup-r0-77d2e7d`. No module overlay, user-data replacement or installer update occurred.

One actual `node tests/packaged-application.electron.mjs <package-directory>` invocation failed at the
first relocated Electron startup: original 20-second gate, `BACKEND_STARTUP_TIMEOUT`, backend SIGTERM,
runtime safety unverified. The command took 91.866s including verification, copy and cleanup; this is
not the backend ready duration. No restart, Send, credential lookup or model request was reached.
Test-owned processes ended. Failure log: [packaged-startup.log](../../.local/delivery-r0/packaged-startup.log).
The identity collector initially used POSIX paths for the Windows ASAR API; correcting the collector
to native paths passed without changing or rebuilding the package. No frontend asset was missing.

R0 exit: one committed source candidate, one complete wheel/desktop build, matching installed identities
and disposition for all in-progress source changes. All 97 original file hashes still match the intake.
Raw runtime outputs stay local; only the intake and this delivery record enter source control.
Next bounded package is R1a: attribute startup costs on this exact candidate and make first startup,
retained-data restart and an old-configuration-copy launch pass the unchanged 20-second ready gate.
Do not repeat unchanged full builds, resume frozen enhancement queues or infer a successful product
from the passing component/build checks. No paid model request, remote telemetry request or push occurred.
