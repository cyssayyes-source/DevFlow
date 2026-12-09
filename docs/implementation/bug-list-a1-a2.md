# A1 / A2 Bug Intake

## Write Ownership

Created by the bugfix chat at the user's request on 2026-12-07. After this
initialization, only chats A1 and A2 may edit this file. B, C and the bugfix chat
read it without modifying it. A1 and A2 coordinate edits to avoid concurrent
writes. This is an intake list, not permission to change another owner's code.

## Current Routing Rule

The user's latest instruction on 2026-12-07 supersedes the earlier rule that
all defects must be sent directly to the bugfix chat. A1/A2 may fix simple,
localized defects in their owned files and verify them in the same round.
Complex defects belong in this list with their reproduction and affected
ownership; do not send new bug reports directly to the bugfix chat.
Changes spanning owners, original execution/retirement proofs or transactional
recovery should be treated as complex. Existing delegated repairs retain their
recorded writer until explicit release; this rule does not authorize concurrent
edits to those files.

The bugfix chat records its work in [bugfix-tracker.md](bugfix-tracker.md).
Reporters update this list from the linked evidence after accepting a fix.
Use a stable ID, observed behavior, exact reproduction, authorized files,
current writer, validation result and final commit for each item. Distinguish
reproduced defects from static findings and retain failed verification history.

## Items

| ID | Defect | Status | Implementation Owner / Evidence |
| --- | --- | --- | --- |
| A-BUG-001 | Exact historical patch approval binding rejected by the generic approval checker | Closed; A2 accepted | Isolated candidate `f71a24d`; two patch regressions passed in 20.684s |
| A-BUG-002 | Observation catalog upgrade fixture reads a nonexistent digest property | Closed; A2 accepted | `f71a24d`; observation upgrade passed in 8.902s |
| A-BUG-003 | Queued guidance constructs an invalid epoch-zero GraphIdentity | Closed; A1 accepted | A64 `48f163b`; [desktop-controls-status.md](desktop-controls-status.md) |
| A-BUG-004 | Desktop controls confuse corrupt source receipts with caller validation and permit internal-key collisions | Closed; A1 accepted | A64 `48f163b`; dynamic answers retain caller validation; corrupt receipts fault |
| A-BUG-005 | Desktop control fixtures query the wrong Run and assume incorrect result/cleanup semantics | Closed; A1 accepted | A64 `48f163b`; delayed-close rerun passed in 42.104s; earlier 115.427s timeout remains recorded |
| A-BUG-006 | Retry owner fixture creates a second active Run in the original session and misorders PauseCommand arguments | Closed; A1 accepted in A65 | Two actual-owner cases passed in 125.986s; final due-owner/changed-owner check passed again; [results](bugfix-a1-a2-results.md) |
| A-BUG-007 | Retry receipt fixture passes dataclass tuples instead of graph wire JSON | Closed; A1 accepted in A65 | All nine receipt cases passed in 17.014s using the existing graph codec |
| A-BUG-008 | Retry facts reject a retired retryable fallback result solely because its status is unknown | Closed; A1 accepted in A65 | Full original request/result/retirement required; missing retirement and foreign owner/epoch refused |
| A-BUG-009 | Retry source supersession trusts an error that can hide missing or corrupt plan/evidence lineage | Closed; A1 accepted in A65 | Positive registered plan/replan/evidence proof; two source cases passed in targeted reruns; original static finding and fixture failures retained |
| A-BUG-010 | Retry receipts and wait-to-ready transitions need strict type, identity and original-fact validation | Closed; A1 accepted in A65 | Strict replay and cross-checkpoint original-fact checks; receipt rollback and Gateway final admission covered |
| A-BUG-011 | Pause after completed tool-group verification makes observation accounting re-enter fresh admission and mark the graph unknown | Closed by A2; `34fce81` | B-BUG-001/B88; [bugfix-observation-pause.md](bugfix-observation-pause.md); narrow 48.843s, actual retained Driver 181.541s, three negative regressions 113.301s and two-module strict passed |
| A-BUG-012 | Combined catalog initialization exceeds the original owned desktop 20-second startup gate | Open; reproduced in A95 candidate; CLI switch not published | A1 storage/catalog startup lifecycle; exact measurements below |
| A-BUG-013 | Offline compactor request performs a synchronous interval exceeding its configured 10-second attempt deadline | Open; observed during isolated A108 prerequisite | A1 dispatch/source boundary with B Provider ownership; no repair writer assigned |
| A-BUG-014 | Langfuse 4.94.0 returns two rows for one observation identity after an absolute model usage correction | Closed for the authorized existing target; no upstream/general-volume claim | Server profile `final=1`; [deployment evidence](langfuse-server-dedup.md); 13 identities /106 tokens, original 14 physical rows retained |
| A-BUG-015 | Approved unittest execution is assessed inconclusive when child and backend environment fingerprints differ | Open; formal acceptance retains the original claim | T environment evidence and A2 applicability; original SDK/Gateway/Windows reproduction in [execution evidence](session-a2-frozen-validation-execution.md) |
| A-BUG-016 | Normal compaction-profile confirmation exceeds a bounded HTTP caller wait during original owner startup | Open; A120 source HTTP consumer | A1 generation/owner composition; confirm task finishes but original caller times out; no automatic resubmission |

