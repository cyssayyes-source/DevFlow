# C5 question and approval consumer

Date: 2026-12-06 (Asia/Shanghai).

`HumanInteractionPanel` consumes the main-validated frozen v2 RunSnapshot and
question-v1/ApprovalReview projections. `HumanInteractionModel` belongs to the
workspace view, not to a modal or individual component mount. The caller must
keep that model alive across navigation and supply the selected Run state plus
the actually negotiated control capability. Product main remains unbound while
A's public Run APIs are being integrated.

Question fields use the published bounded schema only: text, enum, multiselect,
boolean and numeric values. No field receives an implicit answer. AJV validates
the immutable response schema locally; encoded command bodies are capped at
65536 bytes. The backend still owns authoritative validation, expiry and admission.
Skip is an explicit command only when allow_skip is true. Pause is displayed
independently; an answer or approval never invokes continue.

Drafts and requests bind Run, interaction ID, revision and version. A failed or
conflicting request retains its draft. An unknown outcome locks editing and
retains the exact request body and idempotency key for explicit retry, including
after panel remount or a newer interaction. Old uncertain requests remain visible
for the same selected Run. No retry is redirected to another target. Accepted
receipts do not update Run facts; accepted drafts can be released only after a
fresh authoritative interaction change. Retention is capped at 32 entries and
never silently evicts uncertain or rejected drafts. Drafts are memory-only;
renderer/process crash persistence is not claimed by this component.

Approval shows the redacted typed argument leaves, permissions, cwd, policy and
binding digests. Text is rendered as text, never HTML or executable arguments.
Reference-mode arguments cannot be approved until a future authenticated content
consumer has loaded their complete verified projection. Denial stays available
when the current backend state permits a decision. Recovery, stale state, wrong
selection and unavailable control capability block new submissions.

Validation:

```powershell
npm run build:desktop
node --test tests/backend-codec.test.mjs tests/human-interaction.test.mjs tests/run-control.test.mjs tests/run-control-ipc.test.mjs
$env:DEVFLOW_PLAYWRIGHT_MODULE = 'D:/CodexDownloads/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright'
$env:DEVFLOW_BROWSER_CHANNEL = 'msedge'
node tests/human-interaction.browser.mjs
```

The desktop build and 70 component/codec/IPC tests pass. Real Edge checks cover
all fields, invalid answers, false/zero, remount and unknown retry, independent
pause, reference/recovery gates, escaped text, English/Chinese, 1365px desktop,
375px mobile and dark theme. Screenshots are in `output/playwright/human-interaction-*`.
This is contract-fixture UI evidence, not the pending real backend HITL workflow.
The existing Python parity suite was rerun after A's type-only API validator
change; only its generated source fingerprint changed.

An isolated review page can be started with
`node tests/human-interaction.browser.mjs --serve`; it prints its loopback URL.
The test page and its injected fixtures are outside the production build.
