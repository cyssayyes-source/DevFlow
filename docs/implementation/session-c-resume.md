# Session C recovery checkpoint

Updated: 2026-12-06 (Asia/Shanghai).

Current C chat: `01a246c6-161b-75d0-95b2-9d6607bfff4e`.
User authorized completing all C responsibilities, committing every verified
round, and direct coordination with A/B. Preserve A/B changes in shared main.

## Completed commits

- `a8b8a3c`: six-tool native facts, patch preflight, read-only/process/Git tools.
- `7da23aa`: bounded authenticated HTTP/SSE desktop transport.
- `5b4b95a`: real Windows supervisor crash/Job kill-on-close evidence.

## Work prepared for review and commit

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

## Immediate user priority: Codex chat repair

User asked to protect current C first, then repair A/B and resume their work.
Read-only diagnosis confirmed A/B each failed seconds after remote compaction.
Their compacted replacement_history preserves synthetic function_call_output
items without call_id (A: 8, B: 7); names are codex_app.send_message_to_thread
and agent.goal_objective. Normal tool pairs have call_id. Current C also has
these synthetic items but had not compacted at diagnosis time.

The custom provider is YiAPI over Responses HTTP. Official Codex config supports
model_providers.custom.capabilities.remote_compaction = "unsupported" for local
compaction. Original config backed up at
`C:/Users/24586/.codex/config.toml.before-compaction-repair-20261206`, and this
setting was added. Its runtime effect still needs verification; A/B already
persisted invalid compaction history is not automatically repaired by that edit.
No chat records/database have been edited yet. Do not invent call IDs or delete
history. Prefer supported app-server recovery if available; otherwise keep exact
backups and narrowly convert synthetic unpaired items to ordinary context only
after understanding loaded-session persistence. Global setting needs no further
permission: user explicitly requested repair.

After chat repair, resume C4 single-Run store/subscription/IPC, C5 views, C6
lifecycle/package and gated C8/C9 per the main plan. Preserve the entire original
goal; none of these remaining areas are declared complete.
