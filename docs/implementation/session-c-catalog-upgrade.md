# Native catalog source-change audit

Date: 2026-12-06 (Asia/Shanghai). C round 46, requested by A after C's
89e3268 and 8b67ed5. This is a read-only production-code review and temporary
database experiment. No catalog version, definition, schema or capability was
published, and no installed application database was opened.

## Exact affected identities

| Tool ID and current version | Catalog ID and version | Changed digest inputs |
| --- | --- | --- |
| `native.list_files@4` | `devflow_native_readonly@4` | Round 45 `tools/readonly.py`, `infrastructure/workspace/windows.py` |
| `native.read_file@4` | `devflow_native_readonly@4` | Same two sources |
| `native.search_text@4` | `devflow_native_readonly@4` | Same two sources |
| `native.apply_patch@2` | `devflow_native_patch@2` | Round 45 `infrastructure/workspace/windows.py` |
| `native.execute_process@1` | `devflow_native_process@1` | Round 44 `tools/process.py` |

These are five registered identities, not six. `git_observe` has a C adapter but
no installed native catalog producer in the current runtime. Its round-45 source
change must be included when that producer is first published.

A full ToolRef also contains `definition_digest` and `definition_ref`. The latter
contains database-specific catalog artifact IDs, which participate in the
definition digest. An upgrade must retain the exact stored ToolRefs; it cannot
reconstruct historical references from the ID/version or the hashes below.

The following are **implementation digests**, with unchanged catalog version
numbers. `b1dcade` is the immediate pre-round-44 baseline; `8b67ed5` includes
rounds 44 and 45. The intermediate `89e3268` changes only the process row.

| Identity | At `b1dcade` | At `8b67ed5` |
| --- | --- | --- |
| `native.list_files@4` | `0efa34c2ccd2cb7fae1bfd9f65bb66ac6ea7bb27a264f10dac03321765637be1` | `8e67ad9bc13c2cb1279ad44daa64a48722b0d046baee73a91dc331ddbeede4dc` |
| `native.read_file@4` | `50a7b22c33e9974e12ff3284d978361af84b76113b8d7ff0e14b606596a25ac1` | `15a2cc4bf4da889a93c5ea7efc870691559fbbc87b2ce4cb09ff09ada05c6b61` |
| `native.search_text@4` | `b53030874e02b57b617680df1cd1ae0d1f0718035664d504b693c1bbb758225e` | `6bd7024c3d06ada992fd575d610c5ea7b5c2087037e0016f6502687d0ea05f28` |
| `native.apply_patch@2` | `7aee4892ef3648328e37be79a2bcecd7577216bb165687abffbafe0d7b532692` | `1b18dadcd72c1295396069305d7c1d64b31ce7482021dfd51fb494ef461275bb` |
| `native.execute_process@1` | `25b98b7b70e3a1ebe295c4424e5e74f9ef4dc8e865e9563bdd18a156c1f921aa` | `226904abeaadba3ba565b352e47fc134ee3b92808a52688e6d2b732cd51a4075` |

The catalogs' source lists are explicit, not a transitive code attestation.
The process list does not contain `infrastructure/workspace/windows.py` or
`tools/{input_manifest,validation_environment,validation_evidence}.py`, although
ProcessJournal uses WindowsWorkspace and the optional validation producer uses
those collectors. Round 45 therefore does not independently change the process
digest. A must review this coverage when publishing the new process/validation
producer binding; these five hashes do not attest every imported implementation.

## Registration and version boundaries

- `runtime/native_catalog.py:72` hashes three sources and the operation/version;
  `:150` publishes definitions, versioned schema IDs and handler keys, then a
  three-tool manifest. Read catalog version 4 needs a new immutable version.
- `runtime/native_patch_catalog.py:45` hashes four sources; `:74` publishes the
  definition, versioned schemas/handler and single-tool manifest. Patch version
  2 likewise needs a new immutable version.
- `runtime/native_process_catalog.py:65` hashes four sources inline. Its
  `:73` handler key is literally `devflow_native_execute_process_v1`, unlike the
  other factories' version-derived keys. Review this registration point when
  changing `_VERSION`; do not blindly change the frozen six-tool wire protocol's
  version-1 argument validators or approval-display versions.
- `infrastructure/sqlite/tool_metadata.py:175` registers the exact definition
  in the caller's transaction. Same `(tool_id, version)` with another owner or
  definition digest raises StorageError. Exact reuse returns the stored ToolRef
  and does not enable it. New versions start disabled with independent audit.
- `tools/registry.py:34` validates persisted bytes and schemas; `:72` resolves
  only the fixed manifest member. `tools/executor.py:63` registers a handler by
  `(handler_key, implementation_digest)`, and `:70` requires that exact pair.
  Trusted composition must never label new code with an old digest to revive it.

Catalog installation publishes artifacts before the definition registration
transaction. A failed same-version installation can leave committed catalog
artifacts even while its definition/availability/audit rows remain unchanged.
Upgrade failure handling and later retention/GC must respect that distinction.

## Historical Run behavior

`RunService` stores the complete catalog, exact tool references and availability
revisions in the original configuration (`runtime/runs.py:183`, `:252`). New
catalogs do not rewrite those snapshots, old approvals, model exposure mappings
or already reserved requests.

