# R0 Candidate Convergence

2026-12-09. Writer: this delivery chat. Execution queue: [delivery reset](delivery-reset-plan.md).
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

Pending: full wheel/desktop inventory, installed-module identity, ordinary profile/catalog/graph
freeze and old-configuration classification. No stage is declared passed by this initial record.
R1a retains the original 20-second ready gate.
