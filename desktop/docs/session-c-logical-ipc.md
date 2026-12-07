# C104: Logical Generation IPC

Date: 2026-12-08. Consumes C103 `4bdc322` and the existing stable logical wire.

## Delivered

`LogicalGenerationIpc` shares the original fixed IPC channel, retained attempt,
profile journal, authenticated Workspace/Session selection and credential
implementation with legacy IPC. It constructs desktop-generation.v2 and
logical-run.v1 requests from the exact maxLoops input. It accepts no budget,
renderer root identity, endpoint transport, secret or confirmation document.
Old confirm-run remains refused with GENERATION_SEND_REQUIRED. Send uses the
original main-held prepared intent without a modal.

Only explicit loop_only.v1 profile records enter logical Send selection. A
valid replayed budget registration remains a visible mutation without becoming
execution authority. Attempt persistence precedes preparation, start and
credential access. Lost replies retain the same request fingerprint and intent;
restart only restores original receipt lookup, never secret access or dispatch.
Storage faults remain sticky. Invalid input is rejected before preparation or
credential access, including unsafe numbers at the existing JSON guard.

The shared production bridge input now exposes maxLoops. The legacy IPC class
still accepts its original budget input for existing consumers. This round
does not change ApplicationBackend, main composition, launcher or composer.

## Verification

The isolated tree includes committed dependencies and only the three C source
and test paths. Other owners' changes and superseded native-dialog edits were
excluded. Final verified source tree:
`a47bf015294cb9cbb87283d3a6318fd194cd4039`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/logical-generation-ipc.test.mjs tests/generation-ipc.test.mjs tests/logical-desktop-agent.test.mjs
```

Full build and source-pinned contract checks passed. Vite reports its existing
large-chunk advisory. All 70 tests passed in 3.932s, no skips: 11 new logical IPC
cases and 59 existing agent/IPC cases. Coverage includes exact limits for both
runtime provider families, no legacy-budget conversion, original authenticated
selection, navigation/connection changes, encrypted attempt/profile restart,
lost prepare/confirm replies, durable write barriers and saved API Key reuse.
Keys are fake; encrypted test storage is AES-GCM rather than Windows safeStorage.

The first combined run passed 68/70 in 5.473s. Both failures were new fixture
expectations: unsafe numbers are rejected by the JSON guard before the codec
and map to GENERATION_REQUEST_FAILED; retry after a storage fault continues to
return GENERATION_ATTEMPT_STORAGE_FAILED. Only those assertions were corrected.
No production guard was weakened. All command sessions and test sockets ended.

## Remaining

A91 `40151b4` was published during this round. Its explicit
--desktop-logical-agent startup and independently declared v2 capabilities can
now be consumed by ApplicationBackend/main, then the maxLoops composer. They
are not wired by this commit. The verified distribution remains C97. Installed
active lifecycle, installer scope and full C/G3/G4/G5 remain open.

No real secret, paid request, package replacement or cross-chat message.
The isolated source contains a node_modules junction; do not recursively delete
through it.