### A-BUG-016 - Compaction Confirmation Responsiveness

The A120 current-profile HTTP consumer failed in65.100s at its unchanged
30-second confirm response wait. asyncio debug recorded a23.652s synchronous
LifecycleGate task completing GenerationStatus with execution started; the
caller timed out before reading the response. The original cleanup subsequently
cancelled the Run and drained its owners. No real credential or external model
endpoint was used. Reproduce with
`tests.integration.test_logical_desktop_generation.CompactionDesktopGenerationTests`.

The revised consumer handles this exact confirm timeout as unknown delivery and
reads the original intent through secretless resolve, without resending confirm,
creating a new key or reading credentials again. Its HTTP and startup bounds
are unchanged. Functional unknown-resolution evidence does not close response
latency. The exact division among profile/catalog verification and owner startup,
and any common cause with A-BUG-012/013, remain unproved. This is a complex
response/lifecycle optimization; no production fix is included in A120.

### A-BUG-014 - Remote Usage Revision Duplication (Resolved 2026-12-09)

Original real-runtime capture has 13 observations / 100 tokens. The existing
single absolute correction changes one original model attempt from 20 to 26
tokens; expected final trace is 13 observations / 106 tokens. Existing target
4.94.0 returns 14 rows with the same span id twice. The original trace is
`1265ab3d576b784eab9b1cf5e9a52df2`, duplicate observation `abaf73675b53e970`.
Read-only inspection at 2026-12-08 03:52 UTC first reproduced the mismatch.
The deployed v2 query read `events_core` without FINAL and returned duplicate
physical versions from separate parts. Under explicit user authorization,
the existing dedicated instance's ClickHouse default profile was changed to
`final=1` and reloaded without restart or application-row mutation. The
unchanged public API now returns the exact13 identities /106 tokens while an
explicit `final=0` diagnostic still sees14 physical rows /126 tokens. A
stopped-merge isolated table also passed version update and identical-revision
replay. Full hashes, preserved rollback bytes, query checks and bounded
performance/upstream limitations are in [deployment evidence](langfuse-server-dedup.md).
This resolves only the authorized existing target; upstream and large-volume
behavior remain outside the acceptance claim.

### A-BUG-015 - Formal Validation Environment Applicability (2026-12-09)

The approved frozen unittest selector launches one original Windows process,
verifies its nonce/report and records one passing test, but the trusted report
collector compares the child's environment fingerprint with the backend's
fingerprint. The fingerprint includes interpreter paths/prefixes, cwd and
sys.path. A separately selected workspace interpreter legitimately differs,
so the recorded status remains `inconclusive` with
`CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT`. The actual two-case reproduction is
`tests.integration.test_frozen_validation_calls` (27.121s, no skip); receipt
replay performs no second process execution, and completion keeps the claim.

Repair requires an explicitly bound expected child environment and current
applicability semantics across T collection and A2 records. Do not remove the
reason, substitute synthetic passed facts or silently accept the backend's
environment as proof of a different interpreter. This complex item remains
open; the product settings and original execution chain are delivered with
truthful unverified status. No parallel repair writer is assigned.

### A-BUG-013 - Compactor Request Responsiveness (2026-12-08)

On clean `911c318` plus the isolated A108 adoption candidate, the actual offline
summary prerequisite timed out before adoption was invoked. Three runs of
`tests.runtime.test_compaction_adoption.CompactionAdoptionTests.test_actual_stopped_link_adopts_once_and_history_survives_owner_stop`
took 74.796s, 59.606s and 65.771s, all failing in the prerequisite. The first
also exposed a test helper that did not check its final permitted advancement;
that helper is corrected without increasing the four-advance bound. Explicit
attempt diagnostics in the third run show first `unknown/MODEL_TIMEOUT`, then
`completed/None`. No paid or real HTTP/credential request occurred.

