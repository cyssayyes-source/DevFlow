# C Tool Telemetry Handoff To L

Ownership update: since C68, T owns the tool files, Hook/queue and tool semantic
review. C retains desktop/platform and distribution consumption. The C66 text
below is historical source evidence; Round 72 records current C consumption.

Round 66, 2026-12-07. C source baseline: `b3e4e92`; installed desktop evidence
remains C62 `31b10c5`. The current [main plan](three-session-plan.md) and
[L plan](langfuse-session-plan.md) move the former A6o/B5o/C9a implementation to
L. C retains the existing tool interfaces, queue and their consumer review.
This document changes no schema, source implementation or capability.

## Existing Interfaces

| Source | Existing behavior and reuse boundary |
| --- | --- |
| [ToolTrace and ToolTraceSinkPort](../../backend/src/devflow/runtime/ports/tools.py) | Frozen tool-only event: stage identities, Run/call, exact ToolRef, catalog digest, wall timestamp, nullable duration and projection reference. `offer(event) -> bool` has no worker, flush or shutdown protocol. |
| [BoundedTraceQueue](../../backend/src/devflow/tools/hooks.py) | FIFO, nonblocking offer/take, bounded event bytes/count and cumulative dropped count. Defaults: 256 events, 16,384 bytes/event; configured maxima: 4,096 events, 65,536 bytes/event. Invalid/full offers return false. No deduplication, retry, exporter or remote acknowledgment exists. |
| [C65 snapshot fix](session-c-trace-queue.md) | Offer validates and retains the same owned canonical JSON snapshot. Caller mutation after byte capture cannot replace its projection classification or enlarge its queued contents. The existing 27-case harness covers the demonstrated races and original overflow/raw-projection refusal. |
| [ToolGateway](../../backend/src/devflow/runtime/tools.py) | A owns tool status, adoption, raw/projection registration, process/validation settlement and events. `_finish` commits these facts before returning ToolCallResult; after-hooks then run and audit separately. C does not add an independent committed-event publisher. |
| [ProjectionIntegrityHook](../../backend/src/devflow/tools/hooks.py) | Verifies a supplied projection's schema, size and hash through an injected reader. It is not an egress policy or a source of remote-read permission. L's metadata-only exporter should not need this artifact reader. |

## A ToolTrace Is Not An Egress Payload

The top-level `projection_ref` must be a redacted projection, but
`tool.definition_ref` uses the general ArtifactRef type and may legitimately have
`classification=restricted_raw`. The queue transports local verified references;
it neither dereferences them nor proves that the whole nested DTO is approved
for external transmission. Do not send `ToolTrace`, `ToolRef` or artifact-reference
dictionaries wholesale as SDK metadata.

L's explicit allowlisted projection should select only approved non-secret
identity/phase fields. Exact tool ID/version/definition digest and catalog digest
can be reviewed as correlation metadata without forwarding their artifact
references. Preserve the original call identity rather than deriving one from a
tool display name. Reference IDs do not grant artifact-body access; a redacted
local display is not automatically authorized for remote transmission either.

A `finished` stage does not say whether a call succeeded, was adopted, passed
validation or completed the Run. ToolTrace has no model_step/attempt identity,
adoption flag, outcome/error fields, revision rule or usage accounting. Those
facts must come from A's committed projection and B's original associations.
Do not synthesize them from stage, Hook success, result_ref or elapsed time.

`duration_ms=None` remains unknown. The frozen tool event alone cannot split
queue/approval/physical-execution time or establish comparable clocks after a
restart. Its generic trace/span IDs are not guaranteed to satisfy SDK-specific
identifier formats. L owns a documented stable SDK mapping and stage/revision
identity; these are not reasons to rewrite the frozen tool schema.

## Queue And Commit Integration

The current queue validates exactly ToolTrace. Adding model/Run/wait fields is
rejected. L may reuse the bounded queue mechanism behind its own validated DTO
adapter, but must not relax the existing ToolTrace validator to carry unrelated
events. The local dropped count covers this queue only, not SDK buffering,
network failure, retries, flush timeouts or shutdown loss.

