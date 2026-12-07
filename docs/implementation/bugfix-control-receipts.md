# C-BUG-004: Interaction Receipt Correlation

## Status And Ownership

Fixed by the B/C bugfix chat on 2026-12-07; verified and released to C for
integration. No stage or commit operation was performed. No command remains
running. The reporter-owned B/C intake file was not edited.

Only these code/test paths were changed:
- `desktop/src/main/backend/controlBroker.ts`
- `desktop/tests/run-control.test.mjs`
- `desktop/tests/run-control-ipc.test.mjs`

C's in-progress generation/Send feature and all backend runtime paths were
left unchanged. No real credentials, SDK/network calls or paid requests were used.

## Reproduction

RunControlBroker validated response schema and Run/workspace/session identity,
but not the original interaction request. Same-Run receipts for a different
question/approval, revision, answer disposition/values or approval decision
were reported accepted. Each adversarial fixture first passes the existing
FrozenV2 response codec, isolating the missing request correlation.

Before the fix, all seven new cases failed in 2.9007463s: actual accepted,
expected unknown/BACKEND_INVALID_RESPONSE.

```powershell
node --test --test-name-pattern='same-Run .* mismatch' tests/run-control.test.mjs
```

## Change

After existing response validation, answer receipts must match the original
question ID, revision, disposition and submitted values. Canonical comparison
ignores object key ordering but preserves arrays, false, zero and all values.
Approval receipts must match the original approval ID, revision and decision.
Mismatches retain unknown/BACKEND_INVALID_RESPONSE; replacement keys remain
blocked, and only the original request can resolve its outcome.

The denial fixture now returns a denied receipt instead of an unrelated
approved receipt. The renderer-reload IPC case now completes with a receipt for
the original retained numeric/boolean answer, never the replacement draft.

## Verification

From `desktop/`:

```powershell
node node_modules/typescript/bin/tsc --ignoreConfig --target ES2022 --lib ES2022,DOM --module NodeNext --moduleResolution NodeNext --rootDir src --outDir dist/electron --types node --strict --noUnusedLocals --noUnusedParameters --noFallthroughCasesInSwitch --skipLibCheck src/main/backend/controlBroker.ts
node --test tests/run-control.test.mjs tests/run-control-ipc.test.mjs tests/human-interaction.test.mjs
```

Strict module/dependency compilation passed. Final tests: 83 passed, zero
failed/skipped, 4.0311118s. Scoped git diff --check passed.

Full main compilation was attempted and failed at the concurrent generation
feature: generationIpc.ts:103 lacks required showMessageBox, and :266 calls
NativeDesktopAgent.start before that method exists. These are outside this
fix; full-application build success is not claimed.

Intermediate verification is retained: 81/82 passed in 4.6844764s before fixing
the denial receipt fixture. A proposed input-kind case was then rejected by
the existing schema before reaching the broker (83/84 in 4.7723159s); it was
removed from the list of schema-valid correlation counterexamples.

Verified whole-file SHA256:
- controlBroker.ts: `4c052330ac9e476981b97126ef5ba75b0f7b1ba94a68dc8efef75178ba911641`
- run-control.test.mjs: `25ef0b425e0c9a8913d7844eb5ded09ec40f05d184c92addefd9c382a642c896`
- run-control-ipc.test.mjs: `a02b3edba05ee5ad1420f4538ef9d3b7656adb51d4ebacae9e69f8963cca3439`
