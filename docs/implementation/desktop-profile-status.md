# Durable Desktop Model Choices (A62)

This is an internal trusted-composition API. It does not publish a configuration
route, activate execution in the installed command line, or turn renderer
settings, a connection probe or a credential reference into a generation grant.
The next integration must expose the bounded nonsecret registration exchange and
explicit installed activation through the original desktop lifecycle.

## API

`DesktopProfileRegistry(database, health, lease, catalog, metadata, *, clock=...)`
requires the original data-domain lease and a previously installed native read
catalog. It does not install or enable tools. `DesktopProfileProposal` contains:

```python
DesktopProfileProposal(
    config_id="primary",
    expected_version=None,
    provider_id="openai",              # explicit openai or deepseek
    endpoint="https://api.openai.com/v1",  # SDK base URL, canonicalized
    credential_ref="main_credential_reference",  # opaque, never the secret
    model_id="explicit_model_id",
    thinking=False,
    streaming=True,
)
```

One configuration ID denotes one model choice. Updating the binding, model or
mode requires the current `expected_version` and creates the next immutable
version. OpenAI maps to `openai.responses.v1`; DeepSeek maps to
`deepseek.chat-completions.v1`. No hostname, display name, list order or probe
result selects the runtime protocol. Both modes are exact booleans; OpenAI's
current profile rejects `thinking=True`.

- `register(proposal, *, idempotency_key)` returns `ProfileMutationReceipt`.
- `revoke(config_id, *, expected_version, idempotency_key)` returns the same
  receipt type, with action `revoke`.
- `resolve_register(proposal, *, idempotency_key)` and `resolve_revoke(...)`
  only read the original command; absence is `None`, not permission to retry.
- `get(config_id, *, version=None)` returns an immutable `DesktopProfileRecord`
  or `None`. Its status is `current`, `historical` or `revoked`.
- `list_current(*, after="", limit=50)` includes revoked heads. The next keyset
  position is the last returned configuration ID. `history(config_id, *,
  after_version=0, limit=50)` uses the last version instead. Limits are 1..64;
  pages are independent observations, not a promised cross-page snapshot.
- `snapshot()` verifies current bindings and exact current presets and returns
  `TrustedRunProfiles`. It neither starts an owner nor chooses a default.

Registration, profile bytes/hash, provider head/audit and the command receipt
commit in one SQLite UoW. Migration 0034 adds immutable profile history without
backfilling existing configurations or shadowing the provider head. Existing
non-desktop IDs cannot be adopted. Revoked choices cannot be reactivated by
this API; an explicitly new choice needs a new ID. Up to 64 unrevoked managed
choices are allowed. Original receipts remain readable after update/revocation.
Changed content under the same key is an idempotency conflict.

Any nonterminal Run referencing a configuration blocks its update or revocation,
including a queued Run. This API does not cancel an active Run or move it to a
new configuration. Register/revoke require healthy admission, the original
lease and lifecycle ingress; resolution remains read-only during maintenance.
Persisted profile/receipt/catalog faults synchronously close shared health.
Ordinary CAS, capacity, revoked and in-use refusals do not fault storage.

## Fixed Preset

`build_desktop_read_profile` is pure. Its versioned local policy uses
`langchain_models_v1`, the existing root graph/state version and exactly the
installed `list_files`, `read_file`, `search_text` bindings with `workspace_read`.
It accepts no caller-supplied graph, catalog policy, prompt or execution scope.

The preset fixes 4096 output tokens, 60 seconds per request, four calls per model
step, capacity 32768/24576/4096/1024, and the explicit byte estimate policy
`desktop-byte-estimate-v1` (1/1024/32/64). These are local conservative estimates
and limits, not claims about a provider's advertised capacity. The original
requirements, four role instruction hashes and bounded loop policy are frozen
with the profile. Its single semantic criterion does not establish machine
validation passed.

The profile ID derives from the configuration ID, its version follows the
configuration version, and its hash covers the entire canonical profile. Reads
of history retain historical policy bytes. A fresh snapshot rejects a changed
preset or instruction version rather than silently rewriting it.

## Creation And Main Handoff

`RunCreationIntentService(..., profile_loader=registry.snapshot)` is an optional
trusted Python injection. Only a fresh prepare calls it, after checking the
original request key. Confirm reconstructs the original profile from the
intent, rechecks the original provider version and never selects a replacement.
Consumed confirmation/creation receipt replay does not call the loader.

Registration is not current-instance activation. A61's default installed CLI
remains metadata-only and its explicit `DesktopExecutionOptions` remain fixed.
The forthcoming wire must report committed choices separately from activated
ones, provide original-key resolution and bind main's immutable candidate to
the exact returned provider/version/endpoint/model/profile. No implicit backend
restart is allowed while active or unknown work remains.

Main still needs an explicit exact ProviderBinding-to-credential-source mapping.
Opaque references do not name backend environment variables or authorize vault
access. Configuration replacement/revocation must close the corresponding C74
broker while retaining attempted confirmation identities for secretless
resolution. Each Run still requires its own native confirmation and A60's
single-use in-memory credential exchange. No real credentials or paid requests
were used in this round.

## Evidence

New tests live in `tests/runtime/test_desktop_profile_preset.py`,
`test_desktop_profiles.py`, `test_desktop_profile_intents.py` and
`tests/storage/test_provider_configuration_transactions.py`,
`test_desktop_profile_migration.py` (31 new cases in total).

- Pure preset: six cases, 19.600 seconds, no skips.
- Registration: nine of the first ten cases passed in 48.609 seconds. The
  missing-head fault injection hit the existing retained-head trigger; dropping
  that trigger only in the corrupt temporary fixture made the intended case
  pass in 4.069 seconds. Production retention was not relaxed.
- Actual registry/intents, two SQLite stores and registered Windows owner:
  four cases, 29.781 seconds; queued in-use refusal: one case, 6.390 seconds.
  Original trigger/snapshot facts are used; no model or graph execution occurs.
- Transaction helpers and migration, including existing configuration tests:
  16 cases, 4.057 seconds. Upgrade 33 to 34 preserves every old table row and
  adds no inferred desktop configuration.
- Existing profiles, profiled creation, original intents and architecture:
  37 cases, 69.408 seconds, no skips.

Earlier test-only corrections were a preset publication method name and an
intent fixture helper shadowed by `RuntimeFixture.service`. They were corrected
without changing production behavior. Checks and independent review performed
after these results are recorded in the round's progress entry.

B's independent review reproduced a P2 in 3.625 seconds: an invalid non-null
`revoked_at` was filtered out before head validation, yielding an empty snapshot
with healthy status. Snapshot and registration capacity now share a streaming
head validator before excluding valid revocations. The permanent real SQL case
checks source fault plus zero registration writes; valid revoked capacity and
missing-head controls also remain covered. The initial three-case fix check
passed in 11.900 seconds before consolidating the shared validator.
The final complete registry suite passed all 11 cases in 48.004 seconds.
Normal-import, nonincremental strict mypy passed the four changed production
modules. Its final pass followed an explicit list annotation needed after the
streaming-head refactor; no runtime behavior changed for that type correction.
B independently reran the exact malformed-revocation case in 3.644 seconds,
confirming zero registration writes and shared storage fault for both entry
points. No remaining concrete defect was reported in that narrow review.
