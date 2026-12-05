# Recovery assessment view (Round 31)

RunRecoveryPanel consumes the frozen RecoveryRequest through the existing
recoverRun bridge. It supports resolve_call with the published not_started,
completed, stopped and unknown judgments, plus finish_failed as a termination
intent. Human judgments, evidence IDs and explanations do not become machine
verification or a new local Run/tool status. Accepted receipts remain pending
until a fresh authoritative snapshot reaches their revision.

The same workspace-owned RunActionsModel retains recheck and assessment requests
in a single recovery entry. An unknown recheck cannot be replaced by assessment
or termination. Unknown requests keep the original frozen key/body, including
the evidence_refs array, across remounts and newer snapshots. A retry that is not
sent cannot erase the original uncertainty. Duplicate in-flight actions coalesce.

Call selection includes only started/unknown calls from the validated snapshot
or a tools page bound to the same Run/version/event sequence. The existing
main-owned pager supports later pages without exposing cursors. Selecting a call
retains its source identity; a newer snapshot requires explicit reselection.
Drafts and original summaries remain visible and escaped. New recovery commands
require a fresh recovery-state snapshot and the control capability.

Evidence IDs are entered separately, preserve original spelling and must be
1..32 distinct valid IDs. Explanations retain whitespace and are bounded to
16,384 Unicode code points; the complete JSON body is also limited to 65,536
UTF-8 bytes. Oversized drafts are not truncated. Failed or rejected submissions
retain their values, and the shared 64-entry request bound still applies.

Verification from desktop:

```powershell
npm run build:desktop
node --test tests/run-recovery.test.mjs tests/run-actions.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs tests/run-pages.test.mjs
node tests/run-recovery.browser.mjs
```

Build and all 79 focused tests pass without skips. Actual Edge verifies frozen
request/accepted-receipt parity, reference controls, later-page call selection,
escaped content, unknown retry/remount, receipt confirmation, rejected drafts,
snapshot changes, stale gating and termination intent. Inspected screenshots in
output/playwright/run-recovery-*.png cover desktop, 375px mobile and dark Chinese
layouts without overflow. The first browser navigation timed out during cold
Vite dependency optimization; the complete rerun passed. The browser's initial
unknown-message expectation was also corrected to the existing translation.

A confirmed there is no published recovery-evidence discovery API, Diff or
validation-body binding, or upgrade entry yet. Evidence IDs are therefore manual
fixture inputs, not trusted selections. A must verify same-Run ownership, type,
source and applicability at the actual server boundary. Production run.control
remains unpublished/unbound and this component is not mounted against local
Workbench IDs. No test here proves a real recovery disposition, released claim,
Run terminal state or active execution shutdown. Prior packages and the installed
backend were not rebuilt.
