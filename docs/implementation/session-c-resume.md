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

## Committed component boundaries

1. C tool/execution v2 schemas, codecs and fixtures under
   `contracts/schemas/tools-v2`, `contracts/{tools_v2,execution_v2}.py`,
   `contracts/fixtures/tools-v2` and C test directories. The old
   `backend/src/devflow/tools/harness.schema.json` moved to the single formal
   schema location; `tools/validation.py` now reads the formal resource.
2. `ToolRegistry.provider_exposures` plus `tests/tools/test_exposure.py` validates
   immutable catalogs, ToolRefs, profile and bounded schema artifacts. A trusted
   B verifier must validate lossless provider projection. Seven tests passed.
   B has been told the exact interface but has not supplied its verifier yet.
3. Full desktop frozen-v2 codec, strict JSON decoder, generated schema bundle,
   semantics, generator/check script and tests. Desktop build and 86 tests passed;
   parity corpus includes 406 cases and 39 semantic counterexamples. See
   `desktop/docs/session-c-codec.md`.

All child agents finished their assigned work. Their changes are in the shared
worktree. Do not regenerate or overwrite A/B files. Full contracts.check may
reject unpublished new schemas until A completes the agreed 2.1.0 release.

## Cross-chat agreements

- A `01a246b4-09f9-79d3-a4e5-11a45c91e53c` accepted independent tools-v2 paths,
  owns shared catalog/manifest/freeze and backend dependency/package data.
  A added unidiff 0.7.5 to the lock; package data needs tools-v2 JSON files.
- A is preparing desktop-v1 K7 authentication/ready/shutdown contracts.
  Current proposal: `desktop/docs/session-c-g0.md`. K6 content reads are pending.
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

C4 now has a bounded single-Run store, validated snapshot ownership, shared SSE,
immutable text reduction and snapshot refresh for all non-text events. Desktop
build and 113 tests pass (27 new store/transport cases). See
`desktop/docs/session-c-store.md`. Restricted IPC/workbench integration and
managed startup/exit remain pending K6/K7; do not mark C4/C5/C6 complete.

A is implementing `api/desktop.py`, `api/content.py` and `desktop-v1` schema;
B is implementing `FixedToolProjection` for the trusted exposure verifier.
Continue C4 IPC, C5 views, C6 lifecycle/package and gated C8/C9 per the main plan.
Preserve the entire original goal and commit each verified C-only round.
