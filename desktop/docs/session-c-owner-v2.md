# Desktop-v2 consumer and installed owner-loss checks

Date: 2026-12-06 (Asia/Shanghai).

C consumes A's independent desktop-v2 schema through a generated local bundle
and OwnerHandshakeCodec. Frozen desktop-v1 remains the lifecycle/projection HTTP
contract. The new private handshake requires protocol_version=2, the fixed
inherited_pipe descriptor 3, verified=true evidence, desktop.owner_watch and the
devflow-desktop-listening-v2 NUL-terminated HMAC domain. The complete signed
document, original child and both single-frame EOFs remain checked. Wrong-domain
proofs, wrong descriptors, unverified evidence and v1 downgrades are rejected.

OwnedBackend explicitly selects v2 from main's trusted negotiation. It adds only
the fixed `--owner-fd 3` arguments and retains the actual fourth Duplex pipe until
the original child exits. It never writes owner payload. Unexpected local pipe
loss retires new authenticated requests while allowing already-started bounded
responses to finish. Failed startup closes the owner pipe before its existing
bounded launch cleanup. Established backends still have no public kill API.
ApplicationBackend now always requires v2 and the owner-watch capability; it does
not silently retry legacy startup. Explicit v1 remains for compatibility tests.

Validation:

```powershell
npm run build:desktop
node --test tests/owner-handshake.test.mjs tests/lifecycle.test.mjs tests/owned-backend.test.mjs
node scripts/stage-backend.mjs --replace
node tests/application-backend.integration.mjs
node tests/owned-owner.integration.mjs
```

The five v2 tests and 35 legacy lifecycle/launcher tests pass. Python/TypeScript
agree on owner evidence and strict numeric spellings. Actual installed-wheel
checks pass v2 startup, readiness, SQLite write-lock shutdown failure and explicit
same-intent retry, owner EOF, forbidden owner payload, persisted local shutdown
attempt and same-data restart. Real Node and Electron parent crashes also end the
backend: an independent observer retains its creation-time-checked process HANDLE
until it signals, then the same data directory can be reopened. These idle crash
tests do not establish safe termination of an active graph or external operation.

Initial integrated crash-test output parsing encountered an empty Electron output
line; the bounded reader now skips empty lines. The complete run passed afterward,
and no staged-runtime Python process remained. Test-only spawn capture observes
the actual launcher child; no test process/pipe injection API was added to product.

Environment: Node 24.22.1; Electron 45.6.1 / Node 24.23.0; libuv 1.52.1.
Installed build: Python SHA256
`1a967738a234a3bd90e8fa8b925e20a994326e1eb8b74913026a9449a933e6db`,
wheel SHA256 `982f42650a070987db21ea8307c3f748c9fbbcaf37108a556106f77ee4ff8526`,
uv.lock SHA256 `c20d9ced8d78a2238e581d51afbe59b812f10e63e6643c65168d5904e0d9b4d9`.
The wheel was built from the shared working tree including A's reviewed v2
implementation before its round commit. These exact hashes identify that evidence.

Next is the actual main close/start flow and restricted status IPC. Public
run.observe/run.control remain unavailable until A explicitly publishes tested
routes. C6b installer/upgrade and full active-execution termination are separate
open gates.