Asyncio logged the original ModelGateway send task spending 10.015s and
10.625s synchronously before its first threaded await. `_OwnedProvider.request`
performs original binding checks and same-Provider measurement before entering
the Provider. The exact division between measurement, document validation and
other Provider preparation has not been profiled, and a shared cause with
B-BUG-004 or A-BUG-012 is not established. The actual attempt timeout was 10s.
Do not classify the later retry as evidence that the first interval is fixed.

Affected ownership: A1 model_dispatch/source validation and B Provider request
preparation. Any repair must retain original Provider/binding/input/measurement,
live send/revocation checks and cancellation/close ownership. No unchecked cache,
skipped validation or product timeout increase is authorized by this report.
No writer is assigned; A1 is not editing these production paths in A108.

For adoption-only acceptance, A108 explicitly configures its new fixture's
offline summary dispatch to 30s, retaining the existing source fixture default
of 10s. This confines acceptance to original-link adoption and does not count as
a responsiveness fix or 10-second request acceptance. Full test failure history
is retained in `session-a-compaction-adoption.md` when that round is published.

### A-BUG-012 - Combined Catalog Cold Startup (2026-12-08)

A120 explicit compaction mode also hit the unchanged 20-second Listening gate
once in the shared checkout while registry/contract tests ran concurrently.
The two-test command ended in32.075s (CLI rejection case passed; startup case
failed with queue.Empty and original cleanup completed). After those commands
ended, the same startup/register/prepare/revoke/restart case passed alone
in24.403s, retaining the original20-second gate for each of its two launches.
No startup code or timeout was changed between those runs. This is source CLI
functional evidence under reduced load, not closure of cold-start reliability,
an installed acceptance result, or proof of a specific shared root cause.
The normal mode is opt-in; the existing metadata/default modes remain unchanged.
See session-a-compaction-profile-publication.md for exact A120 bytes and scope.

2026-12-09 actual desktop recurrence: after successful `build:desktop`, the
user observed `BACKEND_STARTUP_TIMEOUT`. The installed runtime retains the
telemetry-after-handshake fix; a diagnostic against the same real data directory
subsequently reached `ready/healthy` and safe exit within the unchanged gate.
A normal `scripts/desktop.mjs` launch then also logged `ready healthy null`
with backend and telemetry child alive. These successful retries do not resolve
the intermittent cold-start defect. No database changes or timeout increases
were made for this recurrence. Evidence: `.local/a2-startup-check.stdout.log`.

The separate missing `dist/electron/main/index.js` was caused by Vite emptying
the shared output directory on renderer-only build. `emptyOutDir: false` now
preserves Electron output; an actual renderer production build retained the
exact original main-entry SHA256. This fixes the missing-entry recurrence,
not the backend's timing variability.

A95 candidate normal CLI with an original Node-owned fd3 child and HMAC v2
startup failed at the unchanged 20-second Listening wait twice: the first
five-case run took36.228s including cleanup (also contained one unrelated test
assertion error), and the isolated one-case repeat took35.173s including cleanup.
No real secret, outbound HTTP, Run or tool execution occurred. All original
test child processes were closed; no timeout was increased.

The same combined Python bootstrap/socket composition completes and passes
generation/control/retained shutdown in72.771s, but that test is not evidence
for the external20-second startup gate. It logged24.454s of synchronous setup.
A dedicated actual SQLite/artifact profiling run of prepare_desktop_agent after
RuntimeFixture setup measured22.712s: NativeAgentCatalog.install21.149s,
SqliteDatabase._connect1464 calls14.437s, snapshot2780 entries15.130s, and SQLite
execute13.864s. Components are installed/verified and their exact resources
republished; many committed-source checks repeat opens and schema preparation.

Affected ownership: A1 native_agent_catalog/desktop_agent/bootstrap and shared
SQLite/artifact metadata; component installers remain A2. Any optimization must
retain committed-source verification, original transaction boundaries, failed
read/close handling, lease lifetime and disabled/revoked decisions. Do not add
an unchecked cache, drop verification, raise the startup gate, or publish
readiness/capabilities before the original execution owner exists.

