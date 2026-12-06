# Native Catalog Version Upgrade

C 89e3268 and 8b67ed5 changed process fact validation and parent-HANDLE workspace
traversal. A e7e8864 also changed the included Gateway implementation. Their
implementation bytes cannot replace already registered immutable definitions.

This release installs three new catalog versions, disabled by default:

| Catalog | Old | New | Exact tools |
| --- | --- | --- | --- |
| devflow_native_readonly | 4 | 5 | native.list_files, native.read_file, native.search_text |
| devflow_native_patch | 2 | 3 | native.apply_patch |
| devflow_native_process | 1 | 2 | native.execute_process |

Schema IDs, implementation digests, ToolRefs and catalog manifests use these
versions. The process handler key now follows its version just like the other
handlers. Frozen legacy six-tool wire v1 is unchanged. Git has no released native
catalog here. Validation remains inconclusive and has a separate trusted producer
boundary; the process digest is not a claim to cover every validation dependency.

Old definitions, their exact definition_ref/digest, fixed manifests, availability
and audit rows remain readable and unchanged. A new Gateway rejects old ToolRefs
before Run lookup/reservation/execution. This does not turn a historic call into
permission to execute the new implementation. An exact new-version reinstall
reuses the original registration and artifacts. Reusing an old version with
different implementation bytes still fails; that failure may have published
new catalog artifacts before the conflicting definition is rejected.

Three new upgrade cases passed in 20.810 s. They install distinct prior package
resource fixtures for hashing, never execute old source, enable an old definition,
upgrade, and compare old rows/artifact bytes plus new disabled availability.
They also test independent old/new Registry resolution, handler/version matching,
mixed-version rejection and exact reinstall with publication disabled. C's
5344c67 report independently used actual historical Git resource bytes.

The expanded real catalog/approved patch/process migration selection ran 16
passing cases in a 69.057 s command. An additional nonexistent module name made
that command report one loader error; it is not counted as a passing test.
An earlier migration-18 fixture failed because current scheduler code queried
later active-time/retirement tables. The fixture now explicitly uses the historical
slot query and no managed timer while building old facts; production has no
fallback. The corrected migration case passed with two capture regressions
(three, 6.231 s). Final strict mypy covered all three catalog modules and the two
capture/driver modules with no issues.

No automatic Run reconfiguration, old-history reexecution, public capability,
installation rebuild, signing or upgrade/rollback mechanism is introduced.
