# Worktree Cleanup, 2026-12-09

User requested removal of residual worktrees and integration of outstanding
completed work. Inventory started with 46 registered checkouts including main.
Removed 42 inactive historical checkouts; four remain for current work.
No new worktree was created, no branch history rewritten, and no push performed.

## Integration

- A112 `4eeb04c` was complete but not on main. Its eight paths had no dirty or
  staged overlap. Cherry-picked as `09c35d1`; all eight resulting blobs match
  the tested source commit exactly. A112's reusable directory remains intact.
- Final main integration check: `tests.storage.test_compaction_fallback_migration`
  plus `tests.integration.test_architecture`: 9 passed / 7.411s, no skips.
- Initial command mistakenly named `tests.architecture.test_boundaries`:
  five migration cases passed, but the nonexistent module caused one import
  error. Corrected the command, not production code, and reran both suites.
- A109/A110/A111, A2 loop-only and B147-B153/B154 integration commits have
  equivalent patches already on main (`git cherry`). No duplicate replay.
- B154's first graph commit predates its integration commit. The final version
  retains the subsequent replan repair, adds integration evidence, and removes
  an unused test import. Its graph implementation is already integrated.
- A2 observation/text-write commits are represented by `e0567c5` / `dd229e3`.
  Their new implementation matches the integrated version; the observation
  migration fixture was subsequently bounded to its original migration window.
- Historical dirty B files match main or exact main-history blobs. The older
  A107/A108 test variants are superseded by main's stronger receipt tests and
  explicit adoption-test timeout; their coordinator and logical-step additions
  are already present in the integrated code. Old repair/telemetry copies are
  likewise superseded; the current uncommitted telemetry probe is retained in
  main. None were used to overwrite newer shared files.

## Preserved Evidence

Local archives are in `.local/worktree-cleanup/`, deliberately outside commits.
Each removed checkout has a ZIP containing original audit metadata, binary
HEAD/staged/unstaged patches and changed/untracked files. Non-cache ignored
files are also preserved. CRC and SHA-256 were verified, then source hashes,
HEAD/status and process references were rechecked before removal.

42 ZIPs total 1,225,268 bytes and preserve 3,163,921 bytes of file content plus
patches/metadata. Original heads remain reachable through existing branches and
`refs/archive/worktree-cleanup-20261209/<directory-name>`, including detached
heads. Branches were not deleted. Generated caches/dependencies accounted for
2,764,367,873 removed bytes; this is not a total disk-free measurement.

`audit.json` records all original paths and per-file main/history comparisons;
each `*.verified.json` contains archive and source hashes. No credentials were
printed or added to Git. Shared main dirty files were neither staged nor reset.

Windows initially reported permission denied after unregistering/removing the
contents of B114. Verified that its directory was empty and unregistered, then
removed the empty directory with native PowerShell. No live process was
terminated. After removal, 41 verified empty outer directories were also
removed by literal path without recursion; B72's nonempty outer container was
retained separately from its removed checkout.

## Retained Checkouts

| Directory | Reason |
| --- | --- |
| `D:/Desktop/python_learn/DevFlow` | Shared main and active A/C/L work |
| `C:/Users/24586/.codex/worktrees/a112-compaction-rejection/DevFlow` | A1's current reusable checkout, now integrated |
| `C:/Users/24586/.codex/worktrees/b155-fallback-approvals/DevFlow` | B's single reusable checkout; unfinished B158 consumer |
| `C:/Users/24586/.codex/worktrees/conversation-runtime/DevFlow` | Current isolated application build/validation checkout |

B158's running semantic consumer was allowed to finish before cleanup ended.
It reached formal success but failed its test assertion: observation tools are
stored with operation `observe`, not names `build_index`/`semantic_search`.
Result: one failure / 611.793s; original cleanup completed. This is not recorded
as passed or merged. The sole unfinished test remains in the retained B tree
for correction and subsequent verification; no new long test was started during
the cleanup request.

Future rounds reuse these directories. Historical validation references in
earlier evidence documents refer to removed checkouts; their commits, archived
changes and recorded results remain available.
