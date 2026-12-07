# Native Generation Main Consumer (C74)

Updated: 2026-12-07 (Asia/Shanghai).
Baseline: A60 `be5027e`, contracts 2.5.0, `desktop-generation-v1`.

## Delivered Boundary

`GenerationCodec` consumes the released schema and Python semantic rules.
The generated bundle includes the tools-v2 reference dependency; source hashes
are checked by `npm run contracts:check`. Strict JSON, UTF-8, integer spellings,
request/response byte limits, immutable summary bindings and Run invariants are
checked before use. This does not extend the frozen 19 operations.

`DesktopLifecycleClient.createGenerationClient()` creates and caches a dedicated
`DesktopGenerationClient` only for the original compatible handshake declaring
`desktop-generation.v1`. It shares the original private loopback binding and
retirement. It exposes only `prepare`, `confirm`, `resolve`, and `revoke`, using
the four fixed POST routes. Neither `workbench.create` nor `run.observe` enables
it. No renderer IPC, application startup wiring or production capability is
installed by this round.

The client accepts the two exact error envelopes and validates their HTTP/code
pairings. It refuses redirects, changed response URLs, invalid media/cache
metadata, ambiguous bodies and byte-limit violations. Requests have bounded
timeouts and concurrency, and no automatic retry. HTTP reader cancellation and
late aborted responses release their readers/listeners. Retirement does not
claim to cancel backend execution or establish safe exit.

## Native Broker

`NativeGenerationBroker(client, options)` is constructed only by trusted main
composition. Its options require the current document/Workspace/Session context,
readiness, a current `getRun` snapshot reader, native `showMessageBox`, and an
immutable exact ProviderBinding-to-environment-name mapping. There is no mapping
from renderer Provider settings or probe grants. The target match includes
configuration/version, provider/profile, endpoint, credential reference and
purpose. Main reads only the matched environment name after native approval.

`prepare` retains the original key/body and returns an opaque local handle plus
the validated immutable summary. Replays must retain all immutable fields and
the original selection. `confirm(handle)` accepts no renderer confirmation body.
It checks a fresh status, original selection, expiry and readiness; the native
prompt uses the original root/model/endpoint/profile/catalog/source facts and
all seven budgets. Cancel is the default. Label-breaking text is escaped and an
oversized complete prompt is refused rather than truncated.

The broker sets a local attempt latch before reading the credential. Once that
point is reached, no error, timeout, re-prepare or `confirmable=true` observation
permits the handle to upload again. The transport separately retains up to 1024
nonsecret intent-owner/ID attempt identities without eviction. The broker holds
at most 64 nonsecret entries; capacity refusal does not evict an unknown action.
Secret values are not stored in entries, results, errors or generic commands.
Only active request work owns the value. This does not promise physical memory
zeroization of JavaScript or HTTP copies.

Credential read/validation failure before dispatch returns a fixed `not_sent`
outcome; once dispatch is attempted, uncertain errors return `unknown`. Both
retain the local attempt latch. Errors never contain the credential or the
credential reader's exception text.

After an unknown outcome, `resolve(handle)` uses only the original reference.
`execution=started` and a historical queued receipt are not current Run state.
Consumed `revoke` obtains and validates a current frozen `getRun` snapshot and
binds its Run/Workspace/Session before choosing the expected version. Unknown
revoke replies retain the original key/body. Only a validated explicit
`RUN_VERSION_CONFLICT`/`RUN_VERSION_REQUIRED` refusal clears that request so a
later explicit user action can obtain a fresh version. Unused revoke uses null.

`invalidate()` cancels active requests and rejects late native approval, including
an A-B-A selection change. Original receipt handles remain readable. Replacing
or revoking trusted Provider configuration must **close** the broker and discard
it; invalidation alone does not replace its immutable configuration mapping.
Lifecycle retirement closes the underlying generation channel.

## Verification

- `npm run build:electron`: all six schema bundle checks and TypeScript passed.
- Combined generation broker/codec/client and existing lifecycle/owner-handshake
  suites: **65 tests passed in 6.858s**, no skips.
- Eight codec tests include **135 Python/TypeScript positive and negative
  parity cases**. No live service or credential is used by the reference codec.
- Fifteen transport tests include real authenticated loopback HTTP for the four
  routes with a test-owned synthetic producer. They cover response correlation,
  single-attempt history, capacity, deadlines, strict errors and retirement.
- Sixteen broker tests use injected native-dialog and credential callbacks.
  They cover ordering, cancellation, navigation/expiry/config changes, reply
  loss, source/summary substitution, historical receipt versus current version,
  explicit version refusal and original unknown-request replay.
- Independent read-only review found no remaining blocking issue after the
  version-refusal correction.

Initial failures are retained: the codec test expected at least 140 cases while
the constructed matrix has 135; a v2 handshake fixture omitted its required
`desktop.owner_watch` capability; the new fetch body needed a concrete Buffer
copy for the current TypeScript DOM types. The first broker run had 13/14 pass
because its current-Run adapter treated `getRun` as a bare Run. It now validates
the actual frozen RunSnapshot and reads its `.run`. No contract was relaxed.

## Remaining Integration

The installed baseline is still C62 `31b10c5`. A61 active bootstrap and the
trusted Provider configuration registration are pending separate stable
handoffs. Concurrent Provider UI/vault changes were not included or interpreted
as generation authority. This round does not read real credentials, contact a
Provider, make paid requests, rebuild a distribution or repeat A60's runtime
matrix.

Native dialog callbacks were tested, but an actual Windows dialog's layout and
readability have not been verified. The 24,000-character construction limit is
not OS rendering evidence. Native UI acceptance, installed active shutdown,
restart/receipt persistence in trusted main, and actual production generation
remain separate work. The generation capability grants neither general
`run.control` nor machine validation success.
