# C98 Logical Run Request Consumer

Date: 2026-12-08.

Consumes A85 `6773cf7` and frozen contract release 2.10.0's independent
`logical-run.v1` creation document. `LogicalRunCodec` provides pure validation,
canonical UTF-8 encoding and immutable decoding. `CreateLogicalRunRequest` has
an explicit `loop_only.v1` positive safe-integer maximum, required configuration
reference, exact model/provider/API pair and optional ordered source IDs. It has
no budget, deadline, credential, caller-selected profile or tool permissions.

The codec reuses the existing strict JSON parser, AJV local schema registry and
canonical serializer. It never coerces/defaults values, invokes getters or returns
rejected input in errors. Wire integers reject fractional/exponent spellings even
when JavaScript would round them to a whole number. The original 128 KiB request
bound includes whitespace and escaping; invalid UTF-8, duplicate/escaped duplicate
keys, unsafe numbers and non-JSON objects are rejected. Decoded documents are
deeply frozen. Encoding does not mutate the caller's original object.

`generate-logical-run-contracts.mjs` pins the released schema, its Python codec,
frozen v2 model/text schemas and shared validation semantics. It is included in
both desktop contract generation and check commands, making this the ninth
desktop contract bundle. No dependency or frozen backend schema was changed.

## Verification

Exact source/test paths were archived through a private Git index into
`.local/c98-staged-source`; unrelated backend, telemetry and superseded native
dialog changes were excluded. This directory contains a node_modules junction;
never recursively delete through it.

```text
npm run build:desktop
  Full renderer/main/preload types, Vite, nine contract bundles and model manifest passed.
node --test tests/logical-run-codec.test.mjs tests/accounting-codec.test.mjs tests/generation-codec.test.mjs
  23 tests, 6.804s, all passed, no skips.
```

Seven new tests cover original text/source ordering, provider/API/configuration
binding, minimum and maximum exact loops, full request bytes, missing versus
empty sources, sanitised errors and old/new mutual refusal. A read-only Python
oracle calls the actual released decoder and encoder for more than 90 positive
and negative documents; acceptance, retained data and canonical bytes all match.
Existing accounting and generation regressions passed in the same invocation.
No failed test invocation or independent review is claimed this round. Vite's
existing chunk-size warning remains.

## Remaining Integration

This is the published request document, not a new HTTP route, IPC, capability,
prepared summary, execution grant or observation projection. The old
desktop-generation.v1 envelope retains its 16 KiB/legacy-budget contract and
rejects this request; it is not silently widened. No renderer request is routed
to the internal RunService. C96's saved maxLoops remains a local preference until
the original future Send request binds it through the released lifecycle.

A85 explicitly leaves public prepare/send/observation and production Owner
selection to subsequent releases. Current profiles, secrets, original unknown
receipts and old Run histories are unchanged. The C97 application-directory
artifact is not rebuilt by this round. No UI, real key, network/paid request,
installer, registry write or cross-chat message occurred. Installer scope remains
the previously pending user choice. Full C/G3/G4/G5 stays active.
