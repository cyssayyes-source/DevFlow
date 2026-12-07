# C101 Logical Send Broker

Date: 2026-12-08. Consumes C99 `4c31be6` / A87 `5d6306c` generation v2
and C100 `96b43fb` / A88 `f7bc5fb` logical observation.

`LogicalGenerationBroker` now connects the released v2 generation client to
main's existing retained-intent, original-context and credential-source flow.
Its `prepare` accepts only LogicalPrepareRequest and freezes the complete
original response. `start(handle)` uses that exact intent and max_loops without
adding any legacy budget or another native dialog. `confirm` always refuses
with GENERATION_SEND_REQUIRED, including an untyped caller that supplies a
showMessageBox callback. The protocol is selected by the trusted concrete
constructor, never by the request shape or renderer input.

The existing broker logic is shared through a private typed implementation;
the original NativeGenerationBroker retains its v1 API and history behavior.
No second copy of the credential/send algorithm was introduced. The logical
broker composes LogicalGenerationCodec plus LogicalObservationCodec. Consumed
revocation therefore reads the current logical Run snapshot for its version,
not the historical queued creation receipt or the old budget endpoint.

Before credential access the original local attempt is latched and its
beforeCredential barrier is awaited. Workspace/Session/root/context, endpoint,
configuration, health and expiry remain bound across asynchronous operations.
GenerationCredentialReader reuses the exact saved vault reference/protocol/URL;
it does not probe, remap or fall back to environment credentials. A late
credential after navigation, loss of health, expiry or close is not uploaded.
Lost confirmation replies permit only secretless original-intent resolution.
Unknown revoke replies retain the original key/body/version; only an explicit
version conflict permits a new user action with a new observed version.

## Verification

Full `npm run build:desktop` passed in the isolated tree
`.local/c101-staged-source`, including main/preload/renderer types and contract
bundle checks. The existing Vite chunk-size warning remains. The tree has a
node_modules junction; do not recursively delete through it.

```powershell
node --test --test-reporter=spec tests/logical-generation-broker.test.mjs tests/generation-start.test.mjs tests/generation-broker.test.mjs tests/generation-root-binding.test.mjs tests/native-desktop-agent.test.mjs tests/generation-ipc.test.mjs tests/logical-generation-client.test.mjs
```

Final 103 cases passed in 4.687s, no skips. Twelve are new and include both
released provider families, exact loop requests and original vault targeting,
mixed-protocol refusal, immutable request/summary checks, readiness/expiry,
late credential/invalidation/close, failure of the persistence barrier,
unknown upload and logical-current-version revocation. Existing agent/IPC
tests also cover encrypted fake-key persistence and original journal replay.

One new real Node loopback HTTP consumer composes LogicalGenerationBroker,
LogicalDesktopGenerationClient, GenerationCredentialReader and logical
BackendHttpTransport. It verifies exact v2 request/auth, one fake-key lookup and
upload, original receipt and the actual logical observation route before revoke.
Its server is an explicit test producer; this is not a backend AgentExecutionOwner,
real provider SDK call, installed Electron or paid-generation acceptance.

Initial 41 cases passed 38 and failed three in 2.398s because the new accounting
fixture incorrectly placed mode at the top level instead of inside limits.
Production schema validation rejected it as expected. Only the fixture changed;
all three original failures are covered by the final combined run.

The first private-index staging attempt had a malformed saved exclusion patch
after a trailing context line was stripped. It made no workspace or shared-index
changes and created no source tree. The patch was recounted and reapplied only
to the private index. A concurrent A2 commit then appeared as a difference
against moving HEAD; staging now binds and checks one base commit before
archiving, and the final verified tree contains only the two C source/test
changes. The existing dirty native-dialog formatter and tests are explicitly
excluded and remain on disk. No other owner's source is reverted or staged.

## Remaining Composition

A89 `a95d3e6` now publishes desktop-profiles.v2. Its mixed-mode records and
original receipts still need an explicit desktop codec/client and main profile
selection; HTTP200 alone cannot turn an old budget record into a logical one.
Normal CLI activation/tool assembly remains A-owned and is not released by this
broker. Next connect that stable profile domain to the original agent/journals,
C96's maxLoops and single-Send IPC, preserving old receipt resolution and
mode-specific observation. Do not activate renderer Send from this component.

No UI, credential vault, package, schema or default CLI was changed. No real
secret, paid request or cross-chat message. All test/build commands have ended;
C100's read-only fixture preview remains available. Full C/G3/G4/G5 stays active.
