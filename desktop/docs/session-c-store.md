# Single-Run snapshot and subscription

`src/main/backend/runStore.ts` is a main-process observation component. Construct
it with a trusted `RunSelection` and the authenticated `BackendHttpTransport`.
The broker must establish resource access and the K7 binding first. The store
validates each snapshot's Run, Session and Workspace identity independently; a
renderer-provided selection is not authorization.

`subscribe(listener)` returns an idempotent disposer. Up to 32 observers share
one fetch/stream loop. No network work starts without an observer. Last disposal
aborts the loop; remount fetches a new snapshot before continuing. `close()` waits
for owned transport work to finish and prevents further subscriptions. The shared
transport remains owned by the broker and is not disconnected by an individual
Run store. Unsubscription never cancels the business Run.

State contains the immutable full snapshot, separate connection status, a stale
flag and a sanitized error code. It does not contain credentials, request headers
or transport diagnostics. Collection pages/cursors remain exactly as returned by
the snapshot; this bounded view does not claim to have loaded all history. Large
message references remain references until K6 can read their authorized content.

Every new connection obtains a consistent snapshot first. Text deltas are the
only incremental reduction: source identity, usage, Run/message versions and
code-point offsets must all match. Text is never merged into an unloaded content
reference. Other events trigger an atomic snapshot refresh; incomplete event
payloads are not used to manufacture approval review, input entries, result
messages or validation records. The observed event sequence/version becomes the
minimum acceptable refresh watermark. Duplicate events are ignored.

The default refresh interval is 100 ms. Read failures/EOF retry with 500 ms to
15 second exponential delays, stopping after six failures without progress.
410 refreshes before resubscription. Unknown/invalid stream protocol refreshes
once then blocks until the broker checks capabilities and explicitly retries.
Authentication and resource errors block immediately. Refresh/retry wake any
pending delay. All retries are GET/stream operations; commands are outside this
component, with no automatic replay. Only a validated terminal snapshot ends
observation; EOF does not imply completion.

Verification from `desktop/`:

```powershell
npm run build:desktop
node --test tests/run-store.test.mjs tests/backend-http.test.mjs tests/backend-codec.test.mjs tests/run-transport.test.mjs tests/provider-connection.test.mjs
```

113 cases passed, no skips, including 27 store/transport-open cases and a native
loopback HTTP/SSE integration using the production codec. All 27 frozen events
are covered. This does not establish Electron IPC, backend readiness, UI control,
managed exit or G3 acceptance. K6/K7 and the resource-owning broker remain required
before exposing the store to a renderer.
