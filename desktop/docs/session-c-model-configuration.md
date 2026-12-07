# C87: selected settings to original runtime configuration

## Implementation

`GenerationConfigurationModel` consumes the existing non-secret provider/model
settings and the fixed generation preload bridge. It provides a retained owner
for profile synchronization before Send, with current selection invalidation,
original unknown request retention, explicit resolution and exact record checks.
It has no prepare/start, key-read, model-probe or network method. It does not
construct a Run request or seven hidden budgets.

`selectedGenerationModel(settings, {thinking, streaming})` copies only the
selected provider's ID, explicit runtime family, endpoint, selected model and
one vault/environment reference. Provider and model must be enabled/present.
Thinking and streaming must be supplied explicitly. Ambiguous or absent key
sources refuse. Arbitrary extra fields such as apiKey are never copied.

The new main-only `generation:inspect-profile` IPC receives this bounded
selection, validates and canonicalizes it through the existing codec, and derives
a stable config ID from the canonical pair of local provider-config ID and model
ID using SHA256. Different models have separate immutable profile histories;
endpoint, credential-source or options changes use CAS on that same model's head.
The endpoint and vault scope are revalidated before authenticated current-head
get. Renderer cannot supply the derived config ID or expected version to this
read operation. Its response contains the normalized non-secret proposal,
original current record (or null) and actual selection mode. It grants no Send.

The controller reads original main history and current head. An exact original
mapping is reused. Otherwise it registers a proposal against the observed
version/null with a new request key. It re-reads head/history before publishing
ready, so a receipt does not establish that a displaced profile is current.
Revoked heads and registered-only instances refuse. An active-Run update refusal
remains rejected; there is no automatic mutation retry or revoke.

Unknown backend/IPC replies preserve the original key/body in the controller
and C85 journal. Settings changes cannot replace the pending request. Resolve
uses only that original handle; the accepted mapping must still match the
currently selected metadata. Page/process restart rediscovers pending handles
from main's encrypted history. A late head read cannot register after selection
changes, and a late mutation cannot select a different model. Main independently
retains sender/document/backend identity checks.

## Provider Boundary

The current stable runtime has OpenAI Responses and DeepSeek Chat Completions.
This controller accepts only those explicitly selected families and preserves
the actual API profile returned by backend. It never infers family from URL or
display name. An old configuration lacking explicit family needs an explicit
settings selection. Other UI presets, model lists, API Keys and probe behavior
are not removed or downgraded; additional generation protocols remain dependent
on their real A/B adapters and published schema. Existing encrypted vault keys
are passed as references and remain unread during configuration synchronization.

## Verification

Only C87 paths were extracted into `.local/c87-staged-source`. Shared frontend
refresh, Provider probe and runtime edits were excluded from the commit.

- Main build, seven contract bundle checks and renderer strict TypeScript passed.
- Final three suites: 73 tests, 4.112s, no skips. Nine new IPC/controller cases
  cover all unsupported presets, stable ID/canonicalization, current-head CAS,
  lost backend/local reply, encrypted restart, late selection, revoked/inactive
  instances, saved vault reference with zero decryptions and DeepSeek options /
  active-Run rejection. Existing profile HTTP tests exercise actual loopback.
- Initial run had one test-file load error and 27 passing tests in 1.559s.
  Node's strip-only TypeScript loader rejects parameter properties; the new
  error class now uses the repository's explicit-property pattern. The next
  44 IPC cases passed in 3.613s before the final additions. No failed runtime
  assertion or real Provider request occurred.

```text
npm run build:electron
node node_modules/typescript/bin/tsc -p tsconfig.app.json --noEmit
node --test tests/generation-ipc.test.mjs tests/native-desktop-agent.test.mjs tests/profile-client.test.mjs
```

## Remaining Work

The controller and fixed IPC are ready for the shared SessionComposer consumer.
No Send button or automatic settings synchronization is enabled by this round.
Actual loop-only create/observe wire remains unpublished (latest A70 is internal
logical-step registration), so the production UI cannot yet create compliant
Runs. C must connect this owner to the selected model and future Send lifecycle,
then verify the actual installed path. Normal main startup remains metadata-only;
no package rebuild, paid call or complete C/G3/G4/G5 claim is made.
