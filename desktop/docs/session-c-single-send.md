# C108: Workbench Single Send

The persistent workbench now submits a new task through the existing
`sendGenerationRun` bridge. It synchronizes the selected non-secret model
configuration, obtains the original authenticated Workspace/Session selection,
and sends the exact draft and configured `maxLoops` once. It never constructs
legacy budgets, calls renderer prepare/confirm methods, reads credentials, or
opens a native confirmation dialog. Original main IPC/agent/vault owners retain
prepare, the durable attempt latch, one credential upload and secretless resolve.

`GenerationSendModel` and its `GenerationHistoryModel` remain owned by Workbench
across panel remounts. It retains each original request and treats lost IPC
acknowledgement as uncertain. Reloaded unknown attempts come from main history;
they cannot authorize a replacement Send. Explicit query uses the original
handle. An observed creation receipt selects its Run, while the snapshot supplies
current state. Restored receipts can open the Run but cannot clear a draft whose
original sent text is unavailable. Newer edits and another conversation's drafts
are retained. Receipt delivery is applied only once.

Real selection/configuration/availability/archive/current-Run changes invalidate
main selection through C107 before another Send. Re-selecting the same chat does
not clear the context. Model configuration is installed in a layout effect and
its state is subscribed by the Send owner. An active Session current Run blocks
new-task creation even when viewing a terminal historical Run. New creation
receipts wait for the Session current-Run read before enabling another task.

Production configuration/history gates use the two v2 capabilities. Observation
accepts the independently declared logical or original legacy reader. The
existing guidance and composer-above HITL surfaces retain their contracts. This
round does not expand provider adapters: existing settings/vault mapping is
reused, and the currently supported runtime families remain explicit. Catalog
entries alone do not prove generation support for every provider.

## Verification

An isolated Git tree excluded unrelated owner changes and superseded native
dialog edits. Full `npm run build:desktop` passed, including all generated
contract checks and both TypeScript builds. 104 distinct selected Node cases
have passing evidence: 46 unchanged generation IPC/configuration cases in the
earlier 75-case run (3.803s), 28 unchanged action/HITL cases in the 58-case run
(4.995s), and the final 30 Send/history/logical-IPC cases (5.308s), all no-skip.
The latter includes the actual renderer owner -> original LogicalGenerationIpc
-> original LogicalDesktopAgent path: metadata registration, exact maxLoops=13,
one fake credential read/upload, lost response and original resolve. No network
model request or real secret was used.

Actual Edge browser runs passed for `generation-send.browser.mjs`,
`generation-configuration.browser.mjs` and `generation-history.browser.mjs`.
They cover automatic metadata synchronization, one Send, unknown-result reload,
original resolution, preserved changed drafts, late conversation results,
same-conversation reselect, legacy history observation, nullable strict loop
settings, target-bound vault metadata, corrupt local settings and capability
withdrawal. Desktop, 390px mobile and dark screenshots were inspected; no
horizontal overflow or composer overlap was observed. Screenshots are under
the isolated tree's `output/playwright/`.

Earlier failures remain recorded: the first build found a nullable-context
guard; the browser first lacked the isolated Python fixture path, then rejected
a test snapshot that incorrectly copied historical receipt counters into current
state. The next locator selected a hidden history label. All were corrected
without weakening production validation. Screenshot review additionally found
same-chat reselect cleared the generation context; it was fixed and given a
permanent browser assertion. Restored-receipt handling was strengthened to open
the task while leaving unproven draft text intact.

## Remaining Acceptance

This is source UI/main integration, not installed Electron acceptance or a new
distribution. The verified package remains C97. Next acceptance must exercise
the current source composition and packaged lifecycle without real credentials
or paid requests, including selected sessions outside the currently displayed
catalog page, terminal-to-new-task transitions and actual installed controls.
Provider families beyond the supported runtime adapters, installer scope and
the broader C/G3/G4/G5 gates remain open. A92/A93 internal optional write/process
bindings do not alter the A91 read-only production mode used by this UI.
