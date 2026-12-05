# Session C: Authenticated HTTP/SSE Transport

Date: 2026-12-05 (Asia/Shanghai).

This increment implements an independently testable C4 transport component in
`src/main/backend/httpTransport.ts`. It is not wired into Electron IPC, preload
or the workbench. It does not complete C4, C5, C6 or the integrated T14/T20 gates.

## Delivered Boundary

`BackendHttpTransport` accepts a trusted main-process `BackendBinding` containing
only a literal loopback host (`127.0.0.1` or `[::1]`), port and bearer token. The
caller must obtain that binding from the verified startup protocol. No arbitrary
URL, renderer-supplied headers, credential reference or process path is accepted.
Binding and token are private ECMAScript fields; disconnect clears the stored
token and aborts all active HTTP/SSE operations.

The immutable route map contains exactly the 19 operations in frozen HTTP v2.
Parameters are operation-specific, identifiers cannot escape paths, and cursors
are query-encoded. Commands use the caller's stable idempotency key and fixed
`X-DevFlow-HITL-Version: 1`; the transport never invents a new key or retries a
mutation after failure. Authentication is added only by the main process.
Redirects are rejected, cookies are omitted and responses are not cached.

The mandatory `BackendContractCodec` dependency must implement strict JSON
decoding, complete v2 request/response schemas, response invariants and event
semantics. It has no permissive default. Local routing checks are only additional
transport checks; they do not claim to implement those schemas. The test codec
is explicitly test-only and is not exported by production code.

HTTP bodies use fatal UTF-8 decoding, bounded response reads and explicit content
types. Limits include request bytes, response bytes, concurrency and deadlines.
Server errors are returned as `BackendHttpError` with their validated status/body,
including 410 cursor-expiry details and 503 health facts. Transport failures expose
stable codes without fetch diagnostics, request headers or startup secrets.

`streamEvents` uses one reader with a synchronous consumer. Large network chunks
are sliced before bounded SSE decoding; each event is decoded and validated before
delivery. Foreign Run envelopes are rejected. Header wait and stream idle wait are
bounded; abort, EOF, protocol errors and consumer failures release reader locks,
timers and external abort listeners. The transport does not buffer an unbounded
event queue, infer business state from EOF, reconnect or retry automatically.

Default limits are 15 seconds per HTTP request/header wait, 45 seconds SSE idle,
1 MiB request JSON, 4 MiB response JSON and 8 simultaneous operations. Configuration
has hard ceilings. Existing SSE line/frame limits continue to apply. Disconnect
only cancels transport; it is never evidence of Run cancellation or safe app exit.

## Integration Gates

1. A/C must publish and verify K7 startup identity, transient authentication,
   protocol/capability negotiation and managed shutdown before a production
   binding can be constructed. No handshake fields were invented in this change.
2. C must supply a full frozen-contract codec, including duplicate JSON key,
   invalid scalar, unsafe counter, provenance and snapshot semantic checks. The
   production codec is a required constructor dependency, not an optional check.
3. The main-process broker must validate sender/frame/origin, resource ownership
   and current health/capabilities before exposing individual typed commands.
   This transport is not itself an IPC handler or an authorization grant.
4. C4's subscription owner must take a consistent snapshot before SSE, use
   `RunEventCursor`, and refresh on gaps/410/protocol changes. Reconnect belongs to
   that owner so no stale subscription can race a newer projection.
5. K6 authenticated projection content reads remain unpublished. No arbitrary
   artifact, raw-content or filesystem read route was added. C5 must consume the
   eventual published projection API and actual A runtime receipts.
6. C6 requires A runtime shutdown evidence and B writer-drain evidence. Closing
   this transport does not stop processes or prove safe termination.

## Verification

From `desktop/`:

```powershell
npm run build:electron
node --test tests/backend-http.test.mjs
npm run build:desktop
node --test tests/backend-http.test.mjs tests/run-transport.test.mjs tests/provider-connection.test.mjs
```

The focused transport suite has 24 passing tests, no skips. It checks the route
map against frozen OpenAPI v2 and exercises a real local HTTP server using native
fetch. Additional deterministic cases cover rejected binding/URL/header inputs,
byte limits, wrong media/UTF-8/JSON, required codec failures, command idempotency,
410 facts, redirect cancellation, request/stream deadlines, concurrency,
disconnect, Unicode chunks, oversized frames, foreign events and reader/listener
cleanup. No external model, real credential or product backend is involved.

`npm run build:desktop` passed, including the renderer production build and
Electron/preload TypeScript compilation. The combined transport, cursor/SSE and
provider-probe regression suite passed 66 tests with no skips. These tests prove
the transport boundary, not Electron IPC, full contract-codec correctness or
backend/UI end-to-end behavior.
