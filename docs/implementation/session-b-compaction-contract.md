# B6 Compaction Contract Preparation

Status: B105 source-based interface proposal, not a published schema or enabled
feature. The first-loop, conditional-publication and replay gates remain open.
This document prepares those dependencies; it does not authorize summarization.

## Current Integration Boundary

The current source was checked after B104 `13dbc5f` and A73 `64ed944`:

| Existing component | What can be reused | What it does not establish |
| --- | --- | --- |
| `runtime/ports/context.py` SourceVersion/SourceGuard | Original content/validity versions and assembly identity | Session scope, leaf coverage, immutable memory lifecycle |
| `context/builder.py` / `builder_v2.py` | Deterministic whole-unit selection and exact protected input | Summary eligibility, summary lineage or publication |
| `context/documents_v2.py` | Original model.v2 input and immutable exposure binding | A compaction-enabled manifest; frozen context.v2 explicitly requires false |
| `agent/decisions.py` SummaryCandidate | A candidate/source/coverage reference shape | Summary content validation, ready/adopted or current-summary selection |
| `agent/role_output.py` / `role_instructions.py` | Strict four-role proposals and trusted instructions | Compactor schema or instruction; both deliberately reject that role |
| `runtime/ports/logical_model.py` | Original logical-step receipt and typed loop limit | A compaction task, source deduplication or publication receipt |
| `runtime/replay_sources.py` | Accepted-model/complete-tool history and original dependencies | Summary source kind; it currently also validates old attempt envelopes |
| `agent/graph_adapter.py` and stopped readers | Exact original position, task lineage and stopped saver inspection | Compaction-link proof, cross-epoch migration or adoption authority |

New large-attempt artifacts retain model.v2 input/output/continuation, so no
compaction-specific Provider transport is needed. B104's role helper is not a
compactor parser and will stay closed until a separate role contract exists.
The current A role/replay services need explicit new-attempt adoption support
independently of this work; broad protocol fallback would not establish it.

## Candidate Documents

Use an independent `context-compaction.v1` domain when A and B agree its final
schema. Do not alter context.v1/context.v2, agent.v1/agent.v2, graph.v1, the
logical-loops.v1 marker or an existing Run profile. During development keep the
candidate outside the released schema catalog; A owns publication/package data.
The following are proposed field groups, not new accepted wire payloads.

| Document | Fixed by trusted runtime | Pure B checks |
| --- | --- | --- |
| CompactionSelection | compaction_id; full GraphIdentity; workspace/session; current DecisionBasis; original requested ModelRoleRequest; config hash; policy version; selected coverage; optional predecessor | Exact types/IDs/digests; requested role is not compactor; scope consistency; bounded unique ordered coverage |
| CompactionCoverage | Ordered complete source units; each original SourceVersion and immutable ref; original Run/step/call/message identity as applicable; transitive leaf source refs; exact quote spans; protected factual records | Complete unit boundaries; no duplicate leaves or invented refs; byte/hash/range consistency using already loaded originals; bounded noncyclic lineage |
| CompactionMaterial | Approved semantic projection for those units; original projection refs/hashes; exact quotes and protected factual records | Every projection maps to covered leaves; no hidden source read; payload is bounded; no raw continuation or credential fields are part of this document |
| SummaryOutput | Model may supply section text and citations only | Strict JSON/schema; exact fields; size; citations restricted to supplied identifiers; explicit empty sections; no tools/question/role/authority fields |
| PreparedSummary | Selection hash; exact original model request/result/response hashes; validated output bytes; coverage and validation hashes; measured original/replacement sizes | Complete stop output; original request/result and source binding; all required factual records/quotes retained; deterministic bytes |
| MemoryEntry | memory_id/version; run or session scope with exact Workspace/Session/Run IDs; content/ref/hash; coverage; generation step/attempt/config; policy/created time; optional predecessor | Immutable version/content binding; bounded leaf references; scope consistency; no inferred cross-Run applicability |
| MemoryValidity | Original memory ID/version; validity version; candidate/active/stale/superseded/deleted; reason; verified time/expiry and replacement if applicable | Exact shape/time/identity; A verifies current ledger facts and invalidation dependencies, never the model |
| CompactionLink | Exact ready candidate/coverage/selection hashes, successor role request, prepared input/manifest/assembly and prepared model step | No mutation of prior step/input; successor request matches the saved original role/purpose; selection and candidate are the same objects throughout |
| StoppedCompactionLink | Full GraphPosition, original child TaskPosition, immutable CompactionLink and exact parent lineage | Actual stopped adapter/store, expected position, new marker/version, matching node writes/channel versions and no unresolved side effects |
| AdoptedCompaction | A's immutable publication receipt bound to the complete link and original selection | Shape and exact binding only; runtime remains responsible for current applicability |

SourceVersion by itself is insufficient: its source_id/hash does not say which
part of a message was covered, that a source is a terminal formal result, or
which original call had an unknown outcome. The coverage document must carry
those explicit original facts, produced by their owning ledgers. B must not
infer them from the source text or a filename.

Material and protocol evidence are separate. To verify a complete tool unit B
may consume preloaded original replay evidence under its existing validators;
only A's approved semantic projection enters the compactor prompt. Opaque
reasoning/continuation remains an immutable protocol artifact and is never
rewritten, summarized, treated as a source quote, or carried across Runs.
Eligibility additionally requires a profile-verified removable replay boundary:
only an older continuous closed segment may be selected. Current mandatory
units and protocol-required continuation stay outside the replacement coverage.
Saving an opaque artifact does not prove that a later request may omit it. The
successor must pass the existing complete-replay and Provider projection checks
after replacement; an incompatible profile yields no eligible compaction.

Proposed initial technical bounds are: 128 selected complete units, 1024 leaf
source references, 256 exact quotes/protected factual records, 64 KiB model
summary text and 1 MiB coverage/validation document each. These are finite
contract limits, not new cumulative Run budgets. A complete unit that cannot
fit is refused, never split; larger upstream material is not an invitation to
raise the old model/context document limits. Final values require consumer
review before schema publication.

## Summary And Source Rules

The model's structured body has explicit sections for goals/constraints,
decisions, execution observations, validation observations, unresolved work,
risks and omissions. Every item cites original leaf IDs from the supplied
selection. The model cannot assign compaction_id, memory_id, source versions,
artifact refs, validity status, plan completion or publication state.

Exact quotes are represented by trusted quote IDs and byte ranges into an
identified immutable source. Rendering uses the original bytes, not a model
paraphrase. Active constraints and unfinished instructions remain mandatory in
the ordinary input even when a historical quote also mentions them; being
applied does not mean an instruction is completed or no longer binding.

Execution and validation observations reference trusted factual record IDs.
Their outcome, applicable file/environment version and uncertainty are copied
from those records into the validated summary representation. Required failed,
cancelled, unknown, partial and unresolved records must remain present. Model
text cannot replace these status fields or turn exit zero into machine passed.
An optional narrative is still a model claim and cannot authorize an action.

Checks establish structural coverage and factual bindings, not semantic
equivalence of natural language. Contradictory paraphrases, omitted context and
misleading implications remain evaluation risks. The actual task replay suite
must measure these before enabling summary use; original evidence remains
available for high-risk decisions.

An adopted summary is historical data in an ordinary context unit. It cannot
be a system instruction, tool result, fake assistant continuation or public
redacted projection merely because it is a summary. Workspace memory, automatic
cross-project memory and deletion/GC services are outside this first increment.
Session reuse requires explicit formal-result scope and live leaf validity; an
adopted current-Run summary is not automatically eligible in another Run.

## Runtime And Graph Handshake

Proposed plain capabilities, pending A's transaction design:

```python
# A: original identity/selection, receipts, registration and current checks.
prepare_compaction(identity, requested_role) -> PreparedCompaction | CompactionUnavailable
prepare_summary_step(identity, selection) -> PreparedLogicalModel | ModelLoopLimit
register_summary_ready(identity, selection, prepared_summary) -> ReadySummary
prepare_summary_link(identity, ready, requested_role) -> CompactionLink | ModelLoopLimit
confirm_summary_adopted(identity, stopped_link) -> AdoptedCompaction
require_summary_adopted(identity, link) -> AdoptedCompaction
acquire_summary_source(identity, adopted, server_now) -> AcquiredSummary

# B: pure loaded-byte validation and actual original stopped graph evidence.
prepare_summary_output(selection, material, request, result, response) -> PreparedSummary
inspect_compaction_link(expected_position) -> StoppedCompactionLink
```

`PreparedCompaction` reuses one durable compaction_id and exact selection.
`CompactionUnavailable` is an explicit bounded disposition, not a blanket
exception fallback. Storage corruption, lost owner or uncertain writers remain
fault/recovery paths. The graph never fabricates ready/adopted from a nonempty
reference, elapsed time or absence of a pending task.

The graph has separate persisted stops after preparing the summary step,
receiving its one-attempt outcome, ready registration and successor link. The
coordinator drains the actual writer before reading the stopped link. It then
confirms adoption outside the graph and only a later admitted segment can pass
`require_summary_adopted` and send the successor request. A registration call
returning does not prove that its following graph checkpoint was saved.

A's conditional adoption transaction must recheck original claim/epoch/owner,
current control and applied/received watermarks, source validity including
expiry, predecessor applicability, original response adoption and the exact
candidate/input/step graph link. The transaction cannot await model or artifact
I/O. A must reserve the successor step without permitting send before adoption;
the existing step-preparation path alone is not yet this guarantee.
The resulting memory content version is immutable. A's acquired source binds
the current MemoryValidity version and all leaf dependencies into SourceGuard;
deletion/expiry/revocation excludes it from future assembly without modifying
already fixed historical inputs. No validity transition is inferred from the
presence of the summary artifact or its creation timestamp.

For new loop-only Runs, the compactor is one new logical model step and counts
once under the same max_loops. Its same-step retries do not count again and
gain no hidden retry cap. The original subsequent task step consumes its own
normal admission; a summary does not reserve or promise that slot. If the next
step reaches the typed limit, record that normal limit without claiming the
underlying task completed. This branch retains the ready candidate as evidence,
creates no successor step or CompactionLink, and does not confirm adopted.
No synthetic seven-budget or Run deadline is added.
Existing budget-mode Runs retain their frozen accounting policy. Per-call
timeout, input/output capacity, source checks and original attempt retirement
remain independent in both modes.

The design's no-repeat rule refers to new logical summary tasks over unchanged
sources after validation failure or insufficient benefit. It does not override
the user's same-step retry policy for a retryable physical transport failure.
This distinction belongs in A's persistent deduplication key and disposition.

## Recovery And Verification

| Persisted window or change | Required next action and evidence |
| --- | --- |
| Selection committed, graph not saved | Reload exact selection/compaction_id; do not choose history again |
| Summary attempt accepted, candidate not ready | Reuse original accepted response and usage; no second generation |
| Ready committed, graph not saved | Reload original candidate/ref and prepared bytes; do not re-summarize |
| Successor prepared, link not checkpointed | Reuse original step/input/receipt; send remains forbidden |
| Link checkpointed, adopted not committed | Inspect actual original stopped chain, then conditionally confirm |
| Adopted committed, acknowledgement not checkpointed | Read original receipt, validate exact link, reuse existing input |
| New guidance/source expiry/pause/cancel before adoption | Preserve original response/usage; apply original control priority; no stale adoption or successor send |
| Retryable incomplete stream or other Gateway retry_wait | Preserve original attempt/usage and retry receipt; wait/retry the same summary step under normal control, without a new logical count or hidden retry cap |
| Final unavailable response, length/tools, complete malformed summary or no benefit | Preserve evidence and deterministic fallback; no fresh logical summarization of unchanged sources; never treat this as ready |
| Damaged/missing original leaf or protected quote | Refuse adoption; optional omission must be an explicit new selection, never a silently repaired original |
| Old epoch with existing checkpoint history | Existing recovery gate remains; no new adapter or summary receipt substitutes for migration/old-writer proof |

