# C112: Combined Profile Client

Date: 2026-12-08 (Asia/Shanghai). Released backend baseline: A95 `f3dfa48`,
contracts 2.14.0, independent `desktop-profiles.v3`.

## Delivered

`CombinedProfilesCodec` validates the released v3 schema and inherited Python
invariants. A separate generated bundle pins its schema, v3/v2/v1 semantic
sources and validation implementation. Original v1/v2 bundles are unchanged.
The shared endpoint, exact-integer, immutable record, receipt and page checks
remain common. V3 preserves budget, logical read-only and combined records,
including historical policy values and technical limits. Its response envelope
does not convert an old receipt to a new policy or authorize tool execution.

`CombinedDesktopProfileClient` uses the seven fixed `/desktop-profiles/v3/`
POST routes. Construction requires that exact capability from the original
validated handshake. Requests retain original instance, key, proposal, CAS
version and bounded response handling. Unknown mutations are resolved through
their original nonsecret request; neither a timeout nor protocol mismatch
retries the mutation or selects another protocol.

`DesktopLifecycleClient.createCombinedProfilesClient()` creates and caches an
independent main-only channel. Retirement aborts it together with v1/v2 channels
and disposes late response bodies. No new IPC/renderer method, agent selection,
CLI flag, tool permission or package is introduced. A95's combined runtime is
still only an explicit trusted Python composition; the ordinary main continues
to use A91's logical read-only mode and profiles.v2.

## Verification

The explicit source changes were archived with committed dependencies into
`.local/c112-staged-source`, excluding shared dirty telemetry and superseded
native-dialog work. Verified tree: `a2fe0638b96e1ef2d63ddcd2cf0de3688b5c5448`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/combined-profiles-codec.test.mjs tests/combined-profile-client.test.mjs tests/logical-profiles-codec.test.mjs tests/logical-profile-client.test.mjs tests/profiles-codec.test.mjs tests/profile-client.test.mjs tests/profile-lifecycle.test.mjs tests/lifecycle.test.mjs
```

Full renderer/main/preload build and contract checks passed. Vite retains the
existing chunk-size advisory. All 78 tests passed in 16.735s, no failures or
skips; 12 are new combined-domain cases. Python parity uses the project CPython
3.12 interpreter through `DEVFLOW_CONTRACT_PYTHON` against the archived contracts.

The tests cover all 13 document kinds, more than 130 Python/TypeScript acceptance
and canonical-byte comparisons, mixed three-policy history, original budget
receipt replay before explicit CAS, the seven actual Node loopback routes,
exclusive page cursors, exact receipt/request identity, capability separation,
protocol refusal, single-dispatch timeout and original lifecycle retirement.
The shared v1/v2 and lifecycle tests preserve their existing assertions. No
backend SQLite/Owner/model matrix was repeated or claimed by these fixture
transport tests. There were no initial failing runs in this round.

All build/test sessions ended. No credentials, model requests, cross-chat
messages or distribution rebuild occurred. The isolated directory contains a
node_modules junction and must not be recursively deleted through that link.

## Remaining Work

Normal combined CLI activation remains unpublished. This client cannot enable
it by inferring permissions from a returned policy or capability list. Its
production agent/UI composition awaits the released startup interface and
installed acceptance. C111's package still fails original cold startup under
C-BUG-006, with the 20-second gate unchanged. C97 remains the previously verified
package. Installer, upgrade/restore, broader provider runtimes and full
C/G3/G4/G5 remain incomplete.
