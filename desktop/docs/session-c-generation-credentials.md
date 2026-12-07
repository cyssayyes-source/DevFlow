# C83 Generation Credential Sources

The single-Send main composition now reuses ProviderCredentialVault. A registered
profile retains an explicit environment name or an opaque vault reference with
its exact protocol and canonical HTTPS endpoint. Generation registration and
prepare read no secrets. The backend credential_ref is a separate random identity;
the encrypted-file reference is not sent as that backend identity.

GenerationCredentialReader is injected by main. Only the original latched Send
attempt may read the key, after the existing identity/readiness/expiry checks.
The broker repeats those checks after the asynchronous read. Vault scope is
checked against both the original ProviderBinding and the encrypted document.
Changing a reference's advertised URL cannot transfer its stored key. Missing,
deleted, corrupt or mismatched keys produce a definite not_sent result without
environment fallback. Unknown confirmation results retain secretless resolve;
duplicate Send and resolve never decrypt or upload again.

This round integrates the existing vault implementation, its bounded save/remove
IPC, preload methods and eight original storage tests. Shared credential DTOs
live separately from connection-probe DTOs, so unrelated probe/UI changes are
not prerequisites. Main has no credential-read IPC. The production composition
does not install a generation dialog, and normal startup is still metadata-only.

## Verification

The staged tree was archived to .local/c83-staged-source before building. It
excludes the concurrent native-pagination candidate, Provider probe/UI changes
and other owners' runtime edits. Full main TypeScript, all seven contract bundle
checks and renderer TypeScript passed.

The five selected suites passed 60 cases in 4.419s without skips:

```text
node --test tests/generation-ipc.test.mjs tests/generation-start.test.mjs tests/native-desktop-agent.test.mjs tests/generation-broker.test.mjs tests/provider-credentials.test.mjs
```

The executed command also named nonexistent application-backend.test.mjs; Node
did not include it in the 60 cases. No application-backend suite is claimed.
DEVFLOW_CONTRACT_PYTHON pointed to the repo's .venv-contracts interpreter. Earlier
shared-tree validation passed 62 cases in 2.695s; its two extra native formatting
tests are outside this commit and outside the isolated result.

Five new original IPC/Agent tests use an encrypted temporary vault: recreation
and one-time read, pre-mutation target refusal, forged stored-reference target,
deleted key, and unknown registration/confirmation followed by original resolve.
No plaintext key enters IPC state or disk. Existing asynchronous invalidation,
expiry, health and one-shot tests remain in the selected suites.

The new generation-credentials.electron.mjs ran in actual Windows Electron with
an explicit private profile and fake key. It verified real safeStorage encryption,
no plaintext key/endpoint on disk, recreated-vault read, target refusal before a
second decryption, deletion and no fallback. It exited 0 with exactly one
decryption and opened no window or network connection. The test key was removed;
the private Electron profile remains in .local/c83-safe-storage-profile. Electron
45 emitted deprecation warnings for synchronous safeStorage methods; the existing
vault interface is still supported. No system-encryption failure occurred.

## Remaining Delivery

This is credential-source integration, not installed generation acceptance.
The existing backend supports OpenAI Responses and DeepSeek Chat Completions;
the twelve UI presets do not imply twelve working runtime adapters. Unsupported
protocols refuse generation binding. Existing Provider UI and probe functionality
remain in the shared worktree for their separate integration.

A67 4dee810 supplies internal limit readers only. C still awaits versioned
loop-only creation/observation wire, and will not hide or fill the old seven
budgets. Model selection, persistent main mappings and restart resolution,
conversation interaction placement, normal active startup, additional Provider
adapters and installed acceptance remain open. No real key, paid request, backend
capability change or distribution rebuild occurred.