The implementation suite must include byte-for-byte quotes (including Unicode
boundaries), source/coverage/hash/version mutation, foreign Workspace/Session,
complete tool groups, mandatory inputs, missing leaf/lineage cycles, source
expiry without context_revision changes, native continuation exclusion, both
attempt envelopes, mixed-schema refusal and no I/O in pure preparation. Actual
dual-database tests must cover every commit/checkpoint window above, rollback,
reentry, cancelled cleanup, one logical count and unchanged old codecs. Task
replay must compare outcomes with uncompressed history and retain negative
facts; token reduction alone is not a passing criterion.

## Delivery Gate

1. A/B review the source facts, successor preparation barrier and final finite
   bounds; B supplies independent schema/codec fixtures, A publishes the domain.
2. A implements original selection/ready/adopted receipts, source acquisition,
   registration and conditional publication. B implements the strict pure role
   parser and matching explicit graph/state/marker with real saver proofs.
3. Both consume the same artifacts and original owner through recovery tests.
   Only then add an explicitly selected new profile/context manifest version.
4. Run first-loop and summary task replay acceptance before enabling the feature.

B105 ran no model, paid request, new schema release or runtime activation.
Verification inspected the listed components and design 11 sections 4/6/9
plus design 12's disabled compaction gate. The existing disabled-role instruction,
disabled-role parser and context-manifest refusal tests passed: 3 tests in
2.842s, no skips. These verify today's gate, not the proposed feature. Independent
static review found three proposal ambiguities, now clarified above: a successor
typed limit creates no link/adoption, retryable partial streams retain their
original retry policy, and stored continuation does not authorize its omission.
Production sources, existing frozen schemas, source selection and current
behavior are unchanged. No compaction codec, publication service or recovery
matrix is claimed as implemented.

## B106 Loaded Leaf And Quotation Primitive

`context.compaction_sources.prepare_compaction_sources` is an independent pure
candidate. Its plain process-local inputs and outputs are defined in
`runtime/ports/compaction_sources.py`; neither module is wired into the builder,
graph, role parser or runtime. No public schema or release catalog changes.

The caller supplies an exact SourceGuard, context, current source versions,
immutable UTF-8 originals, ordered byte excerpts and optional quotation spans.
The function reuses current guard checks for workspace/context/content/validity
and expiry, hashes every complete original and requires one exact selected
source set with no duplicates, missing leaves or orphan originals. It validates
all original UTF-8, including bytes outside the chosen excerpt. Every original
must have an excerpt; overlapping/duplicate excerpts are rejected and adjacent
ones are allowed. Excerpt order is preserved, independently of source-ID order.

Quotation offsets are absolute original UTF-8 byte offsets, must lie inside the
named excerpt and on valid character boundaries, and are rendered from those
exact bytes. No model-supplied text or Unicode normalization is accepted.
Prepared excerpts contain the complete original source version/hash and byte
size, so omitted prefixes/suffixes are observable. Original CRLF, combining
characters and quoted wording survive unchanged. The immutable result binds
the complete original guard plus ordered excerpts/quotes in one canonical hash.

This primitive uses the existing SourceGuard limit of 1024 sources, 256 excerpts,
256 quotes, an 8 MiB aggregate loaded-original limit, 512 KiB excerpt bytes,
64 KiB quote bytes and 1 MiB canonical material. Escaped JSON expansion is checked
too. The earlier proposed leaf count is aligned to SourceGuard rather than
silently accepting a larger set than today's validator can verify. These are
local technical bounds, not a Run budget or a published compaction domain.

Only message/input/tool_result/file/validation leaf categories are accepted.
Summary, continuation, reasoning and credential categories are refused. A must
derive categories, scope and authorized projections from original ledgers;
this function cannot detect a caller falsely labeling an opaque artifact as a
file. It does not prove complete/removable replay units, transitive lineage,
mandatory-quote completeness, protected execution statuses or current Session
ownership. Those remain the explicit selection/coverage/publication gates above.
Its material is not itself an approved compactor prompt or an adopted summary.

Verification from the shared installed environment:

```text
unittest tests.context.test_compaction_sources -v
  10 tests, 2.998s, OK, zero skips
mypy context/compaction_sources.py runtime/ports/compaction_sources.py
  2 source files, success
architecture + existing disabled compactor/parser/manifest tests
  7 tests, 4.330s, OK, zero skips
```

These tests cover exact Unicode/newline bytes, deterministic and order-sensitive
hashes, current source/context mutation, expiry at the exact boundary, invalid
full originals, duplicate/missing sets, out-of-range/mid-character/overlapping
spans, hidden whole-original corruption, JSON escaping limits and rejected
recursive/opaque categories. No model, artifact publication, SDK, credential
lookup or external call ran. B6 activation and full contract delivery remain
unaccepted.
Independent static review of the two new modules and test found no definite
blocker. It confirmed the runtime-owned category limitation and bounded JSON
escaping allocation; it ran no additional tests or external calls.

## B107 Structured Body And Reference Parser

`context.compaction_summary.parse_compaction_summary` is the next independent
pure candidate. It accepts bounded UTF-8 `body` bytes, B106's
`PreparedCompactionSources` and an ordered tuple of plain
`CompactionFactReference` values. It returns immutable `ParsedCompactionSummary`.
This is not the proposed complete `prepare_summary_output` API: it neither
consumes a model result nor proves a complete stop, adopted attempt or source
publication. The compactor role, builders, graph and public catalog stay closed.

The unpublished local JSON shape requires all nine keys. Empty sections must
be explicit; extra keys, duplicate JSON members, fences and non-UTF-8 input
are rejected:

```json
{
  "goals": [{"text": "Historical goal", "excerpt_ids": ["excerpt_0"]}],
  "constraints": [],
  "decisions": [],
  "unresolved_work": [],
  "risks": [],
  "omissions": [],
  "execution_observations": ["original_fact_id"],
  "validation_observations": [],
  "quote_ids": ["original_quote_id"]
}
```

Narrative items can supply text and unique original excerpt IDs only. The two
observation arrays must equal the runtime-selected fact IDs in their original
category and order. All selected quote IDs must likewise be present in order;
the returned quotations come from the original prepared material, never model
text. Every selected excerpt must be cited by narrative, a fact reference or a
quote; otherwise the caller must obtain an explicit cited omission in the body.
This is citation coverage, not proof that every semantic fact was retained.

Each `CompactionFactReference` carries fact_id, execution/validation category,
original excerpt IDs and projection_sha256. It has no model-provided outcome,
permission or completion field. A must select the complete required catalog
from original ledgers and verify the projection bytes and current applicability.
This parser binds those references but does not load their projection bodies or
validate actual execution/validation statuses. There is no automatic trusted
mapping from a label such as `unknown_call` to a status. Required factual
projection validation remains a separate missing PreparedSummary requirement.

The parser rechecks material's canonical hash, SourceGuard shape, excerpt
hashes/lengths/nonoverlap, consistent source sizes/kinds, and exact quotation
UTF-8 byte slices. A fully selected original also has its source hash rechecked.
The shared `_material_bytes` extraction preserves B106's canonical document
and digest. Original bytes outside excerpts and current source validity are
unavailable here, so this does not repeat B106's whole-original/current-source
proof. Runtime must retain that original acquisition and recheck before use.

The returned canonical bytes bind the exact input body hash, material hash and
ordered fact-reference catalog hash. They preserve all original selected quote
bytes and factual references separately from the untrusted narrative. The
output is a process-local parsing result, not a prompt, context unit, memory
artifact or ready/adopted receipt. A valid citation does not prove text such as
"everything succeeded" true; one test deliberately preserves that distinction.
No natural-language truth detector or arbitrary outcome inference is added.

Bounds: 64 KiB raw body, 256 total narrative items, 4096 characters per item,
32 excerpt references per narrative item or fact, 256 facts and 4096 references
globally across narrative, fact-to-excerpt links, fact mentions and quote
mentions. B106's material limits remain. Canonical output is capped at 1 MiB,
including JSON escaping. Rejections expose only COMPACTION_SUMMARY_INVALID and
a fixed message, never supplied source or model text.

Verification from the shared installed environment:

```text
unittest tests.context.test_compaction_summary tests.context.test_compaction_sources -v
  first: 22 tests, 3.006s, OK, zero skips
  final (including same-source kind mutation): 22 tests, 3.086s, OK, zero skips
mypy context/compaction_sources.py context/compaction_summary.py runtime/ports/compaction_summary.py
  3 source files, success
architecture + existing disabled compactor/parser/manifest tests
  7 tests, 4.751s, OK, zero skips
```

Twelve new test methods cover exact hashes/quotations, explicit sections,
injected authority/status fields, duplicate/invalid JSON, original citation
and fact/quote ordering, missing coverage, rehashed material/quote mutations,
fact-catalog binding and aggregate bounds. Independent static review found no
definite blocker; it ran no tests. No dependency, released schema, A/C/L source,
model call, credential or publication changes. Full response validation,
required factual records, scope/lineage, conditional publication and task replay
remain open gates; B6 is still disabled.

## B110 Loaded Factual DTO Preservation

`context.compaction_facts.parse_factual_compaction_summary` is an independent
pure candidate layered over B106/B107. It accepts the original body, prepared
material, exact original Run context and an ordered tuple of
`LoadedCompactionFact(reference, source_id, kind, content)`. Its plain return is
`ParsedFactualCompactionSummary(summary, context_sha256, facts, sha256)`, where
summary is the unchanged B107 parsed value and facts retain the exact immutable
UTF-8 originals. The combined digest binds the original context, summary and
ordered factual catalog including source, document kind and raw-byte hash/size.

Only these existing frozen v2 API DTO definitions are accepted:

| Fact kind | Reference category | Source leaf kind |
| --- | --- | --- |
| ToolSummary | execution | tool_result |
| ChangeSummary | execution | tool_result |
| ValidationRecord | validation | validation |
| CurrentValidation | validation | validation |

Every selected tool_result/validation source must have exactly one full original
fact, with the complete ordered set of that source's selected excerpt IDs. All
ordinary material/body checks still run. The fact reference projection_sha256
must equal both the complete original bytes' SHA-256 and SourceVersion.sha256;
the original size and each excerpt byte slice must also agree. This is a check
of full source DTOs, not arbitrary projection extraction from a larger artifact.
An excerpt may be short, but the whole original record is retained outside the
model narrative. Unknown record formats are refused, including raw tool text.

Strict UTF-8/duplicate-rejecting JSON and the existing schema validate every
record. Validation Run IDs must match the bound context, and CurrentValidation
reuses the existing API semantic validator for nested-record Run ownership.
Non-null next_cursor is refused. A null cursor alone cannot establish that this
was the first page or that the full validation ledger was selected; runtime
must still establish required-fact and pagination completeness. Tool/change
DTOs lack a Run ID, so their original ownership must come from runtime's source
ledger. There is no inferred ownership from a name, hash or call ID.

