# C81 Main Send And IPC

The user changed the production interaction on 2026-12-07: clicking Send is the
start action, with no additional native or in-app generation confirmation.
Concrete tool approvals/questions belong above the conversation input. The
latest requirement also replaces cumulative production budgets with an explicit
configurable maximum loop count and requires reuse of existing API Key settings.
These requirements supersede earlier per-Run native-confirmation instructions.

## Delivered Boundary

NativeGenerationBroker.start(handle) and NativeDesktopAgent.start(handle) use
the original immutable prepare result without consulting a dialog callback.
The exact context, target binding, readiness, expiry, retained intent, one-shot
credential latch and original secretless receipt lookup remain in force.
Credential reading may be asynchronous. The latch precedes the read; context,
revision, cancellation, readiness and expiry are checked after it finishes.
Read failure, unknown dispatch and response loss never permit another upload.
Legacy confirm remains diagnostic-only and refuses without a dialog callback.

NativeGenerationIpc composes the original ApplicationBackend, authenticated
WorkbenchConnection, workspace/session selection and NativeDesktopAgent. Ten
fixed channels expose bounded metadata registration, selection, preparation,
Send, original resolution/revocation and retained nonsecret state. confirm-run
always returns GENERATION_SEND_REQUIRED. send-run prepares and starts the same
retained attempt; duplicate request/body returns its recorded result, while a
changed body is refused. Unknown outcomes cannot create a substitute attempt.

Main creates opaque credential references, derives the model/API profile from
the registered profile, and gets root identity only from the original prepare
summary. Renderer input cannot supply secrets, full profiles, root identity,
transport objects or a confirmation document. Registration reads no credential.
The current internal v1 registration still uses the existing explicit env map;
this is not the final API Key integration requested by the user.

Original sender/frame, document revision, backend instance and all three client
objects are checked. Navigation/process loss invalidates the selection and
pending start; late replies cannot publish into the replacement document.
Nonsecret attempt/mutation state remains available for original resolution.
An old observed registration receipt cannot reinstate a subsequently revoked
profile. Histories have fixed capacity and do not evict old unknown identities.

The preload provides fixed methods only, including sendGenerationRun. Channel
errors are redacted. Pure generation/profile document types now live in shared
modules; the original codec exports remain compatible, and Node runtime code is
not imported by renderer type checking. Main lifecycle registers the bridge and
invalidates it on navigation/loss/close, without constructing NativeGenerationDialog.

## Verification

The initial 13 IPC cases passed in 1.722s. Expanded pre-change IPC coverage
passed 16 cases in 2.435s. After the user's Send change, 49 selected shared-tree
broker/Agent/start/IPC tests passed in 9.089s with no skips. Main build/seven
bundle checks and renderer type checking passed.

Final verification used git write-tree and an isolated archive of the staged
C81 source. It excludes concurrent Provider UI/vault, native presentation and
control-receipt repair changes. Main build/seven bundle checks and renderer
TypeScript passed. The following 114 tests passed in 14.527s, zero failures/skips:

```powershell
node --test tests/generation-start.test.mjs tests/generation-ipc.test.mjs tests/generation-broker.test.mjs tests/native-desktop-agent.test.mjs tests/generation-root-binding.test.mjs tests/generation-selection.test.mjs tests/generation-codec.test.mjs tests/profiles-codec.test.mjs tests/profile-client.test.mjs tests/generation-client.test.mjs tests/profile-lifecycle.test.mjs
```

Coverage includes original prepare/model/scope, fixed channels, hostile input,
duplicate Send, lost confirm/register/revoke responses, missing/asynchronous
credentials, selection changes during a read, late document/client replies,
history capacity, preload redaction and Python/TypeScript wire parity. Fake
credentials and local fixture ports only; no real credentials or paid requests.
No native UI or installed production acceptance is claimed by these tests.

An initial renderer type check failed because shared IPC types imported main
codecs and pulled in Buffer/node:net. Moving pure DTOs to shared modules fixed
the layering issue. The old native-dialog-oriented IPC implementation was
updated before staging after the new user requirement. Earlier passing native
diagnostic tests do not imply that production requires that surface.

## Remaining Work

- A owns the real versioned loop_only/max_loops runtime and wire. v1's seven
  budget fields remain required; C does not invent extreme values or hide defaults.
- The settings UI has 12 Provider presets and encrypted API Key storage. The
  current generation/profile domain has only two Provider factories. Capability
  and endpoint compatibility must be explicit before additional execution opens.
- Reuse the existing vault with an exact protocol/endpoint/reference binding;
  retain metadata across restart and resolve unknown registration outcomes.
- Connect the conversation Send/model/loop controls and move concrete approvals
  and questions above its input. Preserve exact review/command correlation.
- Activate trusted startup only after these boundaries are integrated, then run
  actual source/installed acceptance and rebuild an immutable distribution.

Normal ApplicationBackend startup is still metadata-only in this commit. No
renderer Send button is enabled here, no shared package is rebuilt, and C62
31b10c5 remains the installed baseline. C and G3/G4/G5 remain incomplete.
