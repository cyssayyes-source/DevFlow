# Local Artifact Cleanup Audit

2026-12-09, main `3bad8cc`. Read-only inventory; no files were deleted.
Sizes below are file-length sums, not filesystem allocation or guaranteed
physical space recovery. Directory junction targets are excluded from the total.

`.local` contains 196,658 files totaling 5,571,842,034 bytes (5.19 GiB).
The five largest snapshots total 3,597,822,130 bytes (3.35 GiB).
No Git worktree is rooted in `.local`. Observed DevFlow processes use the main
desktop runtime or the retained A113 worktree, not these archived packages.
Recheck processes immediately before any later deletion.

## Priority Candidates

| Paths under `.local` | Bytes | Recommended action |
| --- | ---: | --- |
| Eleven `mypy-*` directories | 815,490,665 | Remove disposable type-check caches. |
| `a12-startup-source/.mypy_cache` | 119,206,609 | Remove disposable type-check cache. |
| Five snapshots' `desktop/.backend-runtime` | 561,613,963 | Keep small `build.json`, `requirements.txt` and original wheels; remove rebuildable `application`/`python` staging copies. Matching `build.json` exists in each packaged runtime; this is not a full file-by-file equality claim. |
| `c97-builder/node_modules` | approximately 74,585,369 | Remove the independent installer-research dependencies; retain `package.json` and lockfile. |
| Five snapshots' `desktop/dist` and `build` | approximately 23,945,805 | Rebuildable output; preserve source archives and scripts. |
| `a12-startup-source/desktop/release` | 554,639,007 | Older failed startup candidate, superseded by the passing bytecode candidate. Preserve package identity and failure/diagnostic evidence first. |
| `c95-source/desktop/release` | 554,550,183 | Older failed package, superseded by C97. Preserve its manifest, extra-bytecode file inventory and screenshots first. This is a historical failure specimen, not an identical copy of C97. |

These categories total approximately **2.52 GiB** before retaining the small
metadata and wheel files. This is a proposed cleanup scope, not a deletion log.

Five snapshots in this table:

- `a12-startup-source`
- `a12-bytecode-source`
- `c111-source`
- `c95-source`
- `c97-staged-source`

## Keep For Now

- `c111-source/desktop/release`: exact `dadca8660b9c...` installed reproducer
  for still-open C-BUG-006. The intake and diagnostic commands reference it.
- `a12-bytecode-source/desktop/release`: passing startup-repair baseline;
  relocated installation completed 11 checks with the original 20-second gate.
- `c97-staged-source/desktop/release`: last fully verified metadata portable
  baseline in C's evidence. Its role differs from the A12 candidate.
- `.local/worktree-cleanup`: approximately 1.3 MB of original dirty patches,
  verification records and archived worktree material. Do not discard it as cache.
- `output`, screenshots, diagnostic JSON/logs, patch files and test profile
  databases. C95's two screenshots are only 162 KB; C111's failure screenshot
  is only 42 KB.
- Root source archives, staging/commit scripts, stage JSON and Git index files
  until their exact source overlays have been reconciled. Root archives total
  398,759,156 bytes; some snapshots include candidate overlays, not just a commit.
- `bugfix-acceptance-source`: preserve its source and evidence until the older
  reproduction and final committed candidate have been compared. Its cached
  build data can be considered separately.
- `langfuse-target`: original target reports, not disposable dependencies.

Two additional independent Python environments total 122,252,823 bytes
(116.59 MiB): `langfuse-runtime-consumer` and `langfuse-sdk-audit`. They are
rebuildable, but L still has active uncommitted work; confirm it no longer needs
these interpreters before removing them. They are outside the 2.52 GiB estimate.

## Link Safety

The five snapshots contain `.venv` and `desktop/node_modules` junctions pointing
to the main repository's dependencies. A junction is not another dependency
copy. Never traverse it during cleanup, and never delete its resolved target.
For whole-snapshot removal, first inventory and unlink the junction itself,
then recursively remove only the verified snapshot directory. Prefer the
explicit output subdirectories above, which leave sources and evidence intact.

## Evidence

- [Startup repair and both installation candidates](bugfix-a12-startup.md)
- [C95 failure and C97 package verification](../../desktop/docs/session-c-package-integrity.md)
- [C111 installed failure](../../desktop/docs/session-c-installed-logical-send.md)
- [C-BUG-006 status and exact reproduction](bug-list-b-c.md)
- [Acceptance-replay isolated source](bugfix-acceptance-replay.md)

The audit did not read API keys, change dependencies, stop application processes,
modify a database, delete a snapshot, or rewrite any existing evidence.
