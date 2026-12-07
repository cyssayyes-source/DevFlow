# Persistent workbench controls (Round 59)

Date: 2026-12-07 (Asia/Shanghai). C4/C5 compose the existing frozen Run
controls into the actual persistent workbench. A confirmed the run.control
capability boundary. Current production bootstrap does not declare it.

## Main Boundary

ApplicationBackend exposes a control transport only from its verified original
handshake/client, with run.control, a ready/reconciling owner, no shutdown request
and no observed root exit. It does not infer control from run.observe. The main
entrypoint binds the existing RunControlIpc once, after observation binding, to
the same backend/transport and current Run observation. Renderer input cannot
supply a transport, capability, instance or approval proof.

Availability is checked before command processing and again after readiness,
immediately before dispatch. The retained selection object must be identical:
reopening the same Workspace/Session/Run cannot receive an earlier queued intent.
Readiness uses the real lifecycle client, including its original instance check.
Existing version checks, fixed routes, frozen codecs, bounded command history
and sender/navigation cancellation remain in effect.

Reference approval uses main ApprovalReviewIpc.verified with the original
approval identity, revision, version and display binding. A renderer success
flag cannot replace complete verified content. Unknown outcomes retain the
original immutable body and idempotency key; availability withdrawal does not
erase that history. Emergency cancel retains its existing readiness bypass
during reconcile/storage faults, while still requiring the trusted capability
and original selected Run. Backend execution admission remains authoritative.

## Workbench Composition

Workbench owns the existing RunActionsModel and HumanInteractionModel for the
mounted document. Session/workspace switches, settings and local-history
navigation preserve pending/unknown commands and drafts. PersistentWorkbench
mounts HumanInteractionPanel, RunActionsPanel and RunRecoveryPanel only when the
handshake declares run.control, using identity-matched selected observation.

Observation errors mark retained state stale/blocked. Ready-to-reconciling does
not discard the last original observation, so known stale emergency cancel can
remain available. Other stale controls keep their existing refusal behavior.
Capability withdrawal hides controls; restoration retains original unknown
requests. Receipts do not invent a Run transition or automatically continue it.
Frozen retryRun remains an explicit server-controlled operation, not createRun,
profile configuration or credential/generation authorization.

Round 67 correction: that original control composition still exposed retryRun,
which creates a new Run. It is now refused by main and disabled in the model
until the separate per-Run native generation authorization is implemented. The
frozen transport/codec remains available for future authorized integration;
run.control alone is insufficient. See session-c-generation-boundary.md.

## Verification

```powershell
cd desktop
npm run build:desktop
node --test tests/workbench-control-binding.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs tests/run-actions.test.mjs tests/human-interaction.test.mjs tests/run-recovery.test.mjs tests/approval-review-ipc.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE='D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL='msedge'
node tests/workbench-controls.browser.mjs
node tests/workbench-installed.mjs de06033
node tests/workbench-installed.mjs de06033 --history
```

Build, TypeScript and contract freshness passed. The combined Node suite passed
97 cases in 7.201s with no skips. Three new binding cases retain real HMAC v2
handshake validation, authenticated loopback HTTP, lifecycle instance checks,
frozen codecs, IPC and main approval-content proof. Only OwnedBackend.launch is
replaced by a test child. They cover read-only refusal, exact reference approval,
proof invalidation, foreign readiness, reconciling cancel, dropped response and
same-request retry, and root-exit revocation. This is client assembly evidence,
not an actual backend control producer. Existing actual producer-to-main approval
proof tests remain in the combined suite.

The production-build browser test uses the complete Workbench with validated
fixtures. It passed capability gating, question/approval/guidance/recovery/retry
composition, unknown request retention across sessions and local history,
delayed guidance, stale emergency cancellation, revocation/restoration, escaped
reference content and absence of automatic continue/createRun. All captured
commands validate against the frozen codec. Desktop, 375px light and dark
screenshots in output/playwright/workbench-controls-*.png were inspected without
horizontal overflow or incoherent overlap. Vite retains a non-failing 662.31 kB
bundle-size advisory.

Both installed runs archive immutable backend
de0603307940bb34cfc7a6630d4f6df369630641 into private temporary installations
beside the current desktop build. ApplicationBackend passed nine recorded
checks and the ordinary Electron workbench passed thirteen. Explicit checks
confirm controlTransport is absent and controlReadiness refuses under the real
handshake. Original registration, creation, pagination, shutdown/restart,
directory selection, foreign-window rejection and local history remain valid.