`RunQueries.snapshot` reads persisted tool IDs/versions/results directly
(`runtime/queries.py:145`); it does not reinstall a catalog. The metadata reader
and a fresh ToolRegistry still resolve old definitions when their exact registered
artifacts remain. Thus old snapshots and definitions need not become unreadable
just because the active installation has a newer handler version.

`ReadOnlyToolGateway.result` verifies the original graph identity and reads the
durable result (`runtime/tools.py:336`). `ToolCycleService.execute_tool_once`
checks that result first (`runtime/tool_cycle.py:201`). A completed historical
call can therefore be read without new preflight, reservation or native I/O.
This is a code-path finding, not a new integrated old-build restart acceptance.

Unexecuted work is different: `runtime/tools.py:189` requires an exact current
binding; `runtime/processes.py:94` and `runtime/patches.py:115` compare the exact
ToolRef before preparation. Installing only new bindings cannot silently resume
old calls with new code. Existing started/unknown calls remain subject to original
owner, epoch, stop and reconciliation checks. Retaining readable definitions does
not supply an executable old implementation or authorize cross-owner recovery.

The desktop's current K6 queries return only a tool result artifact ID, without
its expected hash (`runtime/queries.py:162`); generic projection reads require
that hash. Detailed tool-log UI still needs a published producer binding. C did
not infer hashes, expose restricted raw data, or add an undocumented endpoint.

## Verification

A temporary Python experiment used the production catalog factories, SQLite
migrations, catalog metadata and LocalArtifactStore. Only each factory's
`importlib.resources.files` reader was substituted with bytes returned by
`git show <revision>:backend/src/devflow/<declared-source>` for `b1dcade`,
`89e3268`, and `8b67ed5`; none of those historical modules was executed or written
over the checkout. The catalogs and runtime registration files are unchanged
between these revisions, and the final source bytes matched the live files.

Each revision installed all five tools into its own temporary database. On the
pre-round-44 database, reinstallation with round-45 sources produced all three
expected `Tool version is already bound to a different definition` failures.
After each failure, a fresh ToolRegistry successfully registered/resolved the
original references and confirmed their original disabled state. All rows of
`tool_definitions`, `tool_definition_artifacts`, `tool_availability` and
`tool_availability_audit` were identical before/after. The rejected installations
added exactly three catalog artifacts, one before each first conflict.

The experiment passed without changing production files or reading user data.
Its temporary databases/artifacts were removed after all handles closed.
Existing registration regression command:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.runtime.test_native_catalog tests.runtime.test_native_patch_catalog tests.storage.test_tool_metadata -q
```

All 28 cases passed in 50.826 seconds without skips, including the actual
approved Windows patch/catalog integration. No command sessions remain running.

No installed runtime, distribution, public capability, G3 result or complete
upgrade acceptance follows from this audit. A owns publishing new versions and
their upgrade/recovery policy. C continues consuming stable interfaces when they
are published; A's lifecycle ingress and overall capture work remains in progress.

## Round 50: actual historical Run reads after the version upgrade

The stable 34c801f read @5 catalog now has a desktop consumer check using real
prior code, extending the Round 46 static read-path finding. The test archives
the tracked backend/contracts/tests/reference sources at
`b1dcadeb41a1311973d5367e4c2569dd027179c1` into a temporary directory. A separate
interpreter imports that historical native read catalog (asserted version 4 and
source path) and its actual Gateway fixture. It performs read/list/search over
test-owned Windows files with real reservations, artifacts and committed events.
Only the fixture's temporary-directory owner is substituted so the parent can
retain the resulting data after the historical interpreter and lease have exited.

The current interpreter then acquires the data lease and installs read @5 using
the current production catalog. It compares all rows of runs, run_configurations,
tool_calls, tool_observations, run_events, budget_accounts, workspace_claims and
artifacts before/after, plus every original artifact filename/hash. The old
definitions remain resolvable/enabled; every new definition starts disabled.
All three durable results remain readable through the current Gateway.result,
and raw result bytes match their recorded hashes. Native methods and workspace
inspection are forbidden during these reads. New preparation with each old
ToolRef is refused before execution by the current version's binding.

Fresh RunQueries/ObservationApi return the exact original snapshot and events.
The current desktop frozen codec validates these actual facts, retaining the
three tool_version=4 entries and their result references. An authenticated local
HTTP/SSE relay feeds that snapshot into the actual RunStore, which subscribes
from the original unchanged event cursor. The Run stays running/not_run, with
no fabricated terminal event or new tool call. The relay does not provide public
Run creation/control or detailed tool-content descriptors.

```powershell
cd desktop
npm run build:electron
node --test tests/catalog-history.test.mjs
```

Electron compilation and all four generated contract checks passed. Both new
consumer tests passed in 13.815 seconds without skips. An initial producer run
failed after historical execution and catalog installation because the test
treated RunService.configuration's dict as an object; the corrected access uses
its existing catalog key. No production change was necessary. The archived
sources, test repositories, database and artifacts were cleaned by the parent;
both interpreters, the HTTP server and the observation subscription exited.
Scoped whitespace checks passed.

This regression requires local Git history containing the pinned commit and the
existing Windows Python/desktop dependencies. It covers actual read-only tool
history, not historical patch/process execution, old-owner recovery, an installed
package upgrade/rollback, complete export/restore or fixed-build G3/G4 acceptance.
It does not infer a missing result-content hash or expose a raw artifact to UI.