All status, uncertainty, scope/environment hashes, result references, reasons,
timestamps and record bytes remain unchanged. CurrentValidation's current
assessment is not recalculated from historical records: different historical
scope/environment hashes are allowed. Likewise exit success, model narrative,
or an old passed record never becomes fresh machine acceptance. Duplicate
source entries and fact IDs are rejected, but a ToolSummary and ChangeSummary
for the same call, or a validation record also included in its historical view,
remain distinct facts. Model citations cannot omit or replace selected facts.

Bounds are at most 256 facts, 64 KiB per original DTO and 512 KiB total factual
bytes, in addition to B106/B107 material/body/reference limits. These are local
technical bounds, not new cumulative Run budgets. Errors return only
COMPACTION_FACT_INVALID and a fixed message. No I/O, current ledger lookup,
schema publication, role instruction, builder/graph integration or adoption is
performed. Runtime must still classify trusted records, obtain current sources,
prove required selection and removable replay coverage, and conditionally
publish against the original complete model response and graph link. The
candidate is not a prompt, context unit, public projection or PreparedSummary.

Verification:

```text
unittest tests.context.test_compaction_facts -v
  12 methods, 3.243s, OK, zero skips
unittest tests.context.test_compaction_summary tests.context.test_compaction_sources tests.integration.test_architecture -v
  26 methods, 4.608s, OK, zero skips
existing disabled compactor instruction/parser and context fixture gates
  3 methods, 2.719s, OK, zero skips
mypy --no-incremental context/compaction_facts.py runtime/ports/compaction_facts.py
  Success: 2 source files
```

All first runs passed. New cases cover full original bytes/hash bindings,
ordered excerpt/fact coverage, every published status, contradictory model
narrative, shortened excerpts with hidden-record checks, malformed/duplicate
JSON, schema rejection despite matching hashes, cross-Run validation/context,
retained historical scope, explicit pagination limitation, exact input types
and individual/aggregate bounds. Independent design review identified category
pairing, raw-byte hashing, pagination completeness and historical-scope limits;
these are reflected above and in permanent tests. It ran no tests and is not
claimed as implementation review. Final implementation was locally inspected.
No existing production module, frozen schema, dependency, credential, model
call or public capability changed; B6 remains disabled.

## B112 Original Response Envelope Candidate

`context/compaction_response.py` now composes the existing envelope validators
with B110's factual-summary parser. Its independent framework-free output type
lives in `runtime/ports/compaction_response.py`:

```python
parse_compaction_response(
    *, protocol: CompactionAttemptProtocol,
    request: Mapping[str, Any], result: Mapping[str, Any],
    response_bytes: bytes, material: PreparedCompactionSources,
    facts: tuple[LoadedCompactionFact, ...],
) -> ParsedCompactionResponse
```

The caller explicitly selects `model.v2` or `model-attempt.v1`; no automatic
fallback or temporary renumbering occurs. Both protocols retain model.v2 output
and continuation artifacts. New attempts preserve their complete safe-integer
number, including 101 and the maximum; the old envelope still refuses 101.
Request/result round trips produce detached canonical snapshots using their
own existing codec. Subsequent validation and hash binding use those snapshots.

Only role=compactor, completed, response_complete=true, finish_reason=stop,
error_code=null results can pass. Output must be the original restricted_raw
reference's complete bytes, matching length and SHA256, within the existing
8 MiB model-document bound. Existing validators compare request/output scope,
profile, step, attempt, exposure/catalog and provenance. Output stop/no-tools
and exact result/output continuation metadata equality are required. The parser
does not load or verify the opaque continuation artifact itself.

The body is extracted from that checked output, then B110 rechecks the loaded
selected factual bytes, body, excerpts, quotes and original context. The result
retains protocol, complete canonical request/result hashes, immutable original
ArtifactRef and ParsedFactualCompactionSummary. Its candidate hash binds all
of these. Request-only fields absent from ModelOutput, such as request ID,
credential reference and reservation identity, remain part of the complete
request digest. Raw response whitespace is preserved by the original ref;
canonicalizing equivalent output produces a different raw binding.

This is not PreparedSummary or accepted/ready/adopted authority. The caller
must supply original registered envelopes/bytes and prove actual adoption and
retirement; local_finished_at alone proves neither. Material/context equality
does not prove the material was selected into the original input. A test
explicitly changes the source manifest under the same context/request: the
parser returns a distinct candidate hash, leaving the selection-to-input check
to the future runtime contract. Complete authorized required-fact selection,
prompt/manifest binding, current/transitive source validity, benefit measurement,
conditional publication, graph linkage and recovery gates remain open. No
compactor role instruction, role dispatcher, builder or production graph imports
this candidate, and B6 stays disabled.

Verification:

```text
unittest tests.context.test_compaction_response -v
  Initial: 13 tests, 6.305s; 12 passed, one incorrect output-version assertion.
  The test used model.v2 as the invalid version for the new envelope, although
  both branches intentionally retain model.v2 output. Corrected only the test.
  Final: 13 tests, 6.478s, OK, zero skips.
unittest compaction_facts + compaction_summary + compaction_sources + architecture
  38 tests, 5.146s, OK, zero skips.
existing disabled compactor instruction/parser and context negative-fixture gates
  3 tests, 2.688s, OK, zero skips.
mypy --no-incremental context/compaction_response.py runtime/ports/compaction_response.py
  First: one explicit-export import error for MAX_DOCUMENT_BYTES.
  Imported the constant from its actual defining module instead.
  Final: success, 2 source files.
```

The new provider case runs OpenAI/DeepSeek Generic/Attempt adapters against
FixtureTransport and in-memory artifacts, then forbids all artifact read/write,
credential resolve and transport send during pure parsing. It is four offline
adapter scenarios, not ChatModels/HTTP or real paid generation. Other cases
check both explicit protocols, full-request hashes, raw-byte refs, original
continuation metadata, failed/unknown/partial/length/cancelled results, mixed
scope/provenance, non-compactor roles, tool calls, strict JSON, size/type bounds,
fixed errors and retained factual records. Independent design review found no
blocking requirement and ran no tests; implementation was locally inspected.
Only two new production files, their test and B evidence are changed. No frozen
schema, dependency, existing producer, credential-file read or public capability
changes are included.

## B116: Deterministic Data And Original Input Binding

`context/compaction_input.py` now supplies two unpublished pure functions:

```python
prepare_compaction_data(*, material, context, facts) -> PreparedCompactionData
parse_compaction_input(
    *, protocol, request, input_bytes, material, facts,
) -> ParsedCompactionInput
```

Their frozen process-local values live in `runtime/ports/compaction_input.py`.
They carry no dispatch, source-access, ready, adopted or publication authority.
The B110 factual verification is shared before rendering and summary parsing;
its original validation remains intact. Fact IDs and excerpt references are
checked before rendering, without fabricating a narrative body.

The one data unit is canonical UTF-8 JSON with format
`devflow.compaction-data.candidate.v1`, the original context digest, B106's
complete material document and the ordered factual catalog. Each fact carries
its original reference, source ID, kind and exact full original UTF-8 text.
Whitespace, combining characters, original status/scope/uncertainty and selected
quotes survive without normalization. Model-like instructions inside source
text remain data. The renderer does not supply or approve system instructions.

The complete encoded unit is limited to 65,536 bytes, including JSON escaping
and metadata. This conservatively fits one frozen model.v2 message's character
bound. It is not the larger B106 selection bound or a measured provider token
limit. Oversized selections are rejected whole, with no clipping, splitting or
automatic fallback. Runtime must make an explicit valid bounded selection and
still use the actual dispatch meter and capacity policy.

The input parser requires an explicit model.v2 or model-attempt.v1 protocol,
validates the full original request with that codec and preserves the actual
attempt number. Its step and input bundle remain model.v2. It verifies the
original input restricted_raw reference, full raw byte size/hash, compactor
role and exact bundle/step context, model profile, catalog and exposure metadata.
It then recomputes the data and requires one user message with byte-identical
content and neutral process provenance: no model/attempt/input-entry IDs,
watermark, context revision or supersession. Other messages may only be system
instructions. No assistant/tool replay, tool calls/outcome or continuation is
allowed. Arbitrary system text is not certified as trusted by this parser.

The result retains the explicit protocol, canonical full-request digest, raw
input ArtifactRef, prepared data and exact message index. Its own digest binds
all these values. The data result separately retains material, factual-catalog
and context digests. Reformatting raw bundle JSON requires a new actual input
ref and request; reformatting the embedded data JSON is not accepted. Changing
an otherwise valid manifest, excerpt order, quotation selection or factual
catalog cannot reuse the original data message and request.

### Composition And Remaining Gates

B112 remains independently usable and unchanged. A future caller composing
both parsers must use the same material/facts and original request for both.
Equal request digests alone are insufficient: B112 can parse the same response
against another valid material catalog. Check the material digest and rebuild
the input data with the response parser's retained facts, or preserve and reuse
the exact same validated arguments throughout. The new test includes the
equal-request/different-material counterexample. There is no combined
publication or adoption API in this round.

This closes byte containment for explicitly supplied material, not proof that
the selection was authorized, complete, currently applicable or actually sent.
Original artifact access, system instructions, exposure artifact contents,
business adoption and retirement, required facts/pagination, semantic fidelity,
coverage and summary publication/replay remain runtime gates. B6 stays disabled;
no schema, existing role dispatcher or production graph enables the candidate.

### Verification

```text
python -m unittest tests.context.test_compaction_input -v
  16 passed in 6.221s; no skips.
python -m unittest tests.context.test_compaction_facts
  tests.context.test_compaction_response tests.context.test_compaction_sources
  tests.context.test_compaction_summary tests.integration.test_architecture -v
  51 passed in 9.518s; no skips.
Three original disabled-compactor/role/exposure tests
  3 passed in 3.297s; no skips.
python -m mypy backend/src/devflow/context/compaction_input.py
  backend/src/devflow/context/compaction_facts.py
  backend/src/devflow/runtime/ports/compaction_input.py
  Success: no issues found in 3 source files.
```

The new tests cover both explicit protocols, original attempt 101 and maximum
safe integer, old-protocol overflow, exact input/ref/request binding, raw fact
and Unicode quote retention, reordered/rebound material, forged provenance,
mixed scope/profile/exposure, wrong role, strict JSON/types, escaped-byte limits,
no replay, fixed errors and input/output composition. File/network calls are
forbidden during the loaded-input parsing test. The regression suite retains
four existing in-memory Provider fixture scenarios; no ChatModels/HTTP, external
model, real credentials or paid calls were added. Independent static review
covered the three production files and called codecs, found no definite blocker
and ran no tests. Its composition limitation is documented and tested above.

## B117: Original Exchange Composition And ChatModel Evidence

`context/compaction_exchange.py:parse_compaction_exchange` now takes the explicit
protocol, original request/result, raw input/response bytes and one shared
material/facts selection. It validates and detaches the original request with
its existing protocol codec, then invokes B116 and B112 using those same inputs.
It also checks the returned request/material/context/fact bindings. Callers do
not supply pre-parsed DTOs or assemble authorization from equal request hashes.

The new frozen `ParsedCompactionExchange` in the matching plain port retains
both parser results and a digest over both complete binding digests. This is
neither the proposed PreparedSummary nor a selection/ready/adopted receipt.
The result proves loaded input/output correspondence, not authorized selection,
actual dispatch, instruction trust, fresh source applicability, business
adoption/retirement, useful compression or publication. B6 remains disabled.
Existing parsers, producers, frozen schemas and graph/profile selection are
unchanged. No compactor instruction or runtime source kind is enabled.

