# Local Artifact Cleanup Audit

2026-12-09, initial inventory at main `3bad8cc`. The initial audit was read-only;
the later authorized cleanup is recorded under Execution below.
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

The initial audit did not read API keys, change dependencies, stop application processes,
modify a database, delete a snapshot, or rewrite any existing evidence.

## Execution

The user authorized the proposed cleanup and separately confirmed that they had
already deleted the Langfuse directories. Those deletions are not included in
the cleanup total, and no Langfuse environment or report was restored.

Completed 2026-12-09 at 16:33:46 +08:00. The final cleanup command exited 0:

```powershell
& ./.local/local-cleanup-20261209/cleanup.ps1 -Execute
```

| Measurement | Result |
| --- | ---: |
| `.local` before this execution | 5,452,369,669 bytes (5.08 GiB) |
| Deleted files | 108,626 across 34 directories |
| Deleted file-length sum | 2,699,814,600 bytes (2.51 GiB) |
| `.local` after this execution | 2,763,854,123 bytes (2.57 GiB) |
| Retained files verified by SHA256 before and after deletion | 25,514 |

The before/after difference includes evidence files added during execution;
the removed total is the sum of the verified deletion targets. These are
logical file sizes, not a claim about physically reclaimed filesystem blocks.

Deleted only the eleven root `mypy-*` caches, A12's `.mypy_cache`, C97 builder's
independent `node_modules`, the two superseded A12-startup/C95 release packages,
and the five named snapshots' generated `application`, `python`, `dist` and
existing `build` directories. All 34 planned targets were absent afterwards.

Preserved all three release baselines listed above, the snapshot sources,
source tar/zip archives, original wheels and runtime metadata, screenshots,
diagnostic evidence and the worktree cleanup archive. Snapshot junctions were
not traversed; the shared `.venv` and `desktop/node_modules`, active desktop
runtime and user databases were outside the deletion targets. The retained
files existed after deletion and their hashes matched the pre-deletion record.

Local evidence remains under `.local/local-cleanup-20261209/`:

- `plan.json`, `deleted.json` and `result.json`: exact paths, byte counts and
  completion result.
- `preserved.json`: 25,514 retained file paths, lengths and SHA256 hashes.
- `a12-startup-source/` and `c95-source/`: original package manifests, full
  `files.csv` inventories and `unlisted-files.json`. The inventories cover
  7,106 and 7,079 files respectively. A12 had no unlisted files; C95 had 21.
- `absent-before-cleanup.json`: records the already-absent `langfuse-target`.
- `cleanup.ps1`: fixed allowlist, absolute-path/ancestor/descendant reparse
  checks, process-reference checks and per-target file-count/byte rechecks.

SHA256 of the execution records:

```text
cleanup.ps1   ad4a5d45d22f2e471e76f9c3f119fc84beab5ad095cd6c15e05e6ab52abce12f
plan.json     8d05891f6bb4bf0ad072b5f9f745c7aec8babb318318a2092839c464f205487e
deleted.json  347d81c6b79281a21a7e40d613255d3f9137b3a4fea4c9e6639173f8dac4f353
preserved.json ee35ac3e08796f9c8f4ef0eeef089f58479e093e25e0029158147fd06d83af06
```

Execution history: the first slow preflight was stopped before deletion; a
subsequent process disappeared during evidence collection, with all 34 targets
still present. The final run used direct .NET directory enumeration and SHA256
streams, retained explicit empty-array JSON evidence, and completed both
deletion and verification. One read-only inventory summary initially had a
PowerShell pipeline syntax error; its corrected command verified both package
inventories. No application tests were needed because production code was not
changed. Other chats' uncommitted changes were left untouched.
