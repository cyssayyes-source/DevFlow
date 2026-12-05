# Run actions and guidance (Round 30)

The reusable RunActionsPanel and workspace-owned RunActionsModel now consume the
existing fixed control bridge for pause, continue, cancel, retry-as-new-Run,
recovery recheck and guidance. They use frozen API request bodies, current Run
version/pause generation and independent idempotency keys. The component is not
mounted against local Workbench identities; production run.control is still
unpublished and main does not bind that capability.

Cancellation remains available for a known nonterminal Run even if its snapshot
is stale or storage/recovery blocks execution. Availability represents the
control transport, never execution admission. Continue cannot bypass recovering
or recovery_required. Retry displays the separate new Run identity without
changing or reopening the original Run.

The model survives panel remounts. Duplicate in-flight requests coalesce; unknown
requests retain frozen original key/body and disable replacement submissions or
draft edits. Retrying an unknown request preserves uncertainty if main reports
that the retry was not sent. Accepted requests retain their drafts until a fresh
snapshot reaches the receipt's Run version and event sequence. There are at most
64 retained entries; unknown work is never evicted. Transport failures expose
only fixed public codes.

Guidance preserves whitespace and enforces both 16,384 Unicode code points and
65,536 bytes for its UTF-8 JSON envelope without truncation. The panel reports
received/applied counters from the authoritative snapshot, retains rejected
drafts and uses existing themes, translation and Lucide controls.

Verification from desktop:

```powershell
npm run build:desktop
node --test tests/run-actions.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs
node tests/run-actions.browser.mjs
```

Build and all 54 focused tests pass without skips. Actual Edge validates every
recorded request and accepted receipt with the frozen codec, exercises unknown
request/remount/retry, receipt confirmation, separate retry identity, stale
cancellation and unavailable controls. Inspected desktop/mobile/dark screenshots
are output/playwright/run-actions-*.png and have no overflow. The initial browser
fixture wrapped cancel/recover receipts incorrectly; fixing the fixture to the
frozen direct Run DTO and rerunning the full check passed.

These are component and boundary checks. They do not establish a public control
handler, actual input application or safe active-Run shutdown. Recovery
resolve_call/finish_failed, product discovery/creation, detailed Diff and
installer/upgrade are still separate open items.
