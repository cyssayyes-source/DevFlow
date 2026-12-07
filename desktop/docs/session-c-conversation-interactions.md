# C84 Conversation Interactions

PersistentWorkbench now presents original questions and tool approvals directly
above the conversation input. The region appears when the existing interaction
model has a current or unresolved interaction. It uses the existing workbench
surface, typography and controls; its bounded scroll area leaves the draft
visible on short and narrow windows. Empty regions take no space. Single-choice
question fields expose their options as labeled radios instead of a select.

The original HumanInteractionModel remains outside this presentation region.
Session switching, local-history navigation, capability withdrawal and reload
retain the same drafts and command identities. No new approval authority, native
dialog, command schema or generation path is introduced. Reference approvals
still require complete verified arguments and main's original review binding.
Unknown command results still reuse their original request/body/key.

## Verification

Only the C hunks were archived to .local/c84-staged-source. The concurrent
ModelSelector/Provider editor and CSS changes were excluded. Seven bundle checks,
main TypeScript and renderer TypeScript passed. The existing actual Edge
workbench-controls.browser.mjs and human-interaction.browser.mjs both passed,
including the original command broker and contract-valid fixtures.

New layout assertions prove the interaction region is outside conversation
history and above the draft, input remains in the viewport, long content scrolls
and no horizontal overflow occurs at 1365x1000, 375x812 and 1280x600. Screenshots
for desktop question, mobile light/dark and reference approval were inspected.
Single-choice radio input, full question submission, preserved original unknown
retry, reference verification failure/reload, literal untrusted text, separate
recovery capability and actual page reload all retain the prior assertions.
No test failure occurred. Vite reported the existing large-bundle advisory.

The browser fixture now accepts --serve for an isolated interactive preview;
this mode explicitly enables its fake control capability. Its backend transport
always returns an unknown fixture result and never launches a Provider or tool.
Syntax and renderer type checks passed after adding this preview branch. A fresh
Edge page selected the question and verified its radios in the dock. Preview is
running at http://127.0.0.1:58327/tests/ui/workbench-controls.html, process 37076.
Other test browsers and servers exited. The preview is not the installed app.

Screenshots are under .local/c84-staged-source/output/playwright, with names
workbench-interaction-dock-desktop.png, workbench-interaction-dock-mobile.png,
workbench-interaction-dock-dark-mobile.png and
workbench-interaction-approval-desktop.png.

## Remaining Delivery

The new generation Send control still awaits genuine loop-only wire, selected
model/main configuration integration and normal active startup. C83 9551c94
supplies the encrypted credential source; it does not complete those dependencies.
C-BUG-003's replacement production acceptance remains pending. No paid request,
actual credential read, distribution rebuild or installed acceptance occurred.
