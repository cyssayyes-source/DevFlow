# A119 - Explicit Desktop Compaction Composition

Status: actual authenticated HTTP generation and retained exit verified with
explicit trusted Python options. Builds on A118 `5f8916c`; normal CLI presets,
profile-registration API and installed desktop selection remain unchanged.

## Scope

`compose_desktop_execution` now accepts the exact tuple `(profile3, state12
fallback graph, model-attempt protocol)` in addition to its existing explicit
profile1 and profile2 combinations. All current instruction, configuration,
catalog, capability, ToolRef, original registry and owner checks remain in place.
Supplying state12 to a generic-model owner refuses before Listening or sending.

Trusted callers supply the complete A118 profile through existing
`DesktopExecutionOptions`, with `model_protocol=ModelProtocol.ATTEMPT_V1`.
No renderer, startup document or HTTP request can submit a graph or profile.
The actual bootstrap continues to expose the existing `desktop-generation.v2`,
logical observation and same-Run control capabilities for this explicit setup.
Static options expose no profile-registration capability and do not grant
recovery or new-Run retry. No contract, CLI switch or product default changed.

## Actual Consumer

`tests.integration.test_compaction_desktop_bootstrap.CompactionDesktopBootstrapTests`
uses actual Windows owners, business/checkpoint stores and `run_desktop`, with
the Listening writer captured in process. It creates an external workspace and
session through authenticated loopback HTTP, prepares the original immutable
profile3 intent, confirms once with a synthetic credential, then observes the
actual state12 planner through the original Gateway. Resolve returns the same
historical receipt; a second credential submission is rejected and never sends.

During two bootstrap cancellations the original HTTP close is blocked. The
original task stays alive, the data-directory lease and workspace claim remain
held and there is no terminal event. Releasing that close produces one cancelled
terminal result, zero reservations and released claim; the lease can then be
reacquired. The exact profile, graph, nullable budget/deadline and logical limit
remain in storage. The secret and its SHA256 are absent from SQL and artifacts;
the external workspace is unchanged and the original transport closes once.

This consumer exercises ordinary state12 dispatch and shutdown, not another
summary matrix. A118 already covers automatic useful-summary and invalid-summary
routes. Historical setup/profile construction comes from its fixture; HTTP
creation/credential admission, original pump and cleanup are production paths.
No real credential, external HTTP or paid request is used.

## Verification And Initial Failures

Ten distinct tests passed without skips:

- Two new actual desktop cases passed in55.946s.
- Eight compatibility/architecture cases ran in23.236s: seven passed; the
  remaining old test expected packaged read catalog8 although the published
  catalog is14. Only that expectation changed, then it passed in4.204s.
- The first command accidentally discovered imported TestCase classes. It was
  stopped after one old case completed; these incomplete results are excluded.
  Imports now use module aliases and the precise class is selected explicitly.

The initial normal-import strict check exposed three existing inferred-object
attribute errors in `DesktopProfileRegistry._catalog`. Its mixed bindings now
have their exact union type; iteration and validation are unchanged. Final
strict nonincremental mypy passed both changed production modules. There was no
independent review this round and no repeated SDK or full Owner matrix.

```powershell
uv run --no-sync python -m unittest -v tests.integration.test_compaction_desktop_bootstrap.CompactionDesktopBootstrapTests
uv run --no-sync python -m unittest -v tests.runtime.test_logical_desktop_policy tests.integration.test_active_desktop_bootstrap.ActiveDesktopBootstrapTests.test_invalid_trusted_profile_never_listens_and_releases_original_startup_resources tests.integration.test_architecture
uv run --no-sync python -m unittest -v tests.runtime.test_logical_desktop_policy.LogicalDesktopPolicyTests.test_explicit_mode_reopens_original_profile_without_reinterpreting_old_mode
uv run --no-sync python -m mypy --no-incremental backend/src/devflow/runtime/desktop_execution.py backend/src/devflow/runtime/desktop_profiles.py
```

## Evidence Boundary

The actual source bootstrap contains concurrent read-session changes outside
this commit; SQLite and model cleanup changes are also preserved. Recorded
shared bytes, not a clean-build or installed-desktop acceptance claim:

- `bootstrap.py`: `579702d6d3f28db6dcadcf54b71f5d59a90486352c1a3200ebdcf91610395204`.
- `infrastructure/sqlite/database.py`: `4a865abab0b7936ae125718a00b1f1189e5ac3b364f97dedc3c203d22d8bf06c`.
- `runtime/models.py`: `9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`.
- `runtime/model_dispatch.py`: `289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.

The in-process test uses its established30-second Listening wait. It does not
measure or relax the product's20-second installed startup gate. The actual
writer is captured, not a full inherited-pipe/Electron/installed test. No new
worktree, distribution, migration, schema, dependency or push was made;
user-deleted Langfuse was not restored or exercised.

Explicit desktop profile-registration/preset publication and normal CLI/main
selection, summary-capacity/final-failure policy and installed compaction remain
next steps. B6 and the overall A responsibilities remain incomplete.

All command sessions and fixture cleanup have completed.