Two new consumers run the installed ChatModels through the existing explicit
`create_attempt_provider`, using a fixed empty compactor exposure, attempt 101,
in-memory authorized artifact fixtures and offline HTTP. OpenAI nonstreaming
and DeepSeek streaming each verify that the deterministic data is preserved
byte-for-byte in the actual user message, no tools are sent, the same Provider
object supplies measurement, and measured wire bytes equal the actual HTTP body.
Each performs exactly one request and one original HTTP close, retains 13/7
measured tokens and validates its unchanged model.v2 output/continuation under
the new outer protocol. Repeated exchange parsing performs no artifact read,
write, credential lookup or transport call and changes no saved original.

A third DeepSeek consumer sends complete valid summary text but omits terminal
stream evidence. It retains the original SSE bytes, closes the original stream
and HTTP object, returns MODEL_STREAM_INCOMPLETE with no continuation and is
refused by the exchange parser. It performs no automatic retry or second send.
This verifies protocol behavior, not a Gateway retirement/adoption decision.
No real credentials, network endpoint, paid request or new dependency is used.

Initial eight tests passed in 8.128s, but independent review then reproduced a
P2 in 4.442s: generic JSON detachment before protocol validation converted an
invalid IntEnum attempt number to a normal int. The new entry now calls the
explicit original codec before detachment. A permanent test covers IntEnum
numbers and string subclasses in both protocols, plus a subclassed selector;
its targeted repair run passed in 0.099s. This is a local new-component fix,
not a change to old contract validators. The review otherwise found no definite
issue in the narrow composition scope. Final repair inspection was local.

```text
python -m unittest tests.context.test_compaction_exchange
  tests.context.test_compaction_input tests.context.test_compaction_response
  tests.integration.test_architecture
  tests.agent.test_role_instructions.RoleInstructionTests.test_unknown_role_and_compactor_stay_closed
  tests.agent.test_role_output.RoleOutputTests.test_parser_rejects_fences_duplicate_fields_oversize_and_disabled_role
  tests.context.test_builder.ToolExposureTests.test_only_actor_has_execution_exposure -v
  45 tests in 18.236s, OK, no skips; nine new cases.
python -m mypy backend/src/devflow/context/compaction_exchange.py
  backend/src/devflow/runtime/ports/compaction_exchange.py
  Success: no issues found in 2 source files, after the repair.
```

Pure cases also prove equal-request/different-material refusal, exact old/new
protocol correspondence, raw-ref rebinding, wrong original attempt, failed
result despite complete text, malformed summary, fixed nonleaking errors and
immutable returned facts. This is not a full provider-mode matrix, actual
Run/compaction ledger, semantic-quality evaluation or closed-loop publication.
All commands ended; only the two new modules, test and B evidence are in scope.

## B120: Fixed Instruction And Original Input Correspondence

`context/compaction_instruction.py` adds two independent, unpublished entries:

```python
compaction_instruction() -> CompactionInstruction
parse_instructed_compaction_input(
    *, protocol, request, input_bytes, material, facts,
) -> ParsedInstructedCompactionInput
```

The renderer accepts no source text or caller instruction. It combines fixed
code-owned rules with `compaction_summary_schema()`, which returns canonical
bytes of the same local schema used by the existing summary parser. The rules
cover allowed narrative fields/citations, exact fact and quote ID order,
complete excerpt coverage, aggregate reference/item/UTF-8 bounds and preserved
historical uncertainty. Source instructions remain data. The frozen instruction
retains its version, schema, full content and hash; its encoded size is bounded
to 64 KiB. This is not a published role schema or a second independent schema.

The input entry first invokes B116's strict original protocol/request/ref and
material/fact checks. It then requires exactly two messages: the byte-identical
current system instruction with neutral process provenance, followed by the
one original data message. Extra system messages, changed ordering, fabricated
provenance and even a validly rehashed input with altered instruction text are
refused. The binding digest includes the complete original parsed-input digest,
instruction version/hash and schema hash. The original request is not coerced
before strict-type validation. Errors are fixed and contain no supplied text.

An independent frozen port carries these values without framework imports or
ready/adopted flags. B117 remains unchanged: future consumers must pass the same
original request/input/material/facts to the instructed-input and exchange
checks, and compare their complete parsed-input bindings. Neither entry grants
selection, source access, dispatch, business adoption or publication authority.
No role dispatcher, source producer, profile, graph or frozen schema enables B6.

Two new consumers reuse the installed ChatOpenAI nonstreaming and ChatDeepSeek
streaming exchange fixture. Each proves the actual HTTP system message equals
the fixed instruction, while the original user data remains exact. The same
Provider measures the sent bytes, attempt 101 is retained, and each original
HTTP object is called/closed once. Original 13/7 usage, model.v2 output and
continuation, and repeated pure exchange parsing retain their prior assertions.
The responses are offline fixtures; these checks do not evaluate model adherence
to instructions, narrative truth, useful compression or current source validity.

```text
python -m unittest tests.context.test_compaction_instruction -v
  12 tests in 7.342s, OK, no skips.
Affected exchange/input/summary/facts/response and architecture regressions,
plus the three original disabled-compactor/role/exposure gates
  69 tests in 22.162s, OK, no skips.
python -m mypy --no-incremental
  backend/src/devflow/context/compaction_instruction.py
  backend/src/devflow/context/compaction_summary.py
  backend/src/devflow/runtime/ports/compaction_instruction.py
  Success: no issues found in 3 source files.
```

The pure cases also cover same-schema versus semantic validation, Unicode and
instruction-like source bytes, schema/content/version alteration, extra/missing
messages, forged provenance, modified facts/material, IntEnum/string-subclass
rejection, immutable return values and loaded-byte parsing without I/O. Initial
checks passed; no repair cycle is claimed. Independent static review found no
definite issue in the production/test scope and ran no tests. No real credentials,
external or paid calls, new dependencies or public capabilities were involved.
Authoritative source selection, release, conditional adoption, graph linkage,
crash replay and semantic-quality evidence remain open; B6 stays disabled.

## B122: Complete Historical Data And Request Measurement

`context/compaction_history.py:prepare_compaction_history` accepts the original
body/material/context/facts and reruns the existing factual-summary parser. Its
independent plain `PreparedCompactionHistory` contains canonical data bytes and
the content/context/material/factual-summary hashes. It is not a ContextUnit,
artifact, PreparedSummary or ready/adopted receipt. No existing producer,
manifest, graph, profile, role or released schema consumes the candidate.

The representation labels narrative as unverified model claims and all content
as historical data, not instructions or current authority. It preserves the
original source guard, ordered excerpt IDs/source IDs/kinds/sizes/byte ranges
and hashes, every exact quotation and every complete original factual document.
Fact text is retained as an exact string, preserving its original UTF-8 bytes
after decoding the enclosing JSON; it is not normalized or reconstructed from
model prose. Unknown/partial/inconclusive/not_run and historical scope/time
remain unchanged even when narrative claims success. Excerpt text outside
quotes is replaced by cited narrative, while the original coverage metadata
stays explicit. These labels do not prove semantic fidelity or prevent a model
from following malicious data; authority remains outside the generated text.

The entire representation has a 64 KiB UTF-8 bound including internal JSON
escaping. An oversized result is refused whole, with no quote/fact truncation.
The bound does not cover outer provider encoding or replace full request
measurement. A future successor must use the actual same Provider/parameters
and fixed exposure, after mandatory-unit and complete-replay checks. Source
selection, current validity and removal permission are not inferred here.
The future exchange check must use these same original arguments and bind its
complete factual-summary digest before any runtime registration or adoption.

Two new installed-ChatModels consumers use OpenAI nonstreaming and DeepSeek
streaming, the explicit attempt protocol at 101 and an actor tool exposure.
They compare fixture-selected complete historical data against the rendered
candidate, retaining the same system/current messages, Provider object,
parameters and measurement policy. A short source grows because metadata and
full facts cost space; a longer source shrinks. Both measurements remain
estimates, not exact tokenizer counts. Each sends only the rendered fixture
input through offline HTTP and proves the measured bytes equal its actual body,
the original data remains a user message, tools remain exposed, original usage
is 13/7, and the original HTTP object closes once. This synthetic baseline is
not A's source producer, an authorized replacement segment, a useful-compression
policy or semantic-quality evaluation. It creates no compaction ledger.

The initial 10-case run had seven passes and three new fixture errors in 1.070s:
missing streaming completion argument, a byte fixture below the asserted bound
and use of the compactor prompt as the wrong comparison baseline. The fixtures
now use the complete stream helper, actually exceed the bound, and compare an
explicit ordinary historical representation instead of duplicated prompt facts.
No production constraint was relaxed to make the cases pass.

```text
python -m unittest tests.context.test_compaction_history -v
  10 tests in 8.487s, OK, no skips.
Original facts/summary/sources and architecture regressions,
plus the three disabled-compactor/role/exposure checks
  41 tests in 5.663s, OK, no skips.
python -m mypy --no-incremental
  backend/src/devflow/context/compaction_history.py
  backend/src/devflow/runtime/ports/compaction_history.py
  Success: no issues found in 2 source files.
```

The eight pure cases also cover deterministic immutable output, Unicode/CRLF
quotes, partial ranges, forged facts/material/context, missing required records,
strict JSON, escaped-byte overflow and loaded rendering without file/network
access. The last check uses initialized validators; it does not claim contract
package initialization never reads schema files. Independent static review
found no definite blocker and ran no tests. No credential-file reads, external
or paid calls, dependency changes or public capabilities were added. A's source
selection/ready/adopted handshake remains absent; B6 stays disabled.

## B125: Original Formal-Result Metadata Survives Compaction

A96 `7b7e590` supplies a stable original-source observation receipt, including
formal message ownership and terminal Run status. It does not yet authorize
removal or publish ready/adopted. This independent pure increment preserves those
facts through the existing loaded compaction pipeline without deriving them from
report prose or adding another public schema.

```python
from devflow.context.compaction_formal import prepare_formal_result_fact

def prepare_formal_result_fact(
    *, material: PreparedCompactionSources,
    context: Mapping[str, Any], result: HistoricalRunResult,
) -> LoadedCompactionFact: ...
```

`HistoricalRunResult` is the existing plain context.v2 DTO. Its original fields
remain source Run ID/status, formal-result pointer/message ID/version/hash,
Session/Workspace, complete SourceVersion and UTF-8 content, with final/run_result
classifications. The factory uses its existing frozen codec before extracting
metadata, so invalid enum/types, IntEnum versions and string subclasses cannot
be normalized into valid inputs. No frozen schema or DTO is modified.

The trusted source owner explicitly classifies the original leaf as the new
unpublished `formal_result` kind. A96's `message` observations are not silently
reclassified; A97 must establish that mapping from its original selection. The
material still goes through `prepare_compaction_sources`, retaining the same
source IDs/hashes and exact loaded bytes. Old message/input/tool/file/validation
defaults and their encoded representations are unchanged.

All excerpts of each formal result must jointly cover byte zero through its full
original size without gaps. They are reconstructed by byte offset and rehashed;
the original caller order remains the fact's excerpt reference order. Complete
SourceVersion equality, message ID/formal pointer/version/hash, Workspace, and a
different source Run are checked. The supplied original body must match these
bytes exactly. Partial sources are refused, not padded or treated as complete.

The returned fact has kind `FormalResultMetadata`, category execution and a
deterministic ID over the metadata document hash. Its complete immutable content
retains all original HistoricalRunResult fields except content, plus the source
byte size and explicit candidate format. Text remains in the selected material,
quotes and model narrative; it is not duplicated as an uncompressible fact body.
The metadata hash is separate from the original message/body hash.