Installed history passed nine recorded checks across three launches, including
actual current_run selection, two-Run switching, delayed old HTTP-page rejection,
paged Unicode projections, empty-session draft isolation, queued-owner shutdown,
terminal rediscovery, second-page formal result and later-current-Run isolation.
The selected Run has no control/approval region and direct cancel IPC is refused.
Its desktop screenshot was inspected. All commands and test resources exited;
the shared installation and in-progress A/B sources were not packaged.

### Test Corrections

The initial 69-case selection suite had one assertion failure: the old
version-change fixture recreated the selection, correctly triggering
RUN_NOT_SELECTED. The fixture now retains its original selection for that
version test, and a separate case verifies same-Run observer replacement.

Initial browser assertions guessed English translations, omitted the required
manual-recovery evidence ID and clicked the center of a backdrop obscured by the
mobile sidebar. They were corrected to existing translations, explicit fixture
evidence and the actual sidebar close button. The HTTP fixture initially omitted
mandatory Cache-Control: no-store and then supplied an invalid decision receipt
without resume_intent_id and its original blocking approval ID. The real clients
rejected those fixtures; corrected frozen receipts pass. No production gate,
timeout or contract was relaxed for these failures.

### Exact Digests

Ordinary installed wheel SHA256:
99533141c917d2e94df9fd26bf9d051b727f764e40eb8f0d8e1937b53b9bfe26.
History installed wheel SHA256:
e43d73d38143bb2b82ec7ff2443e045912be6cc14ca520930af79aef989e93aa.
Python SHA256:
1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db.
Lock SHA256:
3baa02f8b7f200dec8b2a8ddbde4e2aef9cbacdd2c1dcf6787a81aeb37414977.
Desktop main SHA256:
db62327a3bdf40f506cb5c4d7bf48326377ae91c52fa50b60796c7556b135ef1.
Control broker SHA256:
8a291a6911795d19f977c2aca906a81ce9030a84e23795a97387a5b336a9287e.
Renderer index-O-0Ra7v_.js SHA256:
c36c2f2e347f893bc76417273decc689494d5dcf53606f28f95868540728496d.

## Remaining Scope

### Round 76: Separate Recovery Authority

A64 reserves run.control for pause/continue/guidance/answer/cancel/approval and
confirmed the independent run.recover capability. RunControlSource now has an
optional main-only recoveryAvailable callback. Its absence or any value other
than true refuses recoverRun with RECOVERY_UNAVAILABLE before readiness; the
same gate is checked again immediately before HTTP dispatch. Main derives it
from the original ApplicationBackend handshake. Renderer fields cannot supply
it. RunControlIpc preserves this check for fixed recovery IPC.

PersistentWorkbench passes the independent capability to both recovery entries:
RunActionsPanel recheck and RunRecoveryPanel manual assessment. Missing recovery
authority disables new submissions and unknown retries while retaining original
request/draft history. Six ordinary controls and emergency cancel retain their
existing behavior. retryRun still requires separate native generation consent.

Verification: npm run build:electron (seven bundle checks and main TypeScript),
renderer tsc --incremental false, and 93 selected Node cases passed in 2.800s
with no skips. The selection includes control broker/IPC, real HMAC lifecycle
handshake/HTTP binding, action and recovery models. Actual run.control without
run.recover sent no recovery POST; loss during readiness also sent none. Original
unknown key/body identity survives loss/restoration.

The existing full Workbench Edge browser regression passed with separate
capability declarations: both recovery buttons are disabled with run.control
alone; an explicit fixture declaration permits one request; withdrawal disables
both unknown retry buttons and retains the exact assessment draft. All prior
question/approval/guidance/cancellation/reload checks still pass. Desktop recovery
and narrow light/dark screenshots were inspected; no horizontal overflow or
incoherent overlap was observed. Temporary preview/browser resources exited.
Vite's existing 675.98kB bundle advisory was non-fatal. No failures occurred.

This is C consumer evidence, not A64 producer publication or installed recovery.
A63 05569c9 remains the source baseline for profiles/generation; installed C62
31b10c5 remains unchanged. Shared Provider/vault/ModelSelector work was preserved
and excluded from the C commit. No secret was read, no paid request or shared
package rebuild occurred. Earlier Remaining Scope below is historical Round59.

A51's retained driver and public control producer remain pending. Positive
installed control/active-shutdown integration requires its stable original owner
and actual handshake publication. Trusted generation/profile/credential entry,
Run creation, artifact/current-validation producers, detailed Diff, restore/
upgrade and remaining C/G3/G4/G5 gates remain open. This round adds no public
schema/capability, paid request or replacement distribution. Round 58 is 60a5aef.
