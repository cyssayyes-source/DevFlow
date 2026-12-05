# Session C: Frozen V2 Desktop Contract Codec

Date: 2026-12-05 (Asia/Shanghai).

This C4 increment supplies `FrozenV2BackendContractCodec`, the production codec
required by `BackendHttpTransport`. It closes the missing codec dependency in
the earlier transport handoff. It does not wire Electron IPC, preload or UI and
does not declare the integrated desktop workflow complete.

## Implementation

- `contractCodec.ts` compiles local JSON Schema draft 2020-12 validators with
  AJV 8.20.0 and ajv-formats 3.0.1. Every frozen HTTP v2 operation has its exact
  request schema, parameter locations, declared response statuses and error
  fallback. All 27 event variants receive full schema validation before semantic
  checks. Coercion, default insertion, removal of extra fields and remote schema
  loading are disabled.
- `contractSemantics.ts` mirrors the public checks in `contracts/api.py`,
  `events.py`, `questions.py` and `validation.py`: Run input watermarks and final
  results; Session ownership; message provenance and Unicode offsets; contiguous
  input pages; pending questions and approvals; source/context binding; budget
  relations; tool-review identity; validation records; projection/source identity;
  legal event transitions and SSE envelope identity.
- `contractJson.ts` uses jsonc-parser 3.3.1 with comments, trailing commas and
  empty content disabled. Its visitor checks all duplicate keys, decoded Unicode
  scalars and depth before native JSON decoding. lossless-json 4.3.4 supplies
  numeric representability checks. Equal duplicate values are rejected as well.
  Native decoded/IPC values are checked without invoking getters and cannot
  contain cycles, class instances, sparse arrays or hidden/symbol properties.
- The decoder ceiling is 4 MiB, 100,000 nodes and 64 levels. Numeric values must
  remain within JavaScript's safe integer magnitude; textual numbers that would
  overflow, underflow or lose significant digits are rejected. These desktop
  limits are intentionally stricter than Python's general JSON decoder.
- `scripts/generate-backend-contracts.mjs` selects only the 11 schemas recorded in
  frozen release `2.0.0`; unrelated unpublished schemas are excluded. It emits
  the local schema bundle and normalized operation metadata. Source hashes also
  cover the Python semantic validators, so semantic changes require an explicit
  parity review before regeneration. `build:electron` checks freshness and never
  silently regenerates the bundle. Hashes and comparisons normalize CRLF/LF so
  Git's Windows checkout conversion does not produce false freshness failures.

The only runtime dependency additions are the four exact versions above. Schema
copies are generated; no files under `contracts/` were edited. Broad generated
TypeScript DTOs were not added. Internal semantic views are used only after
their full wire schema has passed.

## Verification

From `desktop/`:

```powershell
npm run contracts:generate
npm run contracts:check
npm run build:desktop
node --test tests/backend-codec.test.mjs tests/backend-http.test.mjs tests/run-transport.test.mjs tests/provider-connection.test.mjs
```

The codec suite passes 20 tests. It imports authoritative fixtures using the
repository's Python test functions: 19 HTTP operations and 27 events. A read-only
Python oracle independently checks a 406-case request/response/event corpus and
39 semantic counterexamples. Further cases cover duplicate keys, unsafe numbers,
surrogates, parser resource limits, undeclared statuses, raw/private fields,
schema reference injection and production-codec transport integration.

The oracle uses `.venv-contracts` when present, with UTF-8 forced on its pipes.
`DEVFLOW_CONTRACT_PYTHON` can select an installed Python with the project's
contract dependencies. This is a test dependency only; desktop validation does
not invoke Python at runtime.

`npm run build:desktop` passes, including the renderer build, bundle-freshness
check and Electron/preload compilation. The combined codec, transport,
cursor/SSE and provider-probe regression suite passes 86 tests with no skips.

## Remaining Integration Gates

Startup identity/authentication and capability negotiation still need K7's
published backend binding. Main-process sender/resource authorization and
snapshot/subscription ownership remain mandatory before IPC is exposed. K6
projection-content routes are not invented by this codec.

This codec validates wire facts, not transaction-time admission, answer expiry,
current authorization, request/response resource ownership or dynamic answer
values against a currently authoritative question. Those checks belong to the
runtime and the subscription/command owner. A syntactically valid response does
not prove task success, safe cancellation or managed shutdown.
