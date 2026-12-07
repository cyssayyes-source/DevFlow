# C75 Trusted Desktop Profiles And Native Composition

Consumes A63 `05569c9`, contract 2.6.0, without changing its wire documents or
the old generation/control domains.

## Main APIs

`ProfilesCodec` validates all thirteen profile documents against the generated
source-hashed bundle and Python semantics. Historical policy/model values are
preserved. Request endpoint canonicalization is explicit; response records are
never rewritten. `DesktopProfileClient` uses seven fixed authenticated POSTs
with 16 KiB requests and 256 KiB responses. Short pages retain the actual
last-item cursor; only null ends traversal. It checks original action/key,
proposal, version, instance and query correlation, accepts both documented
error envelopes, and performs no mutation retry.

`DesktopLifecycleClient.createProfilesClient()` caches the original channel and
retires it with the original backend. `ApplicationBackend` accepts main-only
`mode: 'metadata' | 'readonly_agent'`, defaulting to metadata. Read-only mode
adds only `--desktop-readonly-agent` and requires both `desktop-profiles.v1`
and `desktop-generation.v1` in the unchanged v2 handshake. The 20-second startup
policy and environment allowlist are unchanged. Agent failure cannot fall back
to metadata mode.

After original readiness, `ApplicationBackend.createNativeAgent(options)` binds
its actual clients, readiness and frozen getRun transport. Main supplies its
document/selection callback, native dialog callback and optional credential
reader. Original root exit or shutdown closes this composition before a late
native approval can read credentials.

`NativeDesktopAgent` registers an explicit main-held proposal and safe env name,
or reselects a full original record/env mapping after a fresh exact backend get.
It does not infer a Provider/API profile from brands, hostnames or probe results.
Prepare must match the selected original binding, model, profile ID/version/hash,
catalog, capabilities and model modes. C74 then shows the original model,
workspace and seven budgets and reads one env value only after native approval.
Configuration registration itself reads no secret and sends no model request.

Unknown registration/revocation retains the original non-secret request/key and
opaque handle. Repeating register returns the retained result; only explicit
resolve queries the receipt. A null receipt cannot unlock automatic resend or
a new mutation for that config. Mutation and original intent history each cap
at 256; config revision history also caps at 256. None evicts unknown entries.

Replacing/revoking a config closes its old broker. Original intent references
and confirmation identity remain available for secretless resolution, including
after same-key prepare. Pending selection reads cannot restore a mapping after
replacement, invalidation or close. A refused update conservatively leaves the
old broker closed; explicit exact reselection is required to use it again.

## Verification

- `npm run build:electron` passed seven bundle checks and strict TypeScript.
- Joint profile/generation/lifecycle/owner/launcher selection: 113 tests passed
  in 7.440s, no skips. The profile codec includes 162 Python/TypeScript document
  cases and 48 endpoint validation/canonicalization cases. Eighteen profile
  client tests include actual seven-route loopback HTTP.
- Final changed composition/lifecycle selection: 12 tests passed in 2.803s,
  no skips, including the additional confirmation-identity regression.
- Actual original v2/fd3 source CLI consumer passed in 22.310s total. Startup
  kept the original 20-second gate. Empty registry, canonical registration,
  prepare, injected native cancellation, unused intent revoke/resolve and
  original safe-exit evidence all passed. One dialog callback, zero credential
  reads, no Run creation or Provider send. A Python audit hook refuses outbound
  network access. All test processes exited.

Initial failures are retained: TypeScript referenced plural file names before
the singular `profileClient.ts` landed and needed a function declaration for
control-flow narrowing. The source CLI fixture initially omitted the contracts
root, then used the shim package resource loader, producing incomplete
handshakes/FileNotFoundError while computing the native implementation digest.
Its import composition now uses original package spec/resources. No production
exception/handshake/startup limit was relaxed.

## Remaining Integration

This is the main composition API and actual source CLI consumer. The Electron
entry point still selects metadata mode. No renderer IPC, Provider editor/vault
adoption, persisted env mapping, installed generation, actual Windows native
dialog layout or installed active shutdown is claimed. The injected source-test
dialog is a callback, not OS UI acceptance. No real credential, paid request,
new tool authority or shared distribution rebuild occurred. C62 `31b10c5`
remains installed.

The next entry-point/IPC round must establish main-owned document selection and
backend root identity without treating renderer fields as authority, and retain
unknown intent references across broker/document replacement. Runtime selection
must explicitly choose OpenAI/DeepSeek, separate from concurrent probe/vault
settings. A64's six same-Run controls separately require a `run.recover` gate
before recovery is exposed.
