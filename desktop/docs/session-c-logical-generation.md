# C99 Logical Generation Transport

Date: 2026-12-08. Backend baseline: A87 `5d6306c`, contracts 2.11.0.

The desktop now has an explicit `LogicalGenerationCodec` and
`LogicalDesktopGenerationClient` for `desktop-generation.v2`. Their readonly
request/summary types reuse C98's logical-run.v1 request, require the exact
loop_only.v1 count, selected configuration and langchain_attempt_v1 summary.
Legacy prepare documents and budgets are refused; no default values are added.
The six unchanged intent/confirmation/resolution/revocation/status/error
documents retain their original bytes and meanings. Status still carries the
historical queued creation receipt, not a current Run observation.

The new source-pinned bundle references the existing generation and logical-Run
bundles. Both concrete codecs share the original strict JSON, bounded AJV,
canonical serialization and cross-field checks; each compiles its own schema.
The v1 bundle changes only its Python source hash after A87 extracted the shared
binding checks. The old schema and desktop wire remain unchanged.

Both concrete clients share the existing authenticated HTTP implementation.
`DesktopLifecycleClient.createLogicalGenerationClient()` requires the exact
current handshake capability, caches its original channel, and retires it with
the original lifecycle. It does not silently select v2 for v1 callers. The new
client uses only POST `/desktop-generation/v2/{prepare,confirm,resolve,revoke}`.
It retains the original 16 KiB request / 256 KiB response bounds, no redirects,
no cookies, exact instance/request/intent matching and bounded concurrency.
The released 409 GENERATION_PROTOCOL_MISMATCH is recognized in the fixed error
envelope; unrelated or diagnostic response fields remain rejected.

A confirmation attempt is latched before sending and never evicted. Network
failure, timeout, server rejection, changed confirmation ID/digest, or a later
confirmable status cannot authorize another credential upload. Resolve is
secretless. Retiring the client cancels only its transport waits and makes no
claim of backend cancellation or safe process exit.

## Verification

The private index/archive `.local/c99-staged-source` contains only these C
changes on committed sources. Other owners' work and superseded native-dialog
changes are excluded. Its node_modules junction must not be recursively removed.

Full `npm run build:desktop` passed: renderer/main/preload types, assets, ten
contract generators and model manifest check. The existing Vite chunk-size
warning remains. No renderer or application composition was changed.

Final command, using the project's actual CPython 3.12 interpreter:

```powershell
$env:DEVFLOW_CONTRACT_PYTHON='D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe'
node --test --test-concurrency=1 tests/logical-generation-codec.test.mjs tests/logical-generation-client.test.mjs tests/generation-codec.test.mjs tests/generation-client.test.mjs tests/logical-run-codec.test.mjs tests/lifecycle.test.mjs
```

All 64 cases passed in 34.012s, no skips. Thirteen are new. The new codec parity
case compares 115 original wire variants with the actual released Python codec,
including both Providers, mixed versions, exact integers, summary bindings,
source order, secret bounds and immutable historical receipts. Actual Node
loopback HTTP verifies the four fixed routes, original bodies, auth and one
fake-secret upload. Other fault cases use explicit fetch/stream fixtures.
Lifecycle tests include the real CPython private-pipe handshake. These are not
an actual GenerationService/SDK chain or installed Electron acceptance; A87's
published service evidence is reused without repeating its internal matrix.

The initial parallel 64-case run passed 61 and failed three in 24.164s. Two were
new test mistakes: a v2 owner-watch fixture omitted its mandatory capability,
and an estimated parity-case-count assertion expected 130 while all 115 actual
comparisons passed. Both fixture/assertion issues were corrected. The third
was the existing live-child handshake timing out at its original 10s bound
under the explicitly selected Anaconda 3.13 contract-only environment. It also
timed out alone in 10.690s. With the project's CPython 3.12 the unchanged case
passed alone in 3.973s and in the final combined run. No timeout or production
handshake behavior was changed; no broader claim about Anaconda is made.
The corrected 13 new cases also passed independently in 5.434s.

## Remaining Scope

No main broker, credential vault, IPC, Send UI, CLI activation or distribution
was switched to v2. Actual logical observation/SSE and registered profile/normal
startup selection are still required before completing that production chain.
C96's maxLoops remains a local preference until it is bound by that composition.
Current verified package remains C97. Installer scope is the pending user choice;
active installed shutdown, upgrade/restore, clean-machine and G3/G4/G5 remain open.
No real credential, paid request, new process tool or cross-chat message occurred.
All commands ended. The full C goal remains active.