The shared factual validator now requires exactly one such fact for every
explicit formal_result source, rechecks its document/complete source binding,
and refuses missing facts, duplicates, wrong kinds/categories or changed hashes.
Each fact is subject to the existing 64KiB individual/512KiB aggregate bounds;
the whole input and historical representation keep their existing 64KiB bounds.
Over-limit units fail whole. No clipping, fallback to facts=(), or conversion to
an ordinary message is performed.

Pass the same returned facts tuple to original data preparation, instructed-input
validation, exchange validation and historical rendering. Existing code carries
the exact metadata bytes into both the compactor's user data and original_facts
in the historical result. Every fact ID must remain in the model's observation
references, while the actual metadata is supplied by the source owner. Model
narrative claiming success cannot change a failed/cancelled Run status or create
machine-validation evidence.

RunContext has no Session field and a source hash does not establish Run/status
truth. A different well-formed supplied origin, terminal status or Session forms
a different fact catalog and cannot reuse the original input/exchange binding.
Its factual truth still requires A's comparison with the authoritative selection
and ledger. A's future ready receipt must fix that original selection identity,
metadata catalog/hash and full input/exchange/history bindings. This helper
neither loads A's receipt nor replaces source freshness, selection, provenance,
current validation, removal, successor measurement or conditional adoption.

Verification on 2026-12-08:

```text
python -m unittest tests.context.test_compaction_formal -v
  10 tests in 0.911s, OK, no skips.
Original pure source/summary/facts/input/response/instruction/exchange/history
test classes, architecture, and the three original disabled-role/exposure gates
  93 tests in 14.341s, OK, no skips.
python -m mypy --no-incremental
  backend/src/devflow/context/compaction_formal.py
  backend/src/devflow/context/compaction_facts.py
  backend/src/devflow/context/compaction_sources.py
  backend/src/devflow/context/compaction_summary.py
  backend/src/devflow/runtime/ports/compaction_facts.py
  backend/src/devflow/runtime/ports/compaction_sources.py
  Success: no issues found in 6 source files.
```

Pure cases cover all three terminal statuses, exact Unicode/CRLF quotations,
reordered complete coverage and gaps, omission/duplication, strict original DTO
types, malformed/rehashed metadata, foreign message/scope, both explicit attempt
protocols, unchanged old message behavior, no file/network I/O and whole encoded
size rejection. Validly different origin/status/session is specifically tested
as a changed binding, not misreported as a pure-layer truth rejection. Initial
runs passed; no failure/repair cycle is claimed. Independent final static review
found no definite blocker and ran no tests.

Only six B production files, one test and two B evidence documents are in scope.
No Provider/SDK matrix, runtime ledger/graph change, dependency, real credential
or paid call was added. This is not actual A96 producer integration or summary
quality/benefit acceptance. B6 remains disabled pending the complete business
handshake and published graph/source linkage; the full B goal stays active.

## B126: Original A96 Selection Into Formal Metadata

The B-owned consumer `tests/context/test_formal_selection_composition.py` now
composes stable A96 `CompactionSelectionService.select` with B125's pure formal
result helper. It uses the original A96 runtime fixture, real business SQLite,
ArtifactStore, source registration, original role/context assembly and durable
checkpoint store. The fixture seeds historical failed/cancelled terminal rows;
this round does not claim their execution or finalization was reproduced.

The first source is an inline formal Message; the second is a registered
redacted projection loaded for its original Run. Both retain full Unicode/CRLF
bytes. The test explicitly classifies the selected message leaves as
formal_result, retains the original assembly/context/manifest binding, and
computes the source-validity digest for the exact selected subset. Complete
HistoricalRunResult values come from the authoritative selection and original
bytes. This conversion is a test consumer, not a new production A97 producer.

Two cases verify:

- The same metadata facts and complete original quotes survive instructed
  input, synthetic original request/result/output parsing and historical
  rendering. A narrative claiming success does not replace failed/cancelled
  status. Repeated selection returns the original single receipt; observed
  business rows and all checkpoint/write rows remain unchanged.
- Swapped source/message/content is rejected. A validly rebound succeeded
  status creates a different fact binding and cannot reuse the original
  exchange. Actual source invalidation then rejects a fresh selection, while
  loaded old bytes still parse as historical data without granting current
  authority. The original receipt count, graph rows and healthy state remain.

The envelopes are synthetic parser fixtures. No request is submitted to a
Gateway/Provider, and no credentials are read. There is no compactor attempt,
ready receipt, successor measurement/link, adoption, removal or publication.
No A97 in-progress implementation is imported or tested. B6 remains disabled.

Verification on 2026-12-08 used an isolated worktree at stable `15ac50f`:

```text
C:/Users/24586/.codex/worktrees/b126-formal-selection/DevFlow
D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c
  "import sys; sys.path[:0]=['backend/src','.']; import unittest;
   unittest.main(module='tests.context.test_formal_selection_composition', verbosity=2)"
  2 tests in 21.669s, OK, no skips.
```

Both cases passed on the first run. No production files or test fixtures were
repaired, no extra Provider matrix was repeated, and no independent review is
claimed. The test bytes in the isolated tree and shared tree match. This round
contains only the new B consumer and the two B evidence documents.

## B127: Candidate Original Role Preparation Boundary

A97 `6118ac9` can prepare the original ordinary context before counting its
model step, but existing released graphs do not stop between role-request
creation and entry into the model child. B127 adds that stop only in an explicit
candidate compiler. No A runtime/profile selects it in this round.

```python
from devflow.agent.role_preparation import (
    compile_role_preparation_run_graph, StoppedRolePreparationReader,
)
from devflow.runtime.ports.role_preparation import (
    ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION,
    StoppedRolePreparation,
)

graph = compile_role_preparation_run_graph(
    runtime, saver, logical_runtime=logical_runtime,
    retry_resolver=retry_resolver, max_tool_calls=max_tool_calls,
)
# Construct the original adapter with the explicit candidate identity.
# After its original segment is settled and the adapter is actually stopped:
facts = await StoppedRolePreparationReader(original_adapter).inspect_role_preparation(
    original_position,
)
```

The exact identity is `devflow-run-graph-role-preparation-v1`, state version8,
with marker `role-preparation.v1`. The existing logical/controlled/retained-tool
markers remain required. Compiler/version/state mismatch is rejected; old
compilers, profiles, GraphPort and frozen schemas are unchanged. No migration of
old positions or checkpoints is supplied.

Only this compiler adds `prepare_role` to interrupt_after. Its next root task
is the original model wrapper, whose namespace has no checkpoint or write,
including orphan/descendant writes. The original ModelRoleRequest is durable;
the graph has not entered logical model preparation for this request. Prior
business-side preparation still requires A's independent check. A later normal
advance uses the existing logical preparation path and
counts exactly its original step. No context service or compactor call is
inserted into the graph.

The ordinary immutable `StoppedRolePreparation` contains `position`, direct
parent `origin`, complete `request`, `trigger_ref`, optional `step_id`,
`applied_input_seq` and `context_revision`. The plain RolePreparationReader
Protocol depends only on ordinary ports. The implementation requires the actual
stopped/drained adapter, exact identity/position/marker and pinned LangGraph
1.2.25/checkpoint4.3.2/SQLite saver3.1.3. It proves the consecutive parent
prepare_role task, complete original outputs, branch, pending writes, unchanged
values and channel scheduling. Only ordinary planner/actor/evaluator/reporter
requests are accepted. Role/purpose/trigger/step/input cursor remain bound, while
old model/retry/logical/completion values are proven cleared.

Inspection does not write graph or business data. It retains the original saver
ownership if its caller is cancelled and rechecks the exact position, write
failures and actual store binding before returning. Historical unrelated model
namespaces do not imply this child was entered. Existing logical prepared/retry
gates, typed loop-limit reader and retained approval history recognize only the
explicit new version in addition to their previous versions; no weaker generic
fallback is introduced.

These are historical graph facts, not permission to prepare/send a model or
replace a context. A must obtain them from its original retained coordinator,
verify the matching settled segment and registered role request, and independently
check current owner/control/sources, original context, limits and all receipts.
A97 consumption of this compiler is not tested here. A's future compactor,
ready/successor-link/adopted handshake and explicit profile publication remain
necessary. B6 remains disabled.

The nine new real-saver cases cover stopped original role/no early count,
reopen/read-only equality, compiler/version/marker rejection, exact request and
parent/channel tampering, original namespace orphan writes, root pending writes,
passive reader cancellation, original active prepared/retry proofs, two retained
approvals with pause/continue followed by limit, and all four ordinary roles
through the final reporter completion. Business receipts are existing fixture
receipts; there is no A compaction ledger, Provider request or paid model call.

Initial verification ran eight cases in103.513s: six passed, one failed and one
errored. Both were test-construction errors: pending-write injection omitted
the actual checkpoint namespace/id, and the fixture's role request id is derived
only from role/purpose, so a superseded retry cannot establish a fresh logical
request. Injection now uses the original root config; retry checks return to
input_sync with no recount, while the independent approval test proves limit.
Those two corrected cases passed in11.818s. No production repair was needed.
The ninth completion case was then added, and all nine passed in73.426s without
skips. Six production modules passed strict nonincremental mypy. Independent
final static review found no definite blocker; it read the initial eight cases
and did not run tests or claim the later completion test as its own evidence.

Affected old-version regressions passed20 cases in109.774s without skips:
all8 prepared-model gates, all3 retry gates,5 logical-graph tests (explicit
version/return binding, retry reopen, read-only limit lineage, two approvals
before limit, and final report), and all4 architecture checks. The unchanged
old logical compiler still completes with its original ordinal and proof rules.

Reproduction from the repository root uses the existing locked environment and
`backend/src` plus the root on sys.path:

```text
tests.agent.test_role_preparation_boundary
tests.agent.test_prepared_model_gate
tests.agent.test_model_retry_gate
tests.agent.test_logical_run.LogicalRunTests.test_candidate_version_and_return_binding_are_explicit
tests.agent.test_logical_run.LogicalRunTests.test_retry_reopen_keeps_original_ordinal_and_active_proofs
tests.agent.test_logical_run.LogicalRunTests.test_reader_reopens_without_writes_and_rejects_changed_lineage
tests.agent.test_logical_run.LogicalRunTests.test_last_tool_round_retains_both_original_approvals_before_limit
tests.agent.test_logical_run.LogicalRunTests.test_last_admitted_report_reaches_completion_without_legacy_limits
tests.integration.test_architecture
```

Scope is six B production files, one test and these two B evidence documents.
There are no A/C file, dependency, frozen-schema, credential or public-capability
changes. This is not a full B6 or G3 completion.

## B128: Actual Original Context At The Candidate Stop

The B-owned `tests/agent/test_role_preparation_composition.py` exercises B127
`254d17b`, A97 `6118ac9` and A99 `6a5e188` using the real GraphCoordinator, saver,
AgentRuntimeService, AgentSourceService, ContextBuilder, artifact registration
and logical-step Gateway transactions. The stable A99 logical_steps version
extension admits the explicit candidate. No production code is changed by B.

The initial Run is deliberately A70's existing explicit SQL candidate fixture,
with only its fixture graph identity set to role-preparation-v1/state8. No
production constant, profile validator or runtime service is patched to admit
the version. Current production creation still rejects unpublished candidate
profiles. The source fixture has its original trigger and instructions, not a
selected historical formal-result pair. It therefore consumes A97's original
context preparation; it does not repeat A98's historical compaction-input suite
or claim A98 compactor context/ready integration.

