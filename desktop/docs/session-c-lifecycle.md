# Desktop lifecycle consumer

Date: 2026-12-06. These main-process components consume A's independent
`desktop-v1` candidate. They do not launch a backend, establish an OS single
instance lock, reconcile Runs or prove real process/writer drainage.

## Construction

`StartupHandshake(supportedVersions, requiredCapabilities)` creates fresh random
launch identity and a 32-byte hex secret. `exchange({input, output, verifyChild},
options)` writes exactly one framed startup document to the launcher's dedicated
input pipe and reads exactly one listening frame from the original output pipe.
The launcher must supply its owned child/process-handle verification, before and
after I/O. It must select the trusted executable, arguments and data directory;
none of these inputs come from renderer. The client cannot establish OS handle
ownership from a PID or a boolean received over IPC.

Each frame uses a 4-byte big-endian length and 1..16,384 UTF-8 bytes. Both write
completion and output EOF are required. Partial frames, second frames, trailing
bytes, invalid UTF-8, duplicate JSON members, timeout and cancellation fail closed
and release both pipes. The default handshake deadline is 10 seconds. The client
verifies launch identity, every separate version/capability decision and the
domain-separated HMAC-SHA256 over all response fields except proof. Tokens remain
in private main-process fields; they are not returned in enumerable state.

Successful exchange returns `DesktopLifecycleClient`. Its immutable `listening`
document is only listening/compatibility evidence. `readiness()` fetches and
validates the actual instance-bound readiness state, checks health revision
monotonicity, and never changes reconciling into ready. A owns transactional
control admission; cancellation does not wait on ordinary execution readiness.

`createBackendTransport()` returns one shared frozen-v2 HTTP/SSE transport for
this connection. It rejects incompatible negotiation or unsupported API/event/
HITL/question versions. Creating a transport is not an execution grant; the
broker may use it for authorized read projections before execution is ready.

`requestShutdown(requestId)` accepts only the defined `cancel_and_exit` action.
The caller obtains user intent and holds one stable request ID across unknown
network outcomes. Concurrent POSTs are rejected, another ID conflicts, and no
mutation is automatically retried. `shutdownStatus()` only reads progress.
Safe exit requires the matching instance/request, complete empty active-Run list,
all seven true drain facts and evidence references. Once safe evidence has been
seen, a regressed draining response is rejected. A network error, acceptance-only
status or disposal does not establish safety. `close()` only aborts requests,
disconnects the derived transport and removes the retained token.

`retire()` handles an observed root-process exit: it refuses new requests,
disconnects business transport and removes the token while letting already
started lifecycle responses finish within their original deadlines. A safe
response can be flushed before process exit but delivered to Node afterwards.
This bounded drain preserves that evidence without equating root exit to safety.

`readProjection(request)` consumes K6's fixed Run/artifact/hash/offset/limit route
and verifies the response against all requested identities and Unicode limits.
The caller must obtain this exact projection reference through authorized backend
facts. No path, raw classification, arbitrary URL or extra request field is
accepted. This method does not fetch `restricted_raw` content.

## Protocol Resources

`lifecycleCodec.ts` uses AJV with no external resolver and the generated schema in
`lifecycleContracts.generated.ts`. The single authoritative source remains
`contracts/schemas/desktop-v1/desktop.schema.json`. The dedicated generator also
hashes `contracts/desktop_v1.py`, so semantic changes require a parity review:

```powershell
node scripts/generate-lifecycle-contracts.mjs
node scripts/generate-lifecycle-contracts.mjs --check
```

The main build runs the freshness check alongside the frozen schema check.
No shared schema, Python contract or frozen
v2 route was modified by C. Integer-only JSON decoding rejects float/exponent
spellings (including 1.0 and 1e0) before JavaScript loses their lexical type,
matching A's exact-int rule for every desktop numeric field. Frozen-v2 decoding
keeps its existing numeric behavior. Known cross-field invariants have matching Python
oracle tests; generated resource freshness is not itself behavioral parity.

HTTP uses the independently published schema route map, a main-held bearer,
literal loopback origin, no cookies, no redirects, no-store requests and no-store
JSON responses. Success is conservatively restricted to HTTP 200 containing the
complete validated document. Errors must validate against A's Error schema and
match its published HTTP status/code pair before their bounded code is exposed.
Unpublished status codes, mismatched envelopes, extra diagnostics and missing
no-store are rejected. Requests have a 15-second deadline, four concurrent
slots and a fixed 4 MiB response buffer, including chunk-fragmentation memory.

## Verification and Remaining Gates

```powershell
npm run build:electron
node --test tests/lifecycle.test.mjs
```

21 lifecycle tests pass after the HTTP/error, exact-integer and response-drain updates. They cover single-source freshness, Python
codec parity, real Python producer HMAC against the JavaScript consumer, frame
bounds, peer-verification callbacks, token privacy, readiness and drain
counterexamples, shutdown request stability, projection identity/Unicode,
transport cleanup and native loopback HTTP. An additional real Python child
exchanges a private stdin/stdout frame and closes stdout while staying alive,
with the parent checking its original ChildProcess identity and terminating the
test child after verification. This proves the Windows standard-pipe transport,
not a product backend launch or live A2/A6 drain.

Remaining integration requires A's trusted executable/launch entry and
managed server lifetime; C main
must retain/verify the child handle, install readiness controls, implement close
confirmation/progress and preserve existing Job supervision. Bootstrap must stay
alive until main receives safe evidence. No real backend binding, window-close
behavior, install package or G3/G4 acceptance is claimed by these components.
