# Task For /root/continuation_sources

Implement a narrow A-owned immutable native catalog version increment after C
89e3268/8b67ed5 source changes. You own only runtime/native_catalog.py,
runtime/native_patch_catalog.py, runtime/native_process_catalog.py and a new
tests/runtime/test_native_catalog_upgrade.py. Do not commit or edit shared
progress/config. Root handles review and commit. Preserve all other changes.

Current affected definitions: native.list_files/read_file/search_text @4 -> @5,
native.apply_patch @2 -> @3, native.execute_process @1 -> @2. All matching catalog
versions and handler keys must follow these versions. Frozen six-tool wire v1
is unchanged. C's source digest changes cause installing same version into an
existing DB to reject; never overwrite old definitions or enable new ones.

Inspect existing installers and tests first. Add upgrade tests that install the
previous version with a distinct implementation digest using trusted package
resource fixtures (no actual runtime downgrade), explicitly enable an old tool,
then install the new version. Assert old immutable definitions/references,
availability and audit rows remain; new refs/catalogs resolve and are disabled;
reinstall is exact/idempotent. Cover each of the three catalogs. Existing result
reads remain historical, and a new binding must not accept the old ToolRef.
Keep test boundary honest: this is catalog migration, not process/workspace
replay. Do not expand process validation dependency rules in this increment.

Run focused new and existing catalog tests plus normal-import strict mypy for
three modules. Record results/findings in this task file. No public capability
or package distribution changes. If a message arrives empty, read this file.

## Implementation And Verification

The read, patch and process installers now produce versions 5, 3 and 2.
The process handler key is derived from `_VERSION`, matching the existing read
and patch convention. Public six-tool wire validation remains at version 1.

Added `tests/runtime/test_native_catalog_upgrade.py`. Each of its three cases
installs a prior-version catalog using distinct, fixed package-resource bytes
without importing or executing those prior fixture bytes. It explicitly enables
one prior tool, upgrades using current package resources, and compares every old
definition/reference, availability and audit row. Both old and new manifests
still resolve exactly; new definitions are disabled. A new production Gateway
binding rejects each old reference before Run configuration or execution. Exact
reinstall after reopening the DB creates no catalog artifacts, audit rows or
blobs. Attempting to reuse the old version with current implementation bytes
still fails with the immutable-definition conflict. No process/workspace replay
or historical tool-result execution is claimed by this catalog-only fixture.

Verification on 2026-12-06:

- All three new upgrade cases passed in 20.810 seconds, without skips.
- Normal-import `mypy --no-incremental` passed for the three production modules.
- Existing `test_native_catalog`, `test_native_patch_catalog` and `test_processes`
  ran 13 cases in 43.974 seconds: ten passed, two expected-version assertions
  still encode read 4 / patch 2, and one existing migration fixture failed because
  it runs the current scheduler against a migration-18 database without the
  later `active_time_runs` table. These existing files are outside this task's
  ownership. The installed-patch real approval/write case passed. Root must
  update the two assertions and assess the historical migration fixture before
  declaring the broader regression command green.

No commits, availability changes outside test-owned databases, public capability
changes, dependency changes or distribution changes were made.

Root follow-up: you may also update only the two hardcoded expected version
assertions in test_native_catalog.py and test_native_patch_catalog.py. Root is
adding capture-idle methods to runtime/tools.py/models.py/dispatch.py; this
changes the readonly/process source digest in this same increment. Your new
version generation must use the final tree. Do not edit those owner modules.
