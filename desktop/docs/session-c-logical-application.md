# C105: Logical Application Backend

Date: 2026-12-08. Consumes A91 `40151b4` and C104 `d2b789f`.

## Delivered

OwnedBackend accepts the explicit main-only logical_agent mode and emits the
fixed --desktop-logical-agent argument. Before any process startup it requires
owner protocol v2 and all four published capabilities: desktop-profiles.v2,
desktop-generation.v2, logical-observation.v1 and run.control. Existing metadata
and readonly_agent arguments and negotiation remain unchanged. No arbitrary
arguments, environment injection or new credential inheritance were added.

ApplicationBackend exposes a stable logicalGenerationBackend composition only
after its original child is ready in that explicit mode with the exact
capabilities. It uses the original lifecycle's logical profile/generation
clients, a single retained LogicalDesktopAgent, shared workbench selection and
independent logical observation. Old profile/generation accessors cannot
silently return logical clients. Legacy observation remains separately usable.

Retained composition methods recheck the same owner, readiness and stop state.
Shutdown or root exit closes the original agent and prevents further creation,
credential admission or client acquisition. Explicit shutdown retry retains
the original request ID and does not mark a pending drain safe. The original
manifest/interpreter validation, private fd3, HMAC, environment whitelist and
20-second application startup gate remain in effect.

This round adds production services and startup support; it does not change
main/index.ts to choose that mode or switch the renderer's Send button. This
keeps mode selection coupled to the forthcoming mixed-history observation
binding, rather than making historical budget Runs inaccessible.

## Verification

Verification used an isolated archive with explicit C paths, excluding other
owners' files and superseded native-dialog edits. Final source tree:
`ed9bc7a893006051f97aa4330e8e40c7295c8a70`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/logical-application-backend.test.mjs tests/profile-lifecycle.test.mjs tests/logical-generation-ipc.test.mjs
node tests/logical-application-source.integration.mjs
node --test --test-reporter=spec tests/owned-backend.test.mjs
node --test --test-name-pattern="real venv redirector" --test-reporter=spec tests/owned-backend.test.mjs
```

Full desktop build and contract checks passed. Vite retains its existing
large-chunk advisory. The first compilation failed because Object.freeze did
not infer a nested callback parameter; an explicit composition generic fixed
the strict typing before the full build.

The application/profile/IPC group passed all 19 tests in 2.814s, no skips.
It includes five new application cases covering capability and startup-mode
isolation, retained identity, one-agent ownership, stop retry and root exit.
The existing launcher group passed 14/15 in 15.296s; its redirector fixture
looked for .venv inside the isolated archive and failed ENOENT before launch.
An explicit test-only DEVFLOW_TEST_VENV_PYTHON override fixed the fixture path.
That selected case then passed in 1.064s, no skips. No launcher timeout or
production behavior was changed for the fixture failure. The 34 distinct
selected test cases passed across the final groups.

The actual application integration passed in 48.596s. It copies a private real
Python installation and archives immutable A91 sources. A test-owned import
bridge supplies dependencies and rejects non-loopback DNS/connections. The
original ApplicationBackend manifest check and OwnedBackend launch are used
without a launch mock, including fd3, handshake and authenticated HTTP. Actual
LogicalGenerationIpc registers into an empty registry, selects the registered
Workspace/Session, prepares exact maxLoops=7, revokes the unused intent, exits
safely, restarts the same database and resolves the same intent from encrypted
main journals under a new outer instance. Credential reads remain zero. The
test encrypted storage is AES-GCM, not Windows safeStorage. It does not confirm,
dispatch a model or represent installed Electron acceptance. Its private
processes and directory were cleaned only after verified safe shutdown.

## Next Boundary

A confirmed the mixed-history selection rule against RunQueries._mode: an
authenticated snapshot GET may consult the other declared observation domain
once only after a strictly validated 409 RUN_OBSERVATION_PROTOCOL_MISMATCH.
Successful original Run/Workspace/Session validation fixes snapshot, SSE and
page protocol for that selection. Other errors, unknown events and commands
must not trigger protocol fallback. There is no direct mode field in the frozen
Session.current_run DTO and no new schema is needed.

Next C work is that observation binding, main/index logical composition and
the maxLoops Send owner/UI. The verified distribution remains C97. Installed
active lifecycle, installer scope and full C/G3/G4/G5 remain open. No real key,
paid call, shared distribution replacement or additional API was introduced.
One cross-chat question was necessary to confirm the historical Run boundary.
All commands ended. Do not recursively delete staged-source node_modules
junctions.
