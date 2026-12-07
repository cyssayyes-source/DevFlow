# C91 Published Accounting Document Consumer

Date: 2026-12-08 (Asia/Shanghai).

Baselines: A74 `cc47307` publishes `run-accounting.v1`; A75 `ce7b744`
publishes `accounting-events.v1`. C90 is `45ec072`. These are independent
documents, not a public observation endpoint or a replacement RunSnapshot.

The desktop now has readonly TypeScript document types and an AccountingCodec
for RunAccounting and AccountingEvent. The generated bundle pins the released
schemas, Python semantic sources and shared schema dependencies. Normal desktop
contract generation/checks include this eighth bundle. There is no capability
constant, transport, IPC, renderer binding or storage-append API in this change.

The codec preserves the sole max_loops limit, separate logical-step and actual
attempt counters, original usage/reservations, measurement quality, fractional
seconds and limits_ref. It checks the published logical-step ceiling and exact
event/payload Run identity. It does not infer a token/time budget, refund logical
steps after retry, invent measurement quality, combine observation snapshots or
compare accounting revisions that the published document does not contain.

Bounded strict JSON parsing reuses the existing implementation. Counter wire
spellings must be integers, including nested payload counters and event metadata;
only consumed/reserved active_seconds allow fractions/exponents. Schema checks
never coerce fields or apply defaults. Decoded descendants are frozen and input
objects are not modified. Failures contain only a fixed local error code.

The existing desktop policy also rejects lossy numeric spellings, overflow and
underflow before JavaScript can round them silently. This is stricter than
Python's general float parser for noncanonical third-party spellings. The Python
oracle comparison covers published schema/semantic cases and representable
seconds. No cross-language canonical-byte or signature equivalence is claimed:
Python and JavaScript can serialize integral floats/exponents differently.

## Verification

An independent index/source at `.local/c91-staged-source` used tested source tree
`f45559999836fa8206e71c3637aeeaf3b0577b20`, excluding unrelated shared edits and
superseded native-dialog repairs. Its node_modules is a junction; never recursively
delete through it.

```text
npm run build:electron
  Main/preload TypeScript and all eight contract bundles passed.
node --test tests/accounting-codec.test.mjs tests/backend-codec.test.mjs tests/generation-codec.test.mjs tests/profiles-codec.test.mjs
  44 tests, 10.590s, passed; zero failures/cancellations/skips.
```

The eight new tests use the actual released Python fixtures/decoders and over
200 positive/negative document variants. They cover safe-integer ceilings,
counter lexical types, fractional time, closed shapes, duplicate/escaped keys,
malformed UTF-8, exact padded byte limits, event identity, immutable output and
accessor refusal without invoking getters. The old v2 codec still accepts its
own lifecycle event and rejects the new accounting event; the new codec rejects
that old lifecycle event. Existing frozen API, generation and profile tests pass.

The first generator invocation failed because the initial path incorrectly
assumed `contracts/schemas/v1/common.schema.json`; v1's physical file is actually
`contracts/schemas/common.schema.json`. The generator path was corrected before
the successful build/test run. No contract or parsing rule was relaxed. There
was no production test failure, independent agent review or UI change in C91.

No credentials, model HTTP, paid call, backend runtime mutation, installed
package or capability changed. Public loop-only creation/observation,
Gateway/finalization and installed active lifecycle remain pending. The normal
startup path remains metadata-only and Send stays disabled pending that actual
wire. The overall C/G3/G4/G5 goal is not complete.