The first test obtains the actual stopped proof after real prepare_role. It
compares the complete request and input cursor with agent_role_requests, and
the proof's direct parent/current positions with the actual settled advance
row. A97 prepares the original context in a worker outside the event loop.
Logical-step/attempt counts stay zero, the role/claim/events/segment rows remain
unchanged, and all checkpoint/write rows are byte-for-byte unchanged.

After real saver closure/reopen and facade reconstruction, the same stopped
proof and registered input are recovered without graph or business rewrites.
The reconstructed coordinator's next advance enters the model child and prepares
one actual logical step with ordinal 1 and the same original input ref/hash. A
test assertion prevents rebuilding that input. Reentry returns the original
logical receipt without recount. The old role stop is no longer readable as
the current boundary after this advance. The test stops at request_once before
any physical attempt, credential resolution or HTTP transport allocation.

The second test makes a real scheduler pause command at the original boundary.
A97 refuses preparation even though the historical graph proof still reads.
After the original continue command, an attributed source invalidation produces
the same separation: the old graph fact is readable, current preparation is
refused, health stays healthy and the graph rows and zero counts are unchanged.
The Run remains running with its original claim and no formal result. No wait,
summary, compactor step, terminal outcome or source authority is inferred from
the historical proof.

Preliminary verification on 2026-12-08 used the existing locked environment in
the shared tree based on `78b9a2b`, with A's in-progress logical_steps extension:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_role_preparation_composition",verbosity=2)'
```

The first shared run errored in both tests after 14.870s because the new test snapshot
helper passed an asynchronous generator to tuple. Replacing it with an explicit
awaited table loop fixed only the test helper. Both shared cases passed in
20.746s without skips, and their original coordinator/driver cleanup completed.
An isolated worktree at the exact stable `78b9a2b` then ran the same bytes and
errored in both cases in 13.901s: LogicalModelSteps._request rejects the candidate
version with LOGICAL_MODEL_GRAPH_REQUIRED. This is the intended unpublished
version gate, not a bug or a stable success. It confirms the shared pass depends
on A's next version admission. No production validator is patched to bypass it.
The isolated path is
`C:/Users/24586/.codex/worktrees/b128-role-preparation/DevFlow`; both test files
have SHA256 `471c5b98dbf92d54e5cc1ecdaecd3aeefc131287dd8538fe03451f4d657e7de7`.

After A99 committed `6a5e188`, the same isolated worktree was advanced to that
exact stable commit with only this untracked B test retained. Both cases passed
in 20.420s without skips using the unchanged test bytes and the command above
with the shared locked Python executable. This is the final B128 acceptance
result; the earlier shared-tree pass is not used as stable evidence. A99's new
StoppedCompactionPreparation operation-wide ownership service is separate from
these direct A97 consumers: this round does not claim that its worker lifecycle
or A98's compaction-context path was exercised here.

No additional production regression, mypy run or independent review is claimed:
the production files are unchanged and B127's relevant 29 tests/strict evidence
remain separately recorded. This round contains one new test and these two B
documents only. No Provider matrix, paid call, secret file read, dependency,
frozen schema or public capability changes. B6 remains disabled pending the
actual compactor and ready/successor-link/adopted handshake.

## B129: Separate Compactor Candidate And Exact Original Proofs

The candidate consumes A100 `b535f6c`'s immutable plain `CompactionRequest` and
`CompactionRuntime` types. It does not depend on A101's uncommitted producer.
The compiler is `agent.compaction_run.compile_compaction_run_graph`, with
explicit `logical_runtime`, `retry_resolver`, `compaction_runtime` and
`max_tool_calls` arguments in addition to the original runtime and saver.
Its identity is `devflow-run-graph-compaction-request-v1`, state schema `9`,
and checkpoint marker `compaction-request.v1`. Existing compilers/profiles do
not select it, and mixed old/new identities or missing markers are refused.

The original prepare_role now stops at an ordinary `compaction_route` task.
StoppedRolePreparationReader accepts that exact new boundary only after proving
the direct original prepare_role parent, complete output/reset and cursor. A
may use its stopped-owner business preparation services there. The next admitted
route calls `load_compaction_request(identity, original_request)`. Only an
explicit None selects the ordinary task model. An exception or invalid/incomplete
registration refuses execution; it cannot fall back to the task request.

A selected registration enters a separate `compactor` ModelCall. Its input keeps
the full six-field registration and original summary request. The child has a
static stop at `prepare_model_step`, before allocating a logical step. This
ensures A's subsequent preparation runs in a distinct admitted segment whose
origin is the actual root compactor task and empty child preparation checkpoint.
The graph calls `prepare_compaction_step` and accepts only a complete original
PreparedLogicalModel or ModelLoopLimit. Prepared input ID/hash must equal the
registered context_ref. There is no ordinary role/config surrogate.

Existing request_once/retry_gate logic is reused. Compactor accepted outcomes
skip ordinary role-decision loading and stop at `compaction_ready`; stale,
unavailable, fault or positively superseded retry stop at `compaction_result`;
the original typed logical limit stops at `compaction_limit`. These are inert
self-loop boundaries, so accidental advance neither sends the ordinary task nor
publishes a summary. Summary preparation, step, outcome and retry values occupy
separate root channels. The original ordinary request/role/trigger/input cursor
and empty ordinary model/completion channels remain intact.

The new plain `runtime.ports.compaction_boundary.CompactionCheckpointReader`
is implemented by DurableGraphAdapter and exposes:

```python
async verify_compaction_route(identity, original_request) -> GraphPosition
async verify_compaction_preparation(identity, request) -> GraphPosition
async verify_compaction_step(identity, request, step, *, outcome=None) -> GraphPosition
async inspect_compaction_result(expected) -> StoppedCompactionResult
```

The first two require the actual active original driver and dispatch. Route
proof binds the original ordinary request and direct role ancestry. Preparation
proof binds the full registration, original `compactor:<task_id>` namespace,
direct root parent and exact empty step-zero child values. Both recheck actual
owner/stop/pending/failure and store binding after awaited reads. The third
method checks either the original request_once leaf or retry_gate with the full
original retry outcome. Existing ordinary prepared/retry methods refuse a
compactor: omitting A's complete registration cannot authorize its leaf.

Compactor ancestor writes permit only no writes or the single original task's
canonical empty static interrupt. Foreign tasks, noncanonical empty values,
duplicates and other channels are rejected. Compactor ancestry proves the full
prepare_role -> compaction_route -> compactor transition rather than locating
an arbitrary old summary step. The stopped reader verifies the completed child,
wrapper output, original result/limit and complete retry provenance. Its final
request_once predecessor must retain exactly the previous retry outcome, or None
for the initial request. Inert-gate replays are bounded to 2048 historical steps.
Reads do not change saver/business rows and retain original saver ownership if
the passive caller is cancelled.

StoppedCompactionResult contains the exact current position, original wrapper
position, full request, original preparation, outcome and optional complete
retry resolution. It is evidence about graph state only. In particular the
node name `compaction_ready` is not a ready ledger receipt. A must independently
bind the original registered row/dispatch, admitted segment, current control and
sources, logical count, Provider request and adopted result. No successor link,
replacement context or publication authority is implied by this DTO.

Verification uses the existing locked environment and real LangGraph/SQLite
saver with deterministic test receipts, not A's business ledger or an SDK:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_run",verbosity=2)'
```

The 16 new cases cover full registration/version checks; an unselected ordinary
five-model completion; accepted reopen/read-only equality and inert replay;
same-step retry reopen and altered predecessor outcome; superseded retry;
summary typed limit; invalid prepared input; active route/preparation binding;
stale/unavailable/fault isolation; failed registration read; stop during active
read; foreign/noncanonical/duplicate writes at send and retry; changed result,
parent and pending writes; and passive result-reader cancellation.

Failure history is retained. Initial strict checking found one untyped child
input; explicit CompactionModelCallState fixed it. The first nine-case run had
three passes/six errors in 47.271s: LangGraph inferred the old wrapper input
schema and removed the registration. Giving the wrapper and child preparation
their explicit new state schema fixed that issue; the accepted case passed in
12.604s. After adding A's active route/preparation methods and static child stop,
a nine-case run had two passes/seven errors in 60.664s. A 6.983s diagnostic
confirmed the engine consumes the root static interrupt before active prepare;
the proof now permits either no writes or the single exact original empty
interrupt. All initial nine cases then passed in 91.612s without skips.

The final expanded full run passed 15/16 in 134.599s. Its write-injection case
correctly received GraphConflict from the earlier pending-task guard, but its
assertion only matched the later canonical-write guard. The assertion now names
both exact accepted rejection messages, preserving all ten actual send/retry
write injections. That case passed in 14.064s; all 16 distinct cases therefore
passed in these final groups, not in a single all-green full invocation.

All 33 affected cases from test_role_preparation_boundary,
test_prepared_model_gate, test_model_retry_gate, test_logical_run and
test_architecture passed in 216.784s without skips. Ten B production modules
passed strict nonincremental mypy. Independent final static review covered the
ancestor-write, original-retry-outcome and active-stop rechecks and their tests;
it found no definite remaining issue, edited nothing and ran no tests.

Only ten B production files, this test and the two B evidence documents belong
to the round. A100's compaction_request.py is unchanged and excluded. There is
no A101 runtime consumer, Provider/SDK matrix, paid call, credential read,
dependency/frozen-schema change, production profile selection or B6 activation.
Actual preparation/send/accepted-ready/successor-link/adopted integration is
still required; this round does not complete B6 or the full B goal.

## B130: Real Process Death Between Fixture Commit And Graph Save

`tests/agent/test_compaction_crash.py` adds four real child-process tests against
stable B129 `b2f2295`. The child uses the explicit state9 compiler and actual
SQLite saver. A separate deterministic SQLite fixture supplies the registration,
logical receipt, model outcome and retry decision. This is a graph recovery
contract test, not A's business ledger or a simulated Provider success claim.

Each child blocks indefinitely after its fixture `put()` commit and before its
runtime callback returns to the graph. It reports the exact original dispatch
position using the existing graph codec. The parent has closed its original
saver and fixture connection; it verifies the phase/position, kills the child,
waits for process completion, and only then reconstructs the fixture and saver.
The original Run/thread/epoch and actual saved task are reused. No checkpoint
is fabricated, rewritten or migrated, and no pending-write row is removed.

| Committed fixture fact | Saved original task | Required recovery assertion |
| --- | --- | --- |
| Complete selected CompactionRequest | compaction_route | Reload the exact registration, preserving original ordinary and summary requests |
| PreparedLogicalModel ordinal1 | compactor / prepare_model_step | Reuse the same step/input/logical receipt, with no new ordinal or repeated preparation |
| Accepted ModelOutcome | compactor / request_once | Reuse original attempt/response and stop at the accepted-exchange gate without another fixture dispatch |
| Superseded ModelRetryResolution | compactor / retry_gate | Preserve the complete original retry outcome/receipt despite changing the new fixture setting to ready; stop stale with no ordinary task send |

All cases confirm the reopened current GraphPosition equals the original
dispatch position. Reopened inspect leaves all checkpoint/write rows unchanged.
This does not assert that every saver row is identical before and after the
kill, since engine bookkeeping during actual resume can be legitimate. Every
preexisting business-fixture receipt remains byte-identical. The final graph
reader returns the same complete registration and ordinal1, and inert gate
reentry adds no receipt. No ordinary model task, tool or completion proposal is
executed. The result/retry cases also assert no new fixture model dispatch.

