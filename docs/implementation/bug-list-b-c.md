# B / C Bug Intake

## Write Ownership

Created by the bugfix chat at the user's request on 2026-12-07. After this
initialization, only chats B and C may edit this file. A1, A2 and the bugfix chat
read it without modifying it. B and C coordinate edits to avoid concurrent
writes. This is an intake list, not permission to change another owner's code.

The bugfix chat records its work in [bugfix-tracker.md](bugfix-tracker.md).
Reporters update this list from the linked evidence after accepting a fix.
Use stable IDs and record reproduced behavior separately from static findings.
Include authorized paths, current writer, exact verification and final commit;
preserve failed runs rather than replacing them with later successes.

C workflow update from the user on 2026-12-07: C fixes simple bugs directly and
records complex bugs in this list, without directly messaging the bugfix chat.
Previously assigned C-BUG-002/003 stay with their current implementation owner
until its work is handed back; C does not edit those repair areas concurrently.

## Items

| ID | Defect | Status | Implementation Owner / Evidence |
| --- | --- | --- | --- |
| B-BUG-001 | Pause after verify_tool_group returns interrupts original observation accounting and leaves an unknown graph segment | Open; narrow reproduction in progress | A2 sole writer; [bugfix-observation-pause.md](bugfix-observation-pause.md); original failures 71.351s / 139.326s; B88 `614e294` is only the earlier-window positive case |
| B-BUG-002 | Retry decision does not bind its supplied step/outcome to the actual active retry_gate checkpoint | In progress; static finding | Bugfix chat; A65 active adapter/coordinator proof, followed by exact transaction comparison |
| B-BUG-003 | Corrupt internal input receipt JSON escapes as caller ContractError / HTTP 422 | Closed; A1 accepted | Included in A64 `48f163b`; original duplicate-key probe took 11.408s; source faults now retain storage classification |
| C-BUG-001 | Electron ESM top-level whenReady await prevents native test startup | Closed; C confirmed actual native window opens | Included in C78 `c98d735`; main() entry fix |
| C-BUG-002 | Native test assertion failure can exit with code zero | Open; preliminary patch incomplete | Bugfix chat; only `desktop/tests/native-generation-dialog.electron.mjs`; finally still calls app.quit before catch; preserve 120s timeout and assertions |
| C-BUG-003 | Windows native confirmation truncates required digest lines and oversized summaries are not bounded by visible height | Open; presentation patch incomplete | Bugfix chat; `generationConfirmationOptions` in `desktop/src/main/backend/generationBroker.ts` and focused broker tests; no grant/secret/wire changes |

## Current Coordination

- B88 transfer includes `runtime/agent_ledger.py`,
  `tests/agent/test_tool_control_driver.py`, focused observation tests, and only
  `ToolCycleService.progress_check` in `runtime/tool_cycle.py` if required.
  Preserve unknown-state, source, mapping and approval checks.
- C80 may edit generationBroker context types and prepare/current selection
  validation. The bugfix chat owns only its presentation helper for C-BUG-003;
  these nonoverlapping edits must preserve each other's changes.
- C-BUG-002 requires nonzero failure propagation through cleanup. No actual
  native UI run is requested from the bugfix chat.
- C-BUG-003 requires complete values or refusal before credential access.
  Character count alone does not prove native readability. Do not mark it
  closed solely from string formatting tests.