No implementation writer has been assigned for this complex optimization.
A separate installed readonly consumer is blocked by C-BUG-006. C115 `b491869`
captured 41 of 145 startup samples in connection FULL initialization, including
39 connection stacks from readonly catalog loading; see
[the exact package diagnostic](../../desktop/docs/session-c-startup-diagnostic.md)
and [the C intake](bug-list-b-c.md). A shared connection/catalog hotspot is a
hypothesis, not an established common root cause. Any future fix must retain
that exact installed readonly consumer as well as the combined-catalog case.
C118 `be067aa` does not retry the blocked installation/question acceptance, and
the original 20-second gate remains unchanged.

A95 removes its candidate CLI switch and leaves __main__.py and original CLI
tests unchanged. The verified internal dynamic composition/v3 contract may be
consumed explicitly; it is not normal CLI or installed acceptance. Reproduction
can call run_desktop(logical_tools_agent=True) in the existing original-owner
fixture and time startup, or run the original _OwnedChild fixed-mode harness
with an isolated candidate flag. The actual cProfile measurement used the
existing RuntimeFixture and prepare_desktop_agent, then closed all resources.

## Current Coordination

- User routing update: A1/A2 fix simple defects directly and record complex
  defects in this list. Do not send subsequent bug reports directly to the
  bugfix chat. Existing bounded assignments continue with one writer per file.
- The original bugfix chat released its incomplete A65 candidate; see
  [its handoff](bugfix-a65-handoff.md). The user's `bug修复A1A2` chat completed
  and released the bounded repair on 2026-12-07 with all commands ended.
  A1 accepted the [24 distinct passing cases and final strict checks](bugfix-a1-a2-results.md)
  and verified all nine recorded source/test hashes before the A65 commit.
- The active-proof finding was reported by B and is tracked as B-BUG-002 in
  [bug-list-b-c.md](bug-list-b-c.md). Its actual active coordinator/leaf proof,
  pending-write, stopped-reader and changed-owner refusals are accepted in A65.
- A2 owns the B88 implementation after the release recorded in
  [bugfix-observation-pause.md](bugfix-observation-pause.md). Its source report
  remains B-BUG-001 in the B/C intake list.
- A1 consumed the released exact results without repeating the long owner
  consumers. Its unaffected compatibility checks passed: two owner cases in 16.591s,
  four architecture cases in 1.230s and four ModelGateway cases in 7.628s.
  The linked A65 status defines the accepted internal scope; the default desktop
  profile remains unchanged.

### A65 Integration Observation (A1 Read-Only, 2026-12-07)

The first two actual-owner cases after fixture repair failed in 193.664s
(process wall time 203.099s): guidance reached `GRAPH_OWNER_ACCESS_BUSY` while
waiting for pause, and the due-retry case timed out before the second HTTP entry.
Do not record either as accepted retry behavior.

At that failed revision, `ModelRetryResolutionTests.parked()` called
`coordinator.inspect_stopped_boundary()` while the retained RunDriver continues
polling every 0.05s. Reading `driver.phase == retry_wait` does not hold that
boundary, so this test-side inspection may compete with the original owner.
The repair changed the fixture to observe the retained driver's own completed
read. Both cases then passed in 125.986s without changing the 90-second waits
or weakening coordinator exclusion. This is retained failed-run history, not
an open production defect.

## Desktop Catalog/Profile Upgrade (2026-12-09, Open)

Actual existing-data startup after the coherent tool catalog publication
`bd9a402` fails at `DesktopProfileRegistry.snapshot` with
`DESKTOP_PROFILE_PRESET_CHANGED`: a current profile still references the
previous catalog, but bootstrap requires its exact reconstruction with the
new catalog before publishing HTTP. Consequently the ordinary configuration
registration API cannot be reached to register its next version.

This user's inactive profile was repaired through a bounded one-time
`DesktopProfileRegistry.register` CAS update (v1 to v2), under the original
lease. Only `actor_tools`/`tool_catalog` differed at preflight; tool identities,
all other configuration fields, original profile bytes and Run rows were
verified unchanged. Existing-data startup and normal desktop now pass.
The evidence and package hashes are in `conversation-first-stage.md`.

The generic upgrade path remains open: bootstrap must expose a deliberate,
versioned registration/upgrade path while preserving old Run/profile bindings,
revocation, availability choices and active-Run guards. Do not rewrite frozen
profiles, weaken snapshot validation, reset databases or automatically rebind
old Runs. The fix needs A1's profile/bootstrap ownership; no automatic upgrade
policy is introduced by this P0/P1 delivery.
