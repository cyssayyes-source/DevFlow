# A62 Implementation Boundary

This round provides the durable nonsecret desktop profile registry consumed by
the later authenticated configuration API. It does not publish routes, enable
the default CLI or read credentials. One config ID identifies one model choice;
changing the model or any binding creates a new immutable config version.

## Files And Delegation

- Root: runtime/desktop_profiles.py, intent loader integration, registry tests,
  documentation and commit.
- generation_contract: runtime/desktop_profile_preset.py and its focused tests.
- b80_review: transactional register_in helper in credentials/persistent.py,
  migration 0034_desktop_profiles.sql, focused transaction/upgrade tests.
- run_authorization_review: independent read-only review after implementation.

## Preset API

`build_desktop_read_profile(binding: ProviderBinding, *, model_id: str,
thinking: bool, streaming: bool,
catalog: InstalledNativeCatalog) -> FrozenRunProfile` is pure, uses no I/O or
secret lookup and returns the fixed `desktop_readonly_v1` preset.

ModelBinding.thinking is bool; require an exact bool. Explicit provider_id determines
api_profile; no URL/display-name inference. OpenAI thinking must use supported
ModelBinding semantics. Use explicit LangChain adapter langchain_models_v1,
capability version desktop-readonly-v1, current GRAPH_VERSION/state. Stable
profile ID derives from config_id with SHA256, profile_version=config_version.
Catalog actor aliases are list_files/read_file/search_text from the exact three
installed bindings. Capabilities are only workspace_read.

Local preset limits: max_output_tokens=4096, timeout_seconds=60,
max_tool_calls=4, CapacityPolicy(32768,24576,4096,1024), ByteEstimatePolicy tied
to exact profile hash with version desktop-byte-estimate-v1 and 1/1024/32/64.
These are local estimates/limits, not assertions of remote model capacity.
PlanRequirements goal original_request, semantic criterion request_addressed
for original_request, no added constraints, workspace_read capability,
max_steps=8. LoopPolicy desktop-readonly-v1/version1 with limits
128/8/3/4/3/3/3. This preset cannot claim machine validation passed.

## Storage

New table desktop_profile_versions, PK(config_id,config_version), FK to
provider_configurations. Columns: config_id, config_version, proposal TEXT
(strict JSON object), profile_document TEXT (strict JSON object), profile_hash
(64 lowercase hex), created_at. Immutable update/delete triggers. Retain all
history. No rewritten old rows, current pointer or shadow config head.

Add SqliteProviderConfigurations.register_in(tx,binding,*,expected_version)
with the original register behavior but no internal commit. `register` wraps
it in one UoW/commit. Require original database transaction ownership. The root
will write profile and command receipt in the same transaction.

## Registry Semantics

The main-owned proposal has config_id, expected_version (null only creation),
provider_id (openai/deepseek), endpoint (SDK base HTTPS URL), credential_ref,
model_id, thinking, streaming. No arbitrary graph/adapter/catalog/prompts,
secret value or environment name. Exact validated/canonical proposal is the
idempotency body. New version is 1 or expected_version+1.

Original key/body receipt resolves even after later update/revocation. An
ambiguous timeout never authorizes a new ID/key or automatic overwrite. Updates
and revocation refuse while any nonterminal Run references the config; original
Run/profile/intent facts never mutate. Existing non-desktop config IDs cannot
be adopted. At most 64 current managed choices. Reads distinguish current,
historical and revoked. Snapshot uses actual heads, verifies profile bytes/hash
and complete binding, and returns TrustedRunProfiles; instructions/preset must
still match. Source corruption causes shared storage_fault. Legitimate CAS,
busy, revoked and unavailable errors are ordinary refusals.

Register and revoke require original directory lease/current healthy admission
and lifecycle gate. Reads/receipt resolution do not dispatch or grant execution.
Registry never installs or enables tools; caller provides exact registered
native catalog and bindings. Generation prepare can use a trusted loader to
obtain a fresh snapshot; consumed intents still use their original profile.
