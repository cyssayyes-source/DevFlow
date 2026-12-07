# C106: Logical Main Startup And Mixed Run History

Date: 2026-12-08. Consumes A91 `40151b4`, C104 `d2b789f`, C105 `935c073`.

## Delivered

Electron main now explicitly selects ApplicationBackend logical_agent and
LogicalGenerationIpc. The original fixed installation/data paths, manifest,
private owner pipe, lifecycle and main-held vault/journals remain in use. The
renderer cannot select the backend startup mode. Normal startup requires the
stable A91 logical capability set; there is no fallback to a legacy generator
or budget conversion when an older distribution lacks those capabilities.

The verified original lifecycle supplies both observation domains. Main first
uses the logical snapshot route and offers legacy observation only when its
independent run.observe capability is declared. A strict original-domain 409
RUN_OBSERVATION_PROTOCOL_MISMATCH permits one alternate snapshot GET. The error
must pass the frozen ErrorResponse schema. The alternate snapshot must pass
its own complete codec and match the original Run, Session and Workspace before
its transport/cursor is installed. The immutable Run mode fixes all subsequent
snapshots, event streams and pages for that selection. If alternate discovery
fails, the selection blocks; refresh cannot bounce between domains.

Other 409/503/transport errors do not switch domains. Neither commands nor
unknown events invoke alternate discovery. Existing snapshot/event validation,
accounting identity, sequence floors, retry bounds and source ownership remain.
Closing the selection suppresses late alternate results. Renderer navigation
releases its original store and requires a new main-owned selection.

RunPageIpc resolves its transport from the original observation store, selects
the matching codec and rechecks the same connection before returning a page.
Independent artifact/validation capability checks remain unchanged. This
preserves old budget Run history while logical Runs use accounting facts.

## Verification

The isolated archive contains only explicit C paths over committed dependencies;
other owners and superseded native-dialog edits were excluded. Final verified
source tree: `25ea2391630058d66517f3242f7691dc98a41b81`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/mixed-run-observation.test.mjs tests/run-store.test.mjs tests/run-observation.test.mjs tests/run-pages.test.mjs tests/logical-observation-store.test.mjs tests/workbench-control-binding.test.mjs
node --test --test-reporter=spec tests/mixed-run-observation.test.mjs tests/run-observation.test.mjs
```

DEVFLOW_CONTRACT_PYTHON selects the actual project Python for source fixtures.
Full desktop build and pinned contracts passed. Vite keeps the existing
large-chunk advisory. The first 87-case run passed 80 and failed seven in
116.441s, including time spent diagnosing and terminating only the identified
test child after its cleanup hook failed. Six failures came from a new fixture
error document without the mandatory request_id; production correctly refused
alternate discovery. The loopback cleanup also called nonexistent close()
instead of disconnect(), leaving that test server open. These fixture errors
were corrected. No production validation was relaxed.

The seventh failure was an existing preload whitelist assertion that omitted
already committed generation, credential and offline-model methods. Its exact
expected list was synchronized with the existing public bridge, keeping the
security assertion complete. No preload production methods were added here.

The final 32 affected tests passed in 3.159s, no skips. The other 55 cases passed
in the first run and were not rerun without a source change. Thus all 87
distinct selected cases have passing evidence, including 11 new mixed-history
cases. Coverage includes both selection directions, fixed successful mode,
strict error handling, missing capability, late original selection, foreign
identity, malformed alternate response, one alternate attempt, unknown event,
per-selection paging and connection replacement. A real Node loopback server
verifies the exact authenticated logical-mismatch, legacy snapshot and legacy
SSE route sequence with no command or credential endpoint.

Actual ApplicationBackend/Python startup, registration, prepare, restart and
shutdown evidence is reused from C105. This round does not rerun A's internal
model/tool matrix or claim installed Electron active execution. All test/build
commands and test-owned sockets ended; no paid call or real credential access.

## Remaining

The session composer still retains drafts with new-task Send disabled. Next
work is the renderer's original single-Send attempt owner, v2 configuration and
history capability gates, maxLoops integration and browser acceptance, followed
by installed lifecycle. Existing saved provider API keys remain mapped through
the main vault; unsupported runtime provider families must not be presented as
available merely because they appear in the settings catalog.

The verified distribution remains C97 and was not rebuilt. Full C/G3/G4/G5 and
installer scope remain open. No cross-chat message was sent in this round.
The previously confirmed A mixed-history rule was used without a schema change.
Do not recursively delete staged-source node_modules junctions.
