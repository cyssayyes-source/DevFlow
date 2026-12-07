# C103: Logical Main Agent And Profile History

Date: 2026-12-08. Consumes C101 `8b723af` and C102 `c343100`.

## Delivered

`LogicalDesktopAgent` explicitly composes the v2 profile/generation codecs and
`LogicalGenerationBroker`. The original mutation, selection, retained intent,
credential binding and lifecycle implementation is shared with the legacy
agent. New logical preparation preserves the caller's exact max_loops and
contains no legacy budget conversion. Logical confirm refuses with
GENERATION_SEND_REQUIRED; start uses the original retained Send algorithm.

A profile can supply a logical generation binding only when its original
record explicitly says loop_only.v1. A successful v2 registration replay of a
budget record remains an observed historical fact. It does not enable logical
preparation, and there is no automatic CAS update. A subsequent explicit CAS
registration can create the usable logical version. Selection after reopening
still requires the full retained record to match a fresh current backend head.

The existing encrypted profiles.bin accepts original v1 receipts and explicit
v2 receipts in one bounded history. Each stored response is validated against
its own protocol, including v2 mode/adapter/policy invariants. Loading does not
rewrite old records, upgrade them, read credentials or restore pending write
authority. Interrupted registration still resolves only the original key and
proposal, with the current outer instance. A resolved old budget receipt cannot
enable logical Send. Legacy composition can retain v2 diagnostics but cannot
select them as legacy generation authority.

## Verification

Tests/builds used an isolated archive of committed dependencies plus explicit
C paths. Other owners' working files and dirty superseded native-dialog changes
were excluded. Final verified source tree:
`90bd3bdeef47bc5eb8b7c61f445c31a80a6cc9d7`.

```text
npm run build:desktop
node --test --test-reporter=spec tests/logical-desktop-agent.test.mjs tests/native-desktop-agent.test.mjs tests/generation-ipc.test.mjs tests/logical-generation-broker.test.mjs
node --test --test-reporter=spec tests/logical-desktop-agent.test.mjs
```

Full desktop build and contract checks passed. Vite retained its existing
large-chunk advisory. The first 80-case command passed 79 and failed one new
test expectation in 7.246s: the expected HTTP path list omitted the original
read-only pre-send resolve. The observed path included that resolve, one
confirm and the post-loss resolve. Only the assertion was corrected. The final
13 new cases passed in 2.576s, no skips. The unchanged production source has
80 distinct passing cases across these runs: 67 prior regressions and 13 new.

Coverage includes both supported runtime provider families, exact loop counts,
mode gating, explicit next-version CAS, encrypted mixed/legacy-only history,
original pending resolution under a new instance, persistence failure before
and after HTTP, record substitution, late selection, revocation and preserved
original intent resolution. A real Node loopback consumer combines actual v2
profile and generation clients, the main agent, encrypted journal and existing
ProviderCredentialVault/GenerationCredentialReader. It reopens the original
API Key reference, decrypts a fake key once, sends once, loses the confirm reply
and only resolves afterward. The vault test uses an AES-GCM test storage adapter;
it is not Windows safeStorage or installed application acceptance.

## Remaining

ApplicationBackend/CLI, generation IPC, composer maxLoops and the installed
artifact have not switched to logical execution. A90 `ea341fe` is an internal
Owner/tool assembly; normal logical CLI/bootstrap remains A-owned and was not
published by that handoff. The next C work is explicit IPC/application wiring,
preserving attempt recovery and history, then actual installed lifecycle once
the stable startup composition exists. Full C/G3/G4/G5 remain open.

No real secret, paid request, distribution replacement or cross-chat message.
All commands and test-owned sockets finished. The staged source contains a
node_modules junction; never recursively delete through it.
