# C86: original Send recovery after process exit

## Behavior

Main owns a second bounded encrypted journal at
`userData/generation-attempts/attempts.bin`. It retains at most 256 original
attempts, without evicting unresolved identities. The plaintext envelope is at
most 8 MiB. C85 profile storage and this journal share the same serialized
encrypted file implementation: exclusive temporary file, sync/close, atomic
replacement, bounded reads, file identity checks and strict structured JSON.
These are process-restart tests, not a power-loss durability claim.

Before prepare HTTP, main persists a local handle, request ID, SHA256 of the
canonical renderer request, workspace/session/config IDs and Send latch. After
validated prepare it saves the original intent/status. Before any credential
access, the broker persists its exact confirmation ID through the main barrier.
The barrier rechecks document/selection, health and expiry before key access.
Only the original broker may send; the persistent record cannot construct one.

No API key, key hash, environment mapping, complete request text or confirmation
body enters the attempt journal. The request fingerprint is a content hash of
the non-credential renderer input, not a credential hash. Existing vault and
profile journals remain separate. All file paths come from trusted main.

Restart exposes retained attempts through the existing state IPC. Prepared
records become unknown observations. Repeated Send/prepare with the exact old
request returns the stored view; a different request under that ID refuses.
There is no second key read, upload, automatic prepare or automatic revoke.
Only resolve can query an original intent with the current outer handshake.
It verifies the original intent, confirmation ID, Run workspace/session and any
already-observed immutable creation receipt. The queued creation receipt remains
historical, not current Run progress. A restored handle's revoke returns
`GENERATION_RESOLVE_ONLY`; current Run cancellation remains a separately owned
control. Live-process revoke still uses the original broker/key/version.

If prepare's reply was lost, the saved view has `status: null`. Its handle and
request ID stay visible, but resolve returns `GENERATION_PREPARE_UNRESOLVED`:
the published API has no resolve-by-prepare-key endpoint. No secret can have
been accessed in that window. Main does not invent a replacement intent.

Any persistence failure prevents further Send/revoke in that instance. The
memory record stays inspectable; a successfully written record whose local
acknowledgement was lost reopens as resolution-only. Corrupt, oversized,
duplicate-key, extra-field or mismatched persisted evidence refuses before
dispatch, without rewriting the file. Profile wire formats and public generation
wire are unchanged; the local format starts at version 1 and consumes the
published generation-v1 status. A future loop-only wire needs an explicit reader.

## Verification

Tests used only staged C changes extracted into `.local/c86-staged-source`.
Concurrent Provider/UI/native-pagination/backend edits were excluded.

- Main build, seven contract bundle checks and renderer TypeScript passed.
- Initial selected six suites: 93 tests, 3.575s, no skip/failure.
- Expanded shutdown/health/expiry coverage: 94 tests, 4.182s, no skip/failure.
- Final IPC receipt correlation and duplicate-write reduction: main compile
  plus all 37 IPC tests, 3.617s, no skip/failure. Other suites were not rerun
  after that narrow IPC-only change.
- Two separate real Windows hidden Electron processes used safeStorage and
  exited 0. First wrote an encrypted fake pending attempt. Second restored its
  exact handle/intent through actual NativeGenerationIpc, changed only the outer
  handshake, resolved once, and persisted the result. Zero mutations/key reads,
  no window or network. Fixture: `generation-attempt-journal.electron.mjs`.
  The fake profile remains at `.local/c86-attempt-system-profile`.

Selected command, run in isolated `desktop` after `npm run build:electron`:

```text
node --test tests/generation-ipc.test.mjs tests/native-desktop-agent.test.mjs tests/generation-start.test.mjs tests/generation-broker.test.mjs tests/profile-client.test.mjs tests/provider-credentials.test.mjs
```

Eight new IPC cases include encrypted restart, prepared-only restart, lost
prepare, four local-write acknowledgement failure phases, five invalidation
windows at credential persistence, closing during restoration, seven substituted
receipt fields, and corrupt/oversized/duplicate/extra-secret journals. Legacy
native-dialog tests remain historical regression coverage, not production UI.
Existing synchronous safeStorage deprecation warnings remain.

## Remaining Delivery

Normal main startup remains metadata-only and the installed C62 distribution is
unchanged. Loop-only creation/observation wire, selected-model/settings delivery,
additional actual Provider APIs and installed acceptance remain separate work.
No hidden old budgets, real secrets or paid model requests were used. This round
does not declare backend Run recovery or close C/G3/G4/G5.
