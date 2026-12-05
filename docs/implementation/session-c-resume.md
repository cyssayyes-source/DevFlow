# Session C recovery checkpoint

Updated: 2026-12-06 (Asia/Shanghai).

Current C chat: `01a246c6-161b-75d0-95b2-9d6607bfff4e`.
User authorized completing all C responsibilities, committing every verified
round, and direct coordination with A/B. Preserve A/B changes in shared main.

## Completed commits

- `a8b8a3c`: six-tool native facts, patch preflight, read-only/process/Git tools.
- `7da23aa`: bounded authenticated HTTP/SSE desktop transport.
- `5b4b95a`: real Windows supervisor crash/Job kill-on-close evidence.
- `0610872`: C domain schema/codec/fixtures and fixed provider exposure validation.
- `d7d1af6`: complete desktop frozen HTTP/event codec.
- `1d7f610`: bounded single-Run snapshot/SSE owner.
- `fc9840d`: ArtifactRef defensive-copy typing.
- `e5f4eea`: restricted observation IPC and real Electron checks.
- `faead3c`: K6/K7 private-pipe handshake, lifecycle/projection consumer.
- `9d942ab`: bounded eight-command control owner.
- `5ebf86c`: strict execution integer codec and real Windows regression.

## Committed component boundaries

1. C tool/execution v2 schemas, codecs and fixtures under
   `contracts/schemas/tools-v2`, `contracts/{tools_v2,execution_v2}.py`,
   `contracts/fixtures/tools-v2` and C test directories. The old
   `backend/src/devflow/tools/harness.schema.json` moved to the single formal
   schema location; `tools/validation.py` now reads the formal resource.
2. `ToolRegistry.provider_exposures` plus `tests/tools/test_exposure.py` validates
   immutable catalogs, ToolRefs, profile and bounded schema artifacts. A trusted
   B verifier must validate lossless provider projection. Seven tests passed.
   B supplied FixedToolProjection.verify_projection in commit dc9e8cf; consumer
   tests cover both profiles and projection counterexamples.
3. Full desktop frozen-v2 codec, strict JSON decoder, generated schema bundle,
   semantics, generator/check script and tests. Desktop build and 86 tests passed;
   parity corpus includes 406 cases and 39 semantic counterexamples. See
   `desktop/docs/session-c-codec.md`.

The desktop_lifecycle agent is completing the C launcher, including explicit
Python redirector rejection. Its three files remain uncommitted. Do not
overwrite A/B files. Full contracts.check may
reject unpublished new schemas until A completes the agreed 2.1.0 release.

## Cross-chat agreements

- A `01a246b4-09f9-79d3-a4e5-11a45c91e53c` accepted independent tools-v2 paths,
  owns shared catalog/manifest/freeze and backend dependency/package data.
  A committed unidiff 0.7.5 and domain schema package data in a6f5911.
- A supplied desktop-v1 K7 authentication/ready/shutdown and K6 projection
  contracts. HTTP error mapping and exact-integer rules are now final candidates.
  Real CLI/bootstrap is still being implemented; listening is not ready.
- B `01a246be-1e17-7151-b1ce-c5dae5a53c88` has real graph/provider components;
  frozen v2 Provider still uses six tools. Generic ToolRef exposure must not be
  silently inserted into frozen v2 model requests.
- A3a/A3b Gateway, reservation/journal/artifact mapping are still required for
  real tool integration. No fake authority or simulated runtime success.

## Chat repair handoff

The dedicated repair chat reported a local HTTP compatibility service installed
outside the repository. It preserves injected context text while translating
unpaired synthetic outputs before upstream requests; ordinary tool call IDs
remain unchanged. Disabling remote compaction alone was insufficient. No C code
change should alter that provider configuration or repeat the chat repair.
C has continued tool execution after compaction; A and B both report active and
have replied with implementation handoffs. The compatibility service's broader
reliability belongs to the repair chat, not DevFlow product tests.

## Current continuation

C4 has the single-Run store and restricted observation IPC (126 desktop tests
and a real Electron check). Main remains explicitly unbound until trusted actual
bootstrap is available. K6/K7 consumer has 18 tests, including real Python pipes.
Control owner now has 23 passing tests; cancellation bypasses ordinary readiness
and accepts a stale known snapshot so storage/reconcile faults cannot disable
the server's emergency-stop path. Server still owns control admission.

Next: synchronize lifecycle Error/status mapping and strict JSON integer lexemes,
review the launcher's wrapper rejection, then connect real A bootstrap, concrete
control IPC, selected authoritative Run views, projection reads and managed close.
C6 packaging and C7 joint gates remain open; C8/C9 retain their dependencies.
No current test establishes full product readiness or integrated safe exit.
Preserve the entire original goal and commit each verified C-only round.
