# A63 Internal Task

This is an implementation task, not a released capability.

Owner split: root edits API/server/bootstrap/composition/docs/release. The
generation_contract agent edits only contracts/desktop_profiles_v1.py,
contracts/schemas/desktop-profiles-v1/profiles.schema.json and
contracts/tests/test_desktop_profiles.py. b80_review edits only
tests/api/test_desktop_profiles.py after the adapter exists. All use apply_patch;
no agent commits. Preserve other chats' files.

Adapter now exists: devflow.api.profiles.DesktopProfilesApi(session, registry,
*, intents=None, owner=None). With neither it reports registered_only; both
must be the original bound loader/owner and yield current_on_prepare. Server
keyword profiles=api. Tests may use real RuntimeFixture stores/catalog plus
DesktopLifecycle/database/health/lease; no fake registry. Cover real sockets
mutation/resolve/history/current/key conflicts, malformed auth/instance/body,
source SQL fault and delayed original worker cancellation/HTTP close joining.
Do not duplicate A62 storage matrix or run model HTTP. Root owns CLI integration.

## Fixed Wire

Capability desktop-profiles.v1, seven POST routes under /desktop-profiles/v1/:
register, revoke, resolve-register, resolve-revoke, get, list, history.
No query/header aliases. Outer instance_id is the current DesktopSession.
Request 16384 bytes, response 262144 bytes. Every object is closed.
Endpoint proposal: HTTPS SDK base, up to 2048 chars, canonicalized by the
runtime before receipt hashing. No credentials/env names/profile overrides.

RegisterRequest: instance_id, idempotency_key, proposal.
Proposal: config_id, expected_version (null or positive safe int less than
MAX_SAFE_INTEGER), provider_id (openai/deepseek), endpoint, credential_ref,
model_id, thinking, streaming. OpenAI thinking=true is invalid.
RevokeRequest: instance_id, idempotency_key, config_id, expected_version.
GetRequest: instance_id, config_id, version (null or positive safe int).
ListRequest: instance_id, after (empty string or Id), limit (1..50).
HistoryRequest: instance_id, config_id, after_version (0..MAX_SAFE_INTEGER),
limit (1..50). Resolve routes use the original mutation request kind.

SelectionMode: registered_only | current_on_prepare. This describes the
composition selection policy, never admission, credential availability or
Run dispatch. Historical/revoked records remain visible in either mode.

ProfileRecord: proposal, provider_binding (reuse generation ProviderBinding),
model_profile (reuse v2 ModelProfile), profile_id, profile_version,
profile_sha256, policy (closed object: policy_id=desktop-readonly-v1, version=1,
max_output_tokens=4096, timeout_seconds=60, max_tool_calls=4), tool_catalog,
capabilities (exact [workspace_read]), created_at, status
(current/historical/revoked), revoked_at (Timestamp|null).
Use original persisted profile projection; do not expose prompts/internal paths.
Validate provider/model/config/version/credential/model_id/thinking cross-fields,
profile version == binding version == (expected_version or 0)+1, valid status
and revoked_at pair. Model profile must langchain_models_v1 and capability
version desktop-readonly-v1. Exact integers only, no float/bool equivalence.

MutationReceipt: original A62 ProfileMutationReceipt fields, unchanged.
MutationResult: instance_id, selection_mode, receipt (nullable), record
(nullable). Both null or both nonnull. Exact receipt config/version/hash matches
record; receipt is historical, record.status is a later observation.
RecordResult: instance_id, selection_mode, record (nullable).
ProfilePage: instance_id, selection_mode, items (<=50 ProfileRecord),
next_after (Id|null). Strict ascending unique config ids, no historical entries;
nonnull next_after equals last item config_id.
ProfileHistory: instance_id, selection_mode, config_id, items (<=50),
next_after_version (positive int|null). All items bind config_id; strictly
increasing versions; nonnull next equals last version.
Error: error_code fixed uppercase safe code up to128, no exception text.

Codec API: profiles_from_json(kind, bytes), profiles_to_json(kind, value),
validate_profiles(kind, value), SCHEMA_URI/MAX_REQUEST_BYTES/MAX_RESPONSE_BYTES.
KINDS includes Proposal/ProfileRecord/MutationReceipt plus all above kinds.
Unknown/duplicate/malformed/deep values fail generically with ContractError.
Pagination is bounded keyset observation; a final empty page is allowed.

## Composition

Root adds explicit --desktop-readonly-agent CLI selection, metadata default
unchanged. Original owner watcher/pipe remains required for normal CLI mode.
This trusted mode prepares original read@5 catalog, enables only untouched
initial disabled revision1 definitions with original audited evidence, refuses
later disabled/revoked states, and allows empty TrustedRunProfiles with a trusted
registry loader. This flag selects fixed workspace_read policy, not a Run grant.
Fresh prepare verifies current snapshot; old intent replay bypasses it.
No renderer/secret/URL-based implicit policy selection. API source workers are
joined before original request task ends, including repeated cancellation.