The first run failed all four cases in 44.011s at the test-only process-handshake
comparison: JSON had converted GraphPosition tuples to lists. The child had
committed, but recovery assertions were not reached. All children were killed
and joined in the test's finally block. Replacing that comparison with the
project's encode/decode graph document APIs fixed the representation mismatch.
The complete four-case suite then passed in 65.986s without skips:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_crash",verbosity=2)'
```

A final inspection caught that using the parent's __name__ for the child module
would fail under a direct python -m invocation. The worker command now fixes
the module's actual import name. That entry path passed the preparation case
in 19.056s without skips:

```powershell
& .venv/Scripts/python.exe -m tests.agent.test_compaction_crash CompactionCrashTests.test_preparation_commit_before_child_checkpoint_reuses_original_ordinal -v
```

Independent static review checked all four commit/return locations, actual
process termination before reopen, exact receipt reuse, unchanged ordinary
task and bounded parent cleanup. It found no definite issue, edited no files
and ran no tests. This test-only round does not claim new production mypy or
rerun the old graph/Provider matrices. Its production and fixture dependencies
were unchanged during verification. A101 `8aa8dbc` committed afterward and is
not exercised here.

The exact scope is this new test plus two B evidence documents. It does not
prove A transaction admission/retirement, actual generation/usage accounting,
cross-epoch takeover, ready/successor-link/adopted, or storage power-loss
durability. These broader recovery gates remain open. No credential, paid call,
dependency, frozen schema, production profile or public capability changed;
B6 remains disabled.

## B131: Actual Preparation Commit And Original Owner Races

`tests/agent/test_compaction_commit_composition.py` composes the stable A101
`CompactionModelTests` fixture without inheriting or rerunning its test methods.
Its candidate Run uses explicit SQL fixture records. The actual source/context
services, registered CompactionRequest, ModelGateway logical transaction,
GraphCoordinator, state9 compiler and SQLite saver are unchanged. The only
injection wraps ActiveCompactionPreparation._prepare: it calls the real method,
then blocks its original thread after that method has returned its committed
PreparedLogicalModel, before the callback can return to the graph.

At the barrier the test observes the original logical receipt and ordinal1,
accounting consumed.logical_steps=1, reserved original graph segment, exact
unchanged preparation GraphPosition and absence of model_step in the saved
child. It never calls the private preparation method outside the original
active graph owner, and it never executes request_once.

| After-commit action | Required result |
| --- | --- |
| Cancel an already attached shielded passive waiter, then persist pause | Original worker remains owned; capture/maintenance refuse busy state; release saves the exact step and original ordinary request, settles the original segment, and preserves requested pause/claim. Exact segment replay is read-only; new advance refuses RUN_PAUSED. |
| Cancel the original retained read task twice | Neither read task nor graph operation completes until the actual worker is released. A then records unknown/recovering while preserving original receipt and count. Failed checkpoint inspect and original segment replay refuse. Terminal-only stopped-writer proof succeeds after actual drain; strict retirement and new execution remain refused. |

The cancellation case reads actual root/child checkpoint IDs, namespaces and
task IDs to verify the original preparation location remains, but does not
misrepresent its pending cancellation error as a normal GraphPosition. It does
not delete writes, synthesize a checkpoint, relabel unknown, create another
coordinator, switch epoch, retry the counted preparation or publish a result.
Once the original error has been recorded, terminal-only drain and rejected
replay leave all observed checkpoint/write and business-history rows unchanged.
Both cases assert zero model attempts, requests, HTTP transports and credential
reads, and preserve the original workspace claim. Cleanup releases the real
thread barrier and joins the operation before draining the original owner and
closing the saver.

Verification and failure history:

- First two-case run: two errors in 41.319s. A test query wrongly located
  execution_epoch/worker_id on workspace_claims, and the cancellation assertion
  wrongly expected normal inspect to accept a failed task. These were test
  defects; the second case had already preserved its committed count and
  produced the expected cancellation failure.
- Second run: cancellation case passed; pause case failed at the test-only
  `expected` codec keyword in 45.240s. It was changed to `expected_type`.
- Independent narrow static review ran no tests and found the codec typo plus
  the passive waiter missing an entry handshake. An asyncio Event now confirms
  the waiter has reached its shield before cancellation. The review made no
  edits and is not claimed as a final full-matrix review.
- Final shared-tree run: both cases passed in 43.340s, no skips.
- Since A102 modified shared runtime dependencies during the round, the same
  final test bytes were copied into a detached worktree at `41731ec` (including
  A101 `8aa8dbc`). Both isolated cases passed in 43.605s, no skips. The file's
  SHA256 in both locations was
  `e99c83bd72a8df09749d8d03a7dd62aa38d15d6bb1870e0d05e3c36a201ccebf`.

Shared-tree command:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_commit_composition",verbosity=2)'
```

Isolated command, with working directory
`C:/Users/24586/.codex/worktrees/b131-compaction-commit/DevFlow`:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_compaction_commit_composition",verbosity=2)'
```

This round establishes A101's actual transaction/graph-save race behavior. It
does not turn B130 fixture-ledger crash replay into production recovery: A's
unknown graph segment still blocks ordinary execution after a real failure.
No process death, old-owner admission, Provider send, business ready,
replacement/link/adopted, formal termination or production profile publication
is asserted here. Only this test and the two B evidence documents change;
there is no production type-check claim, repeated old matrix, paid request,
secret, dependency or frozen-contract change. B6 remains disabled.

## B132: One Bound Candidate From The Complete Original Exchange

The new pure entry point is
`context.compaction_candidate.prepare_compaction_candidate`, with the same
keyword parameters as parse_compaction_exchange:

```python
prepare_compaction_candidate(
    *, protocol, request, result, input_bytes, response_bytes, material, facts,
) -> PreparedCompactionCandidate
```

The frozen plain DTO lives in `runtime/ports/compaction_candidate.py`:

```python
class PreparedCompactionCandidate:
    exchange: ParsedCompactionExchange
    history: PreparedCompactionHistory
    content: bytes
    sha256: str
```

`history.content` is the entire bounded historical data representation.
`content` is its canonical candidate binding manifest, with local format
`devflow.compaction-candidate.v1`, explicit attempt protocol, full request/result
digests, original input/response ArtifactRefs, exchange digest, and rendered
history digest/byte length. Its sha256 hashes those manifest bytes. This is a
process-local candidate format, not a published schema or a registered artifact.

The helper first rechecks the original exchange using B117. It derives summary
body only from the same immutable response_bytes and context only from the same
validated input_bytes, then applies B110's complete historical rendering and
whole-message limit. Context, selected material and factual-summary hashes must
match between the parsed exchange and rendered history. Existing body, fact,
quotation, input, output and history bounds are not enlarged. The caller cannot
provide a separate body, parsed exchange or prebuilt history in place of those
originals. Errors have the fixed COMPACTION_CANDIDATE_INVALID code/message and
do not echo source/model content.

Identical narrative/history does not collapse distinct request IDs, credential
references, reservations or raw artifact bytes: their original bindings still
change the candidate manifest. Original body whitespace also remains bound,
even if parsed narrative semantics are unchanged. Historical failed/cancelled
metadata and exact Unicode/CRLF quotations survive model claims of success.
Opaque continuation is checked by the existing exchange parser but is neither
rendered into historical data nor converted into a new protocol message.

Runtime must call this helper with its original accepted request/result and
authorized bytes, then independently verify instruction trust, actual dispatch,
retirement, current source applicability and original selection. No field here
claims ready, adopted, permission or useful compression. Future replacement
must still use the same actual Provider meter and A's conditional link/adoption
barrier; a structurally valid candidate alone cannot be sent as a successor.
There is no artifact, database, model, network or graph I/O in this helper.

Eight new cases in `tests/context/test_compaction_candidate.py` passed in
3.805s without skips:

```powershell
& .venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.context.test_compaction_candidate",verbosity=2)'
```

The initial 3.644s run passed seven and errored in the capacity case because
the new fixture repeated identical narrative items, which the original summary
parser correctly rejects. Giving each item distinct legal text corrected only
the fixture. The final case proves full exchange parsing succeeds before the
complete history exceeds 64 KiB and is refused; facts are never truncated.

The selected existing CompactionExchangeTests, CompactionHistoryTests and
CompactionFormalTests passed all 24 cases in 4.200s. That invocation also
included an incorrect `tests.test_architecture` loader target and therefore
returned failure; no architecture result is claimed from it. Correcting the
target to `tests.integration.test_architecture` passed all four checks in
5.048s, no skips. The two new production modules passed:

```powershell
& .venv/Scripts/python.exe -m mypy --strict --no-incremental backend/src/devflow/context/compaction_candidate.py backend/src/devflow/runtime/ports/compaction_candidate.py
```

Independent narrow static review found no definite remaining issue; it made no
edits and ran no tests. The round contains only these two production files, the
new pure test and two B documents. Existing parsers/renderers, public schemas,
dependencies and graph/profile behavior are unchanged. There is no repeated
Provider/SDK matrix, secret lookup or paid request. A102 `d884d96` separately
supplies actual accepted-exchange inspection; it was not exercised by this
round. Business ready, replacement measurement, successor-link/adopted and B6
activation remain outstanding.

## B133: Actual Accepted Exchange Into Historical Candidate

The single consumer in
`tests/context/test_compaction_exchange_composition.py` uses stable A102
`d884d96` and B132 `958b8c3`. It reuses A's explicit candidate SQL Run/source
fixture, original state9 compiler/adapter/coordinator, real business/checkpoint
SQLite, source/material registration, compactor Gateway, same-object meter,
installed ChatOpenAI adapter and HTTP MockTransport. Historical failed/cancelled
results are fixture facts, not products of real prior task execution. Neither
production Owner/profile nor desktop activation is asserted.

The two selected source texts include instruction-shaped JSON, a claim of tool
permission, Unicode and CRLF. Only the model response is simulated: it returns
a structurally legal narrative claiming all work succeeded and passed, while
retaining required original factual IDs. The consumer checks:

- Actual wire input has exactly the fixed trusted system instruction and the
  original complete data user message; source text never replaces the former.
  No tool exposure is sent.
- B120's instructed-input validator, A's stopped-exchange inspector and B132's
  complete candidate agree on the same original request/input/output/material.
  The accepted attempt is completed, measured at 20 tokens and locally retired;
  one HTTP request, one fixture credential resolution and one close occur.
- Rendered fact bytes preserve each selected original Run ID/terminal status,
  formal message ID/version, SourceVersion and full original text hash. Actual
  transmitted excerpts equal the selected complete original bytes. False model
  narrative stays present as an explicitly unverified claim. This test does not
  establish semantic contradiction detection or prove the narrative safe to use.
- Candidate manifest references are the actual accepted request/response
  ArtifactRefs, and the history digest hashes the whole rendered data. Replay
  reads original artifacts with publication forbidden and yields identical
  candidate/inspection results without business or checkpoint/write changes.
- The actual source invalidation API then withdraws one original source. A's
  fresh stopped inspection refuses, without storage fault or another request.
  Already loaded bytes still produce the same pure candidate; that value carries
  no renewed source validity, ready/adopted status or successor authority.
- Original attempt/retirement/usage remain unchanged. The one logical count,
  Workspace claim, nonterminal Run and absence of ordinary role candidates and
  formal result persist. Inspection does not execute the pending original task.

A's current formal-result producer selects complete excerpts but supplies no
independent SourceQuotation values. The test explicitly checks the empty
quotation set; Unicode/CRLF transmission of full originals is not reported as
nonempty quotation preservation. B125/B132's earlier pure quotation coverage
remains separate. No ready table, replacement measurement, successor link or
adoption service participates in this round.

Verification used a detached worktree rooted at
`C:/Users/24586/.codex/worktrees/b133-compaction-history/DevFlow`, exact base
`958b8c3`. Shared A103 and unrelated repair edits were not copied. It uses the
existing shared virtual environment without installing anything:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.context.test_compaction_exchange_composition",verbosity=2)'
```

