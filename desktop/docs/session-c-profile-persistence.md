# C85 Main Profile Persistence

GenerationProfileJournal stores the original non-secret registration/revocation
request, opaque main handle, credential source and observed receipt. Main injects
it from the fixed userData/generation-profiles directory. The journal is encrypted
with the existing Electron safeStorage port and rejects unknown fields, duplicate
JSON keys, unsafe numbers, malformed request/receipt correlations, duplicate
handles/keys and later mutations behind an unresolved operation. It is bounded
to256 operations and8MiB plaintext. No API Key, backend token, generation grant or
Run request text is an accepted journal field.

The Agent persists a pending record before the HTTP mutation. Result persistence
precedes selecting its new binding. Temporary files are exclusive, flushed and
closed before atomic replacement. Reads reject linked/nonregular/oversized files
and compare the opened file identity. Encryption/storage failures block generation
use in that instance; main still retains the original handle for diagnostics.
A failed result write leaves the prior pending record available after restart.

Fresh main IPC/Agent objects restore that original mutation history. An interrupted
operation becomes unknown and may only resolve its original key/body. Only the
outer current handshake instance ID changes on resolve. Repeated registration
does not POST again or allocate another backend credential_ref. Unknown revoke
suppresses its older mapping, and resolving an earlier known registration cannot
revive it. No profile mutation, secret read or generation request occurs on load.

Retained profile records are historical observations, not current authority. The
first prepare after restart performs exact current-profile get through the original
authenticated client. It requires the original full record and current_on_prepare;
changed models/versions, historical or revoked records refuse before prepare or
credentials. Navigation invalidates selection before asynchronous journal loading
and again before dispatch. No old renderer document may publish or use a late reply.

## Verification

The C85 staged blobs were archived to.local/c85-staged-source, excluding concurrent
Provider/UI/native-pagination and A/B runtime changes. Main TypeScript, all seven
contract bundle checks and renderer TypeScript passed. The six selected suites
passed86 tests in4.042s without skips:

```text
node --test tests/generation-ipc.test.mjs tests/native-desktop-agent.test.mjs tests/generation-start.test.mjs tests/generation-broker.test.mjs tests/profile-client.test.mjs tests/provider-credentials.test.mjs
```

Eight new IPC/Agent cases cover pending-before-HTTP ordering, new-instance reopen,
lost remote/local replies, no replacement POST, exact profile re-observation,
unknown revoke, corrupt/extra-secret/oversized files and delayed journal loading.
They use actual encrypted temporary files and original main classes with offline
backend fixtures. Profile-client regressions include actual authenticated loopback
HTTP. No paid Provider or real key is used.

Initial43-case validation had41 passes and2 failures in4.444s. One assertion
expected STORAGE_FAILED for a replacement request already blocked by the original
RESOLVE_REQUIRED gate; it now checks that precise code and original retained handle.
The other exposed a real asynchronous selection regression: page revision was
captured after journal loading. It is now captured before loading, preserving the
old replacement/invalidation/close test. Subsequent43-case runs passed2.687s and
2.623s. Final86 passed as above. A last narrow close-classification edit preserves
GENERATION_CLOSED instead of falsely reporting damaged storage; its delayed-load
navigation/close case passed1.748s and main TypeScript passed again.

generation-profile-journal.electron.mjs ran as two separate hidden Windows Electron
processes, each exited0. The first used real safeStorage to persist a pending fake
registration. The second reopened the same encrypted file and original handle
under a new handshake, resolved exactly once, persisted the observed receipt and
made zero registration/revocation requests or credential reads. No window opened.
This combines real process/encryption persistence with an offline profiles port;
it does not claim a full backend or installed restart. The fake encrypted profile
remains in.local/c85-journal-system-profile. Existing synchronous safeStorage
deprecation warnings remain recorded. All test children ended.

## Remaining Scope

Generation intent/one-shot attempt persistence across application restart remains
separate. This profile journal cannot reconstruct a Run grant or retry a lost Send.
Normal startup remains metadata-only pending genuine loop-only creation/observation
wire and settings/main composition. A68 d777eba/A69 15208bf are internal migration
and accounting increments; they do not yet provide that creation wire. Provider
runtime expansion and installed acceptance remain unfinished. C84 ba076f2's fake
interactive preview is still running at127.0.0.1:58327, process37076; it is not the
installed application. No package was rebuilt or other chat messaged this round.