A's existing after-hook is after a committed tool result, but is not a complete
event source: it has no committed model associations, general Run/wait records
or exporter lifecycle. It also has its own timeout and required local audit.
Keep remote I/O out of these callbacks and transactions. A must attach L's
nonblocking committed-fact sink at the reviewed business commit boundary;
rollback and cached-result replay must not invent another physical tool call.
Exporter failure cannot undo the original result or authorize replay.

C can review L's stable DTO/fixture against these facts and change its existing
queue/tool files when an exact consumer need is established. C will not install
an SDK, create a second exporter or add desktop credential/configuration UI.
Shared handoff documents carry this review; no message to the new L chat is
required for it to be available.

## Verification And Remaining Work

A source review covered the actual ports, frozen ToolTrace schema, queue,
projection Hook and Gateway result/after-hook commit sequence. An offline probe
using the existing HarnessFixture and production BoundedTraceQueue verified:

- A valid trace is accepted with a redacted top-level projection and a nested
  restricted_raw tool definition reference.
- The same event with an extra model_step_id is rejected; dropped becomes 1 and
  the queue remains empty after the rejected offer.

No artifact body was read by the queue and no SDK, secret or network operation
was used. This is interface/semantic evidence, not production telemetry delivery.
L's DTO, white-list projection, worker/SDK behavior and real target remain its
deliverables; A/B/C consume the resulting stable handoffs in their owned files.
The full C desktop/tool, active shutdown, G3/G4/G5 and other production gates
remain open as recorded in the C progress document.

## Round 72: Shipped Python And Optional SDK Absence

L is now stable at eb4e6fa5e85230e8dc7284559bc45ed66670ba3e. C reviewed the
current distribution path and consumed its four exact telemetry modules with
the existing staged interpreter, without rebuilding or replacing the shared
runtime. stage-backend.mjs copies ordinary CPython and installs a wheel into a
separate application directory; OwnedBackend resolves a trusted Python target
and starts -m devflow. The present builder does not create a frozen executable.

[telemetry-runtime.mjs](../../desktop/tests/telemetry-runtime.mjs) resolves that
same launch plan, verifies the staged interpreter against its build manifest,
and creates a private application tree from git show at the explicit commit.
Only the package initializer and L's four modules are extracted. A guarded
[module probe](../../desktop/tests/telemetry-runtime-probe.py) replaces __main__
in that temporary tree; it is not the actual business bootstrap or HTTP service.
No SDK/dependency installation or credential lookup is performed.

```powershell
cd desktop
node tests/telemetry-runtime.mjs eb4e6fa
```

The first complete run passed (command 5.202 seconds). It used CPython 3.12.14,
sys.frozen=false and interpreter SHA256
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db.
The extracted worker SHA256 was
df1e9e8f2800a48f255218d833ad517329e39668b3f6a9cb4777f283ccdcd7f7;
all four L digests matched its published local-evidence report.

Observed results:

- Default build_telemetry imported no SDK adapter and created no child.
- The private environment had neither langfuse nor httpx. Explicitly enabling
  with test-only configuration started the original multiprocessing spawn child;
  optional SDK absence produced failed=1, exported=0 and no stderr.
- close(0.5) returned closed=true in 0.016 seconds. A retained original process
  HANDLE became signaled, and multiprocessing.active_children() was empty.
- The existing runtime manifest and interpreter digests were unchanged after the
  probe. The private application/data tree was removed by bounded checked cleanup.

No network request or real telemetry target was exercised: the child fails at
the missing optional dependency before it can create an exporter transport.
This is a successful absence-path consumer, not a skipped positive export test.
The original guarded module layout supports spawn in this ordinary-Python build;
a future frozen distribution still requires its own freeze_support acceptance.

The existing builder selects only the agent extra. A must explicitly publish the
optional telemetry dependency/lock and trusted endpoint/project credential scope
before C can stage an enabled installation. Current ProviderBinding and desktop
connection probes are generation/probe bindings, not telemetry authorization.
L's process close belongs after A's original business-owner drain and cannot
prove that Run writers stopped. If close reports false, the owner must retain the
resource and its truthful state; C must not reinterpret backend-root exit as
successful exporter or Run cleanup.

Enabled installed export, actual bootstrap drain/owner-loss integration, remote
revisions and real target verification remain open. L's existing local SDK and
runtime matrices are reused rather than repeated here. C changed only this
consumer and evidence, not L source, A bootstrap, production UI or distribution.
No message was sent to L; the shared handoff supplies this platform review.