The first run reached the accepted/retired response but errored in 38.944s at
the new checkpoint snapshot helper: tuple received an async generator. A list
comprehension fixes only that test mistake. The same revision also removes an
empty quotation loop and explicitly states the unsupported quote scope. Final
verification passed one case in 64.008s without skips, including withdrawal
refusal, immutable row checks and original owner/cleanup drainage. Final test
bytes in the shared and isolated paths have SHA256
`2f7c298d4f019916bf335bb39137add4012aef82ec186fcd10df4c0c3850522b`.

No production code changed, so no new production type-check or independent
review is claimed. Only this test and two B evidence documents are committed.
No Provider matrix, paid request, real credential file, dependency, frozen
schema or profile change occurs. Actual ready, useful replacement,
successor-link/adopted and full semantic/recovery acceptance remain required;
B6 remains disabled and the full B goal remains active.

## B134: Successor Identity And Checkpoint Link Design

The source-based follow-up is
[session-b-compaction-successor.md](session-b-compaction-successor.md). A104
`9673e45` owns replacement construction/measurement; B does not add another
replacement module. A confirmed that the ordinary successor receives a new
request ID while retaining the original role/purpose and complete original
CompactionRequest. The old request/context and mandatory role-state bytes
remain fixed. A105 will define the independent manifest and source association
before B implements link fields or a new compiler.

The design fixes ordering: actual successor preparation/count, original
checkpoint link, stopped-owner inspection, A's conditional adoption, then a
later admitted send using that same step. The old ordinary prepared-step
verifier does not prove this link. A distinct active proof is also required for
successor request_once/retry_gate. At the typed loop limit no successor step,
link or adopted record is created. An unknown segment is never repaired by
loading its business receipt into a new graph owner.

This round changes only three B documents. It is an agreed identity/flow
design with remaining DTO fields explicitly pending A105, not implemented
successor support. Verification is source inspection and the interface
agreement; no test, type-check, independent review, Provider or publication
result is claimed. B6 remains disabled and the full B goal is unfinished.

## B135: Nonselected Original Model Replay Survives Replacement

One consumer in tests/context/test_compaction_replacement_composition.py
exercises stable A104 9673e45 with the state9 graph and original dual SQLite
stores. It first runs an ordinary planner request, accepts its actual plan,
and reaches the actor preparation boundary. Only then does it select the two
fixture historical formal results, execute a compactor request, register ready
and evaluate replacement. The planner's original response includes an opaque
OpenAI reasoning item and its real continuation artifact.

The reused A source fixture originally constructs summary-only dispatch. This
test explicitly composes the existing ordinary and compactor dispatch methods
by the original request role in a local fixture class. It changes only that
test fixture's constructor selection, not either production dispatch,
checkpoint verifier, source check or Provider. Both requests use the installed
ChatOpenAI adapter and HTTP MockTransport. Run creation/history remain explicit
SQL fixture facts, not production Owner or desktop execution.

The consumer verifies that:

- Original planner acceptance and retirement precede actor compaction. The
  planner replay comes from ReplaySourceService's actual registered artifacts,
  not injected assistant messages or a fabricated continuation.
- Whole formal-result replacement preserves every other wrapper and all
  non-message input fields exactly. The retained assistant wrapper and
  continuation metadata are byte-identical. The original reasoning and output
  items occur unchanged in both actual Provider history projections.
- Both complete measurements use the same Provider and exact preloaded replay
  artifact map. The replacement reduces both input tokens and request bytes.
  Its user-data history contains no opaque planner reasoning or continuation.
- Original business rows and checkpoint/writes are unchanged by evaluation.
  Repeating evaluation returns the same registered refs, with publication
  forbidden, no recount and no further request.
- A second replay with the authorized read of the original continuation
  explicitly refused propagates that refusal. It does not replace the missing
  material with summary text, republish, send or change stored facts. This is
  a read-refusal injection; no file is deleted and no storage-fault/actual file
  corruption behavior is claimed by that branch.
- Planner and compactor each have one retired attempt and 20 measured tokens;
  the total logical count is two at max_loops=2. The Workspace claim remains,
  actor has no prepared step, no third request occurs and no formal result is
  created. This is not the future successor's typed-limit or adoption proof.

The selected formal history is fixture data; the retained planner execution
and replay are real service results over simulated HTTP responses. This round
does not cover a native tool-call group, DeepSeek replay, the capacity_exceeded
branch, successor registration/link/adoption, or semantic task equivalence.
Those remain distinct acceptance requirements.

Verification ran in the detached checkout at
`C:/Users/24586/.codex/worktrees/b135-compaction-replay/DevFlow`, fixed base
9673e45, with only this new test copied in and the existing shared environment:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.context.test_compaction_replacement_composition",verbosity=2)'
```

The first run errored in 8.581s because the new test used a nonexistent
adapter._config method. It now uses the existing config attribute. The second
run failed in 15.265s because the fixture's summary-only dispatch correctly
refused the ordinary planner. Added boundary diagnostics reproduced that
MODEL_SEND_FENCED result in 13.830s. The final test explicitly selects the two
existing dispatches and fails immediately on a nonaccepted planner outcome.
It passed one case in 57.319s without skips, including replay refusal and all
original cleanup. No production behavior changed to address those failures.
The final test bytes in the shared and isolated paths have SHA256
`eb9015f9f84b7f634729d357b7bdf66329731a9014486488503d85344ecdb94d`.

Only the new B test and two B documents are included. No production type
check, independent review, repeated Provider matrix, paid call, secret-file
read, dependency or schema/profile activation is claimed. A105's pending
successor registration arrived during this test and is excluded from its
fixed checkout. B6 remains disabled; full B responsibilities are unfinished.

## B141: Native Tool Group And DeepSeek Replay During Replacement

`tests.context.test_compaction_tool_replay.CompactionToolReplayTests` fills the
native-tool and DeepSeek gaps explicitly left by B135. The fixture uses the
actual state9 graph, two SQLite stores, source/role/model/tool services, installed
ChatDeepSeek streaming/thinking adapter and a real Windows native read. Only
the planner, actor tool-call and compactor HTTP responses are simulated. Run
and historical failed/cancelled results remain explicit SQL fixture facts;
this is not a production Owner or profile activation test.

The ordinary planner is accepted before the actor requests one `read_note`.
The original Gateway executes `hello.txt` from a separate real workspace and
registers one completed/adopted tool group. At the following actor preparation,
the compactor selects only the two optional formal-result units. Ready and
replacement evaluation then use the original stopped owner and A's actual
services, with the B135 local fixture dispatch explicitly combining ordinary
and compactor selection. No production dispatch or verifier is patched.

The test proves:

- The complete original assistant/tool wrappers occur unchanged and adjacent
  in both the original and candidate input. The exact original provider call
  ID, tool arguments, reasoning, continuation reference and tool-result body
  survive replacement. The native read includes the expected Unicode content.
- Both full request measurements use the same actual Provider and identical
  preloaded replay artifacts. Their returned values equal the persisted
  evaluation measurements; both input tokens and request bytes decrease.
- Actual Provider projections preserve the original DeepSeek reasoning and
  tool call. Streaming's empty text is `""`; tool projection retains the
  established structured `outcome`/`content` envelope, including its exact body.
- Nonselected messages and all non-message input fields remain unchanged. The
  replacement is user data, with no continuation and no copied tool reasoning.
- Original preparation/ready/model/source/replay/message/mapping/tool rows and
  checkpoints/writes remain unchanged by evaluation. Reentry returns the same
  refs with publication forbidden, no recount and no new HTTP request.
- Explicitly refusing the authorized original continuation read propagates
  that refusal without replacing it by summary content or republishing. No
  artifact is deleted; this is not an actual file corruption/storage-fault test.
- Exactly three logical steps and three retired model attempts consume 20
  measured tokens each. Each original HTTP transport closes once, the file's
  bytes stay unchanged, and no successor row or formal Run result is created.
  The Workspace claim remains. This is not successor sending or termination.

The first fixture run failed before HTTP in 1.351s because it tried to update
an immutable Workspace identity. It now replaces only unused temporary seeds
before creating any Run/source, preserving all triggers. The next run reached
the actual tool gate and correctly refused a workspace nested under the data
directory (33.437s); the fixture now creates a separate temporary workspace.
The following runs reached replacement but exposed two wrong test expectations:
streaming null text versus the original empty accumulator (116.997s), then
bare tool text versus the existing structured Provider envelope (96.640s).
Only fixture expectations changed, preserving exact reasoning/body comparison.

Independent narrow read-only review requested explicit original source/replay
table snapshots and equality between actual meter outputs and the final audit.
Both assertions were added. Final actual consumer passed in 140.016s without
skips, including replay, original-read refusal and cleanup. Verification used
isolated worktree `b140-compaction-tool-replay`, base `949df2f`, with the shared
virtualenv and local imports:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.context.test_compaction_tool_replay",verbosity=2)'
```

Only this new test and B evidence change; no production typing or repeated SDK
matrix is claimed. No paid call, real credential read, frozen contract,
dependency or capability change. Capacity-exceeded replacement, semantic task
equivalence, production successor adoption/send and full B6 remain separate.

## B142: Oversized Valid Replacement Refuses Successor Registration

Added `tests.context.test_compaction_capacity`, using the actual state9 graph,
two SQLite stores, original preparation/accepted summary/ready/replacement
services, installed ChatOpenAI and the deterministic byte-estimate meter.
Capacity and dispatch are fixed before registration. Only the model response
is simulated; no meter, acceptance, configuration or source check is bypassed.

Two cases isolate input-token and request-byte limits. The original request
fits; the valid, fully cited summary produces a complete replacement exceeding
the targeted limit while remaining within the other limit. Both measurements
use the same Provider and equal the persisted audit values. Nonselected
messages and input fields are unchanged. Evaluation returns capacity_exceeded;
CompactionSuccessorService.register refuses COMPACTION_REPLACEMENT_NOT_USEFUL.
Replay forbids publication and preserves original sources, contexts, steps,
attempts, messages, receipts, artifacts and checkpoints. No successor/adoption
is created; one retired attempt and one logical step remain.

The first combined run failed in 134.365s: one test queried the nonexistent
compaction_selections table (selection lives in command_receipts); the other
observed unknown/MODEL_TIMEOUT followed by completed retry. The table assertion
was corrected. Final verification pre-imported installed ChatOpenAI before
testing, preserving the original ten-second attempt timeout. Two cases then
passed in 177.020s without skips. This does not establish a responsiveness fix
or prove the timeout cause; the observation is cross-referenced to A-BUG-013.
Independent narrow static review found no concrete blocker and ran no tests.

Verification used isolated base c4aa0cf in b142-compaction-capacity:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; from langchain_openai import ChatOpenAI; unittest.main(module="tests.context.test_compaction_capacity",verbosity=2)'
```

The main and isolated test files have SHA256
72b4a17df88b1f7670ecb1b8328e44bdc4a88036c31d5d220437b5b8f2bbf366.
No production typing or repeated SDK matrix is claimed. This does not cover
the separate max_messages branch, semantic task equivalence, production Owner
activation or full B6. No paid request, real credential, dependency, frozen
schema, profile or public capability changes.
