# Original Desktop Execution Composition (A61)

## Scope

`run_desktop` can explicitly compose the existing execution owner, native
creation intents, memory credentials, generation service and shutdown bridge.
It uses the original business database, artifact store, checkpoint saver, OS
lease, BackendOwner and health gate. The default command line remains the
metadata-only composition. No startup wire, CLI configuration parser, secret
environment inheritance, provider fallback or catalog installation was added.

The opt-in entry point is:

```python
from devflow.bootstrap import run_desktop
from devflow.runtime.desktop_execution import DesktopExecutionOptions

options = DesktopExecutionOptions(profiles, bindings, projection_policy)
await run_desktop(data_directory, startup_document, execution_options=options)
```

`profiles` is the already trusted `TrustedRunProfiles`; `bindings` is the exact
tuple of registered `NativeReadBinding` values; `projection_policy` is an
`ApprovalRedactionPolicy`. These values are application-owned Python objects,
not renderer or HTTP documents. Configuration must already exist in the same
data domain. Composition checks current ProviderBinding, pinned graph/state,
workspace-read capability, unambiguous selection and exact catalog/definition
binding before publishing the listener. Invalid configuration never advertises
generation. At most 64 profiles and 128 bindings are accepted.

`devflow.bootstrap.compose_desktop_execution` returns
`DesktopExecution(owner, intents, shutdown, protection)`. The runtime validates
registered profiles and native tool metadata before bootstrap registers an owner.
The injected tool factory shares the owner's initialization cleanup stack so a
later assembly failure closes any process backend already created.
It registers the actual current BackendOwner, then constructs the original
RunScheduler/RunService/credential store/execution owner family. Lifecycle binds
that exact idle owner once after startup reconciliation. Only this composition
adds `desktop-generation.v1`; existing observation and workbench capabilities
remain available. It does not add `run.control`, `validation.read`, shell/process
tools or grant renderer configuration registration.

The optional `http_transport_factory` is an explicit trusted Python injection
for offline integration tests. It cannot be supplied without execution options
or through any public request. Production defaults retain the existing model
transport selection and original send/credential gates.

## Exit And Resource Ownership

Canceling the caller requests shutdown of the original application task. Repeated
cancellation continues to join that task; it does not abandon the actual SDK,
confirmation thread or resource close worker. A confirmation that commits during
exit is included in the original shutdown inventory and is cancelled without
installing credentials or dispatching a model request.

`wait_shutdown()` completion is not treated as safe exit. Bootstrap independently
requires no active Run, every drain field exactly true and durable evidence.
False or unknown outcomes retain the authenticated draining server, original
stores, checkpoint lease and data-directory lease. A later explicit retry of the
same shutdown request may complete cleanup. It does not retry unknown effects.

Resource callbacks run in reverse dependency order. A failed callback remains
owned and prevents release of its dependencies. Checkpoint close is verified
before exiting the original context, preserving its lease on refusal. Startup
initialization that retains a failed checkpoint owner also retains the enclosing
directory lease. Exceptional incomplete teardown is strongly retained in the
process rather than silently releasing the locks.

An already failed close task may be retried explicitly. Successful local close
facts are retained separately: if the evidence transaction fails, retry records
the evidence without closing the resources a second time. A successful shutdown
remains idempotent. Normal owner-watch and default CLI behavior retain their
original protocol and readiness gates.

## Source Fault Classification

Malformed persisted Provider configuration can raise decoding errors while
`start_confirmed` checks the original profile. These are now classified as
`StorageError(EXECUTION_CONFIGURATION_CORRUPT)`: the shared health gate faults,
the original owner closes admission and its credential slot blocks. Legitimate
configuration withdrawal/version changes remain ordinary binding refusals.
The permanent test verifies zero HTTP and no new execution handle.

## Evidence

New permanent coverage comprises three actual active-bootstrap cases, five
resource-lifetime cases and one configuration-corruption case, all without
paid requests, real secrets or skipped capability checks.

- Actual loopback prepare/confirm with the real SDK and offline transport:
  delayed original close retains claim/stores/lease across repeated caller
  cancellation, then produces one cancelled result and one close.
- Original confirmation thread commits before exit and returns after client
  disconnect: original queued Run is cancelled, with no credential install or
  model send. Missing exact tool bindings refuse before listening and release
  idle startup resources.
- Final three active-bootstrap cases plus corruption test: 4 passed, 45.738s.
  B independently replayed the corruption case: 1 passed, 7.034s.
- Resource lifetime: 5 passed, 11.575s. Includes actual retained saver driver,
  dual lease refusal, draining HTTP, same-ID retry, failed close dependencies,
  repeated cancellation joining one worker, and evidence retry without reclose.
- Default actual CLI, checkpoint preflight, architecture and the first three
  resource cases: 10 passed, 11.279s.
- Existing desktop runtime and retained close/evidence cancellation: 7 passed,
  12.025s. Final four changed production modules passed normal-import,
  nonincremental strict mypy. `git diff --check` passed.

Independent review first reproduced the old early directory-lease release
after saver close refusal (2.735s), and then the retained failed-close task
preventing an explicit retry (5.990s). Both have permanent regressions. The
initial active-bootstrap module imported a fixture TestCase directly, so its
first run also discovered eight existing owner tests: all 11 passed in 110.972s.
The fixture import is now a module alias and the four intended cases were run
explicitly; accidental extra discovery is not counted as new coverage.

Reusable fixtures are `ActiveDesktopBootstrapTests` in
`tests/integration/test_active_desktop_bootstrap.py` and
`DesktopResourceLifetimeTests` in
`tests/integration/test_desktop_resource_lifetime.py`. Tests use actual Windows
process identity/SQLite leases and authenticated sockets. Only model HTTP is
offline; the native confirmation UI is not exercised by these backend tests.

## Remaining Delivery

C74 provides a main-only generation client/native broker for the A60 wire, but
the ordinary installed backend still has no trusted Provider configuration
registration/selection entry point. That mapping, startup selection, renderer
IPC/native dialog and immutable installed active-exit acceptance must be wired
and verified before desktop generation is advertised to users. This round does
not complete public controls, machine validation applicability, old executed
owner recovery, restore/upgrade, telemetry integration or A's overall scope.
