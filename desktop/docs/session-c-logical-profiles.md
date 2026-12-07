# C102: Versioned Logical Profile Consumption

Date: 2026-12-08. Baseline: A89 `a95d3e6`, contracts 2.13.0.

## Delivered

- `LogicalProfilesCodec` consumes the released desktop-profiles.v2 schema and
  Python invariants, including exact model capability/policy identity. Its
  generated bundle pins both protocol semantic sources. Existing v1 aliases,
  schemas, endpoint rules and historical values remain supported separately.
- Explicit response types preserve the envelope's `registration_mode` and each
  record's `limits_mode`. A v2 registration replay can return a budget.v1 record;
  neither HTTP 200 nor current_on_prepare changes that original record's mode.
- `LogicalDesktopProfileClient` uses only the seven fixed v2 POST routes and
  requires its own authenticated handshake capability. It shares original
  request correlation, CAS version checks, bounded reads, strict JSON, receipt
  resolution and transport cleanup with the v1 client. Protocol mismatch is a
  validated 409 for either client, with no retry or protocol fallback.
- `DesktopLifecycleClient.createLogicalProfilesClient()` independently creates,
  caches and retires the v2 channel. Retiring the original lifecycle aborts both
  profile channels and disposes late response bodies.

## Verification

All commands ran against a Git archive of the explicit C changes and committed
dependencies, excluding other owners' working files and the superseded dirty
native-dialog work. Verified source tree:
`d7d34ef7433b4d2db0090b95fb3390f63cf2dc7c`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/logical-profiles-codec.test.mjs tests/logical-profile-client.test.mjs tests/profiles-codec.test.mjs tests/profile-client.test.mjs tests/profile-lifecycle.test.mjs
node --test --test-reporter=spec tests/native-desktop-agent.test.mjs tests/generation-ipc.test.mjs tests/lifecycle.test.mjs
```

Full renderer/main build and all contract-source checks passed. Vite retained
its existing >500 kB chunk advisory. Tests: 45 in 10.556s and 76 in 15.024s,
121 distinct cases total, no failures or skips. Python parity used project
CPython 3.12 via DEVFLOW_CONTRACT_PYTHON, not the contract-only Anaconda runtime.

The 16 new cases include all 13 document kinds, more than 120 Python/TypeScript
acceptance and canonical-byte comparisons, mixed history and old-key replay,
explicit next-version CAS, original receipt/record/page binding, metadata-only
selection, null resolution, strict BOM/duplicate/integer/size refusal, deadlines,
capability separation and original lifecycle retirement. A real Node loopback
server exercises all seven v2 routes, with a budget receipt followed by an
explicit logical version. This is desktop transport evidence with fixture
responses, not a repeated backend SQLite/Owner integration matrix.

## Remaining Integration

No renderer/main agent activation, journal migration, CLI selection, installer
or distribution changed. The original main agent/journals still use v1; the
next round must explicitly bind logical profiles to the C101 logical broker
and C96 maxLoops while retaining historical and unresolved records. Default
logical CLI/tool activation remains A-owned; old read5 bindings do not enable
logical execution. The full installed Send/lifecycle and C/G3/G4/G5 objectives
remain open. No real secret, paid request or cross-chat message occurred.

All test/build commands ended. The isolated source directory contains a
node_modules junction; do not recursively delete through it.
