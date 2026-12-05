# A4 source ledger, round 11

Implemented and verified. Owned paths are migration0014, runtime/sources.py,
tests/runtime/test_sources.py and this file. No commit; parent integrates.

Round12 review fixes are implemented. All 27 source tests passed, then the added
real FrozenV2RequestMeter/OpenAIProvider/Gateway test passed after the parent's
models.py counter validation correction (28 distinct source tests). Strict
nonincremental mypy of the updated sources.py passes. The earlier 21-test evidence
below is retained as the initial round, not substituted for the current round.
The parent-fixed Gateway suite passed all 29 tests.

The temporary migration0014 syntax typo at line24 was fixed before production
verification; tests/runtime/test_runs passed all 18 fresh-database tests.

Stable construction: `ContextSourceService(database, artifacts, writer)`;
`artifacts` is InternalArtifactReader, `writer` is ArtifactWriter. Both may be the
same LocalArtifactStore. Database metadata is always reread before source use.

- `acquire(run_id, source_id, *, kind=..., expires_at=None, server_now) -> AcquiredSource` supports
  `artifact`, `trigger`, `input`, `formal_result`. Content bytes are obtained from
  the real registered artifact or eligible current message. Message hashes are
  exact UTF-8 body hashes. Formal results require explicit run_source_messages
  selection, the actual terminal Run/result pointer and matching message version.
- `invalidate(tx, run_id, source_id, expected_validity_version, status, reason,
  actor, server_now) -> SourceVersion` is explicit CAS with immutable history.
  Invalidated sources cannot become active implicitly through reacquisition.
- `prepare_unit(acquired, *, unit_id, ordinal, mandatory=False, priority=0,
  server_now) -> ContextUnit` is the pure source representation constructor.
  Trigger/applied input preserve exact original user bytes/provenance. Formal
  history uses B's existing HistoricalRunResult/historical_result_unit, retaining
  original Run ID/status, formal message ID/version/hash, Session/Workspace and
  current SourceVersion in explicitly marked optional historical user data.
  Its source hash is the original body hash, distinct from representation hash.
  Registration reconstructs this representation from authoritative source facts;
  a caller-created or mutated AcquiredSource does not confer authority.
- `prepare_context(run_id, prepared: PreparedContext) -> ContextPublication`
  validates B's context-v1 codec and publishes four artifacts outside the UoW.
- `register_context(tx, identity, publication, server_now) -> RegisteredContext`
  rechecks actual source facts, current Run/epoch/input/context and frozen model
  profile, then registers all four artifacts and immutable assembly atomically.
- `source_check(tx, basis: DecisionBasis, server_now)` matches the persisted exact
  assembly/guard and rereads current eligible source facts and expiry. It is the
  callable injected directly into ModelGateway. Initial unsupported plan or
  nonempty evidence provenance rejects; empty evidence digest is SHA256 of `[]`.

Preparing a context does not authorize a model request or tool execution. B's
builder stays pure; A source metadata is authoritative, not a caller's guard hash.
Generic context-v2, plan/evidence ledgers and orchestration are outside this unit.

## Actual registration and callback rules

AcquiredSource carries immutable source/content bytes and canonical provenance
JSON. Messages are eligible only in the current Session/Workspace. Applied input
must match its immutable original text/hash/watermarks and exactly one confirmed
batch including its exact input ID/hash. Formal history binds terminal status,
actual result_message_id, explicit selected version, and the exact UTF-8 body
(including registered projection bytes when content_ref is used). No initial
snapshot is used as a replacement for current facts.

Migration0014 retains immutable context_source_versions, including scope, content
version/hash, validity version/status/expiry, actual provenance, actor/reason/time.
An invalidated entry cannot reactivate through reacquisition. Existing same-ID
content changes reject; future supported revision semantics require an explicit
new authorized registration path. Source invalidation is an internal trusted
capability, not an exposed renderer/API mutation.

Context publication is service-issued and HMAC-bound to its immutable bytes and
four ArtifactRecords. Register_context checks candidate sources as well as selected
ones, current Run/epoch/input/context and graph identity, frozen model/catalog,
source body and provenance, and atomically registers input/manifest/assembly/
exposure. Same assembly ID/content returns the original references on restart;
different content is an idempotency conflict. Publication retries may leave
unregistered blobs, consistent with the shared ArtifactStore policy.

Initial selected units are one exact source per one bounded message. Trigger/input
use real user-message provenance. Formal history uses the explicit B historical
representation and cannot be made mandatory instructions. Raw artifact semantics
come from its immutable registry kind, included in the source's immutable facts.
Only the dedicated `context_instruction` kind can become a system instruction;
the trusted runtime must register that kind only for approved product instructions,
never model/repository/tool text. `tool_data`, `tool_evidence`, `tool_result` and
`tool_observation` become fixed marked user data with Run/source/ref/kind identity,
explicitly not current instructions or proof of verified execution. Unknown kinds
reject. Such data does not replace adopted tool-call authority or replay support.
Source bytes remain exact; wrapper metadata and role are reconstructed and checked
at registration, including the 65536-character whole-message bound. No truncation.
Multiple source/multiple-message replay and assistant/tool continuation remain
unsupported. This is not the complete Agent ContextBuilder orchestration.

The ModelGateway source_check callback is directly injectable. It verifies stored
assembly/guard/current eligibility and every model step referencing that assembly
against the registered input reference, role/profile, measured input bound,
counter version and max output capacity. This prevents reusing a valid context
hash with another request bundle. Source denial does not poison the UoW, because
ModelGateway must still account for real late usage when refusing adoption;
registration/invalidation mutation errors do poison it. Meter correctness and
provider projection remain owned by the actual B meter/tool guard, not inferred
from a DTO. This context-v1 registration path now explicitly rejects nonempty
generic exposure and all nonempty legacy request.tools. The legacy B meter accepts
its tool list separately and the context-v1 manifest does not bind that list;
therefore neither a tool_check success nor a larger claimed token bound proves
the requested tools were measured. Exact tool-bearing binding is deferred to the
distinct model-v2/context-v2 integration. Existing independent Gateway tool-chain
tests are unchanged. Source tests now include an offline Provider request showing
actual source invalidation still settles 27 tokens and releases the reservation.

## Verification

- `.venv/Scripts/python.exe -m unittest tests.runtime.test_sources -q`: 28 passed after consumer fixes.
- `.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/runtime/sources.py`:
  passed with normal imports and strict configuration.
- `.venv/Scripts/python.exe -m unittest tests.runtime.test_runs -q`: 18 passed.
- `git diff --check`: no whitespace errors (shared-tree CRLF notices only).

Tests use real business SQLite, artifact store, B ContextBuilder, and actual
LangGraph/SQLite application for guidance. Covered scope, unregistered/unknown
sources, current-message version, projected formal result I/O race, pending input,
expiry at registration/use, CAS and rollback, immutable history, changed body,
forged publication, publication-to-registration input/invalidation race, partial
artifact rollback, restart reuse, actual ModelGateway input swap/understated
bound, unsupported plan/evidence, and accounting-safe freshness denial.
