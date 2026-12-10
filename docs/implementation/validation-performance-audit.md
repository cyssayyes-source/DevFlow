# Validation Performance Audit

2026-12-10. R1b, original worktree, sole writer this delivery chat. User order:
P0 attribution and validator reuse; P1 boundary/static-dynamic separation;
P2 native engine and Harness performance. This record does not unlock R2.
Baseline: `155cf27`. Production still uses Python jsonschema; no dependency changed.

## P0: Where The 532 Calls Come From

The original four-response/80-token/no-tool consumer reproduced **532 independent
`contracts.validation.validate(..., "ModelOutput")` entries, 5.674s total**.
All have entry depth zero. These are not jsonschema recursive `descend` calls.
The four distinct output hashes occur 307, 154, 66 and 5 times respectively.
Earlier outputs are repeatedly visited as later decisions verify their ancestors.

| Caller Of Replay/Output Validation | Count |
| --- | ---: |
| ReplaySourceService.fact -> _stored -> _load_stored -> _output | 443 |
| ReplaySourceService.material -> _stored -> _load_stored -> _output | 36 |
| ReplaySourceService.expected -> _stored -> _load_stored -> _output | 18 |
| ReplaySourceService.bundle_sources -> _stored -> _load_stored -> _output | 12 |
| ReplaySourceService._document, first registration | 3 |
| Provider completion boundary | 4 |
| Gateway._verify_result, independent artifact read | 4 |
| Role preparation decode_model_document | 4 |
| Same role preparation validate_attempt_output | 4 |
| Test assertions after completion | 4 |

509 calls are persisted-history rechecks, 3 are first replay registration;
these 512 calls account for 96.24% of the count. The role parser also validates
the same just-decoded output twice. Provider/Gateway checks cross independent
artifact/ownership boundaries and cannot simply be deleted.

Shared contract validators already use an LRU(256): this run had 21,552 hits,
57 misses, 57 retained validators. Schema registry construction is cached once.
Thus repetitive *schema compilation* is not the cause of the 532 output checks.
Root-validator reuse does not eliminate jsonschema's internal recursive work.

Evidence: `.local/delivery-validation-before/{report,validation}.json`.
ModelOutput per-call P50/P95/P99: 10.000/15.633/17.288ms (532 samples).
Runner: 122.321s; wrapper: 126.462s; CPU: 116.359s. Continuous 10ms heartbeat,
1,715 samples: P50/P95/P99/max delay 22.391/116.057/835.530/4,877.088ms.
The heartbeat spans the test body, not setup. It measures scheduling delay,
including other synchronous work and host scheduling, not validation alone.
This is one end-to-end sample, not an end-to-end percentile estimate.

## Boundary Map

| Layer | Actual Checks And Repetition | Required Boundary |
| --- | --- | --- |
| Provider (`providers`, `generic_providers`, `attempt_providers`) | Binding/request/input; history projection; complete output/result; tool name and argument schema in `_calls` | Untrusted complete output/call, exact profile/attempt and artifact binding |
| Stream Adapter (`sdk_transport`, `streaming`, LangChain transports) | SDK SSE framing, strict JSON decode, event types/order/IDs, bounded accumulation, terminal/truncation/secret checks; replay can reduce retained raw streams again | Each event needs protocol/bounds checks; full output validation follows completion |
| Response Parser (`role_output_attempt`, `role_output_v2`) | Complete bytes decode/shape, attempt binding, role content schema, typed decision binding; duplicate output shape in `_decode_output` | Parse once into a validated internal fact; retain source/request/current-basis checks |
| Harness (`models`, `role_candidates`, `agent_ledger`, `replay_sources`, `sources_v2`) | Artifact read and adoption; recursive original-source checks; replay output shape repeated across transactions/time/revisions | Separate immutable structure from mutable source/authorization/retirement facts |
| Tool Registry (`tools/registry`, `tool_projection`) | ToolRef/definition/catalog/exposure, artifact digest, input/output schema, projection comparison | Registration/discovery schema checking; exact immutable definition/version at use |
| Tool Dispatcher (`runtime/tools`, `tools/executor`, native handlers) | Proposal arguments, pre-dispatch artifact/digest/schema, durable reservation/claim, permissions/capabilities/deadline, output artifact/schema | Validate complete arguments before effects; admission and execution checks stay independent |
| MCP (`integrations/mcp/client`) | SDK typed messages, bounded discovery schema subset, exact candidate provenance, fresh discovery before dispatch, result envelope | Changed schema/profile rejects old candidate; no automatic activation or unsafe replay |

No full ModelOutput schema validation occurs per SSE chunk in the inspected
stream reducer. `loads` rejects duplicate keys, NaN, invalid JSON types and deep
data; removing it would weaken the external input boundary. Native arguments
are accumulated as text and parsed/validated only when the complete call exists.
History replay does repeat raw-stream reconstruction and output validation;
that is separate from live SSE chunk handling.

Other constructor sites remain in `grep`, `directory_search`, `managed_process`,
`index_queries`, and `terminal_contracts`. `text_write`, graph documents and
compaction-summary validators already compile at module scope. The no-tool
scenario cannot measure native-handler costs. These are recorded P1 follow-ups,
not evidence for an unmeasured broad rewrite.

## P0: Tool Validator Reuse

Previously SchemaCatalog cached **bytes**, then decoded and created a fresh
Draft202012Validator on every hit. It already skipped repeated `check_schema`.
Now a bounded private LRU holds compiled validators keyed by `(schema_id, sha256)`.
Every access still reads and hashes the authorized artifact. A changed digest
selects a new entry, wrong IDs/corrupt bytes reject, and old versions remain
independent until LRU eviction. An RLock serializes publication/eviction.

Production validation uses the private validator; schema projection/registration
requests a detached `document()` copy. The existing `compile()` API intentionally
returns a detached validator, preserving callers' ability to mutate it without
poisoning later validation. No payload/permission result cache was introduced.
MCP continues using the existing restricted offline JSON Schema subset.

Identical nine-payload corpus, 900 calls/sample, three alternating before/after
samples, no concurrent tests/builds. 2,700 outcomes per implementation match.

| Sample | Before/After Root Builds | Schema Checks | Before/After Wall | Before/After P50/P95/P99 (ms) |
| --- | --- | --- | --- | --- |
| 1 | 900 / 1 | 1 / 1 | 1.206 / 1.254s | 1.091/2.109/2.876 -> 1.248/2.138/2.787 |
| 2 | 900 / 1 | 1 / 1 | 1.328 / 1.220s | 1.340/2.279/3.039 -> 1.211/2.141/2.575 |
| 3 | 900 / 1 | 1 / 1 | 1.285 / 1.279s | 1.297/2.224/2.588 -> 1.282/2.242/2.774 |

Compilation work is removed; **no consistent total-time improvement is claimed**.
Reference/artifact checks dominate this small schema. The 1ms heartbeat yields
after nine synchronous calls and is not a production stream simulation.
Full raw per-call/heartbeat distributions and fixture/schema hashes:
`.local/delivery-validation-tool-replay.json`.

43 Harness/projection/Provider tests passed; the initial combined command also
reported missing optional MCP dependency in `.venv`. All 9 MCP tests subsequently
passed in the existing `devflow-t-mcp` environment with real in-memory SDK streams.
Strict mypy passed for validation, registry, projection and MCP client.
Regressions cover schema update/ID mismatch, LRU eviction, mutation isolation,
concurrent compilation, corrupt artifacts, remote-ref rejection, changed MCP
definitions, exact reservation, cancellation and unknown remote effects.

The unchanged full consumer passed after this change: 133.485s runner,
137.785s wrapper, 129.344s CPU, four closed HTTP clients, released workspace,
unchanged source snapshot during the run. Output checks remain 532 with the
same 307/154/66/5 repetition distribution. Heartbeat (1,759 samples)
P50/P95/P99/max: 25.506/115.443/905.757/3,913.159ms. Evidence:
`.local/delivery-validation-cache-after/{report,validation}.json`.
This no-tool path does not benefit from warm tool-schema reuse; total time did
not improve. Do not repeat it unchanged or claim this P0 removes the history
hotspot. Fresh run IDs make output hashes differ between full runs; identical
byte/payload replay claims apply to the separate tool corpus only.

## Open-Source References And Decisions

Inspected pinned public source, not repository instructions:

- [Codex SSE](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/codex-api/src/sse/responses.rs#L405): typed event envelope; separate text deltas and typed output-item added/done handling. It does not imply every event is unvalidated or only terminal events are parsed.
- [Codex MCP definitions](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/core/src/tools/handlers/mcp.rs#L61): immutable manager-owned normalized metadata, matched against tool info and exposure. [Native preparation](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/core/src/tools/handlers/unified_exec/preparation.rs#L165) keeps typed parsing, permissions and sandbox decisions separate.
- [OpenCode tool runtime](https://github.com/anomalyco/opencode/blob/9f3a85d5eea6517f4e634681b7b46988021c58d8/packages/core/src/tool/runtime.ts#L11): typed Effect/StandardSchema definitions plus dynamic JSON Schema codecs cached by immutable schema object; generated schema conversion is also cached. This revision is not a Pydantic implementation.
- [OpenCode stream consumer](https://github.com/anomalyco/opencode/blob/9f3a85d5eea6517f4e634681b7b46988021c58d8/packages/core/src/session/runner/step.ts#L145): publishes ordered stream events and executes completed tool-call events; retained tool work is settled separately.

Borrow boundary placement and immutable compiler ownership, not another product's
failure policy: OpenCode's unsupported-codec permissive path and error payload
echoing do not match DevFlow's fail-closed/redacted contracts and are not adopted.

Prior P1 proposal (superseded by the architecture-first review below): remove duplicate parsing within a single trusted call, then separate
static output facts from current replay authority. Reuse must bind exact bytes,
schema version and request; it must never suppress source revocation, current
policy, artifact integrity, pre-commit checks or cancellation/drain.
Pydantic v2 is a candidate for fixed native arguments/internal DTOs: evaluate
`strict`, `extra=forbid`, integer/bool/float behavior, absent vs null, Unicode,
immutable nested values and generated-schema compatibility before adoption.
Do not add a second handwritten source of truth beside frozen released schemas.
MCP dynamic schemas retain a general offline validator, independently of this choice.

P2 native engine remains an experiment only: 279 tests/3,041 distinct document
pairs matched in the isolated probe with Python-compatible pattern/format hooks.
Pure-corpus samples were 11.594/11.387/12.010s versus 0.129/0.123/0.118s.
One full process-local substitution ran in 71.733s but retained 532 output checks
and a 2.705s sampled method delay; different instrumentation/host conditions
prevent a controlled comparison with this P0 run. No replacement is approved by
those numbers alone. Files remain under `.local/delivery-r1b-native-*`.

## Reproduction And Limits

```powershell
.venv/Scripts/python.exe -m tests.agent.validation_audit_probe --output <new-directory>
.venv/Scripts/python.exe -m tests.tools.schema_replay_probe --baseline 155cf27 --output <json-path>
```

Same Windows/Python host and fixed offline fixtures as [R1](delivery-r1.md).
Host background load remains uncontrolled. Per-call percentiles use nearest rank;
recursive schema keyword visits are excluded from entry counts. End-to-end three
sample acceptance, <=15s total, <=200ms max loop lag, actual desktop questions
and authorized real Provider remain unpassed. No paid call, build/push/release.

## History Architecture Review: Analysis Before Implementation

2026-12-10, source candidate `3947ff9`. The user's updated priority is to remove
unnecessary history work before considering validation-result caching. This
section records findings and a proposed change sequence, not an implemented
optimization. Production remains the P0 candidate. The uncommitted output-cache
and duplicate-role-parse experiment was withdrawn; its tests are not evidence
for the current candidate. Startup performance remains deferred; R1b is open.

### What The 509 Reads Actually Mean

The fixed offline four-role consumer made four fixture model requests and four
`AgentRuntimeService._build` calls. It did not rebuild 509 complete prompts.
Instrumentation found 2,448 `_load_stored` entries: 509 found persisted replay
documents and 1,939 found no replay record. The 509 successful loads are the
historical ModelOutput checks within the previously attributed 532 total.
These are logical SQL-backed loads, not a count of physical disk reads.

| Upstream Phase | Historical Document Checks |
| --- | ---: |
| prepare_logical_model_step | 210 |
| load_role_decision | 66 |
| plan_snapshot | 18 |
| current_decision_basis | 16 |
| acceptance_evidence | 12 |
| accept_step | 12 |
| completion_ready | 23 |
| stage_completion | 24 |
| Other action boundaries | 128 |

Preparation also creates three replay documents, making its raw `_output` count
213. The other 128 comprise dispatch loading/factory 50, finalization barrier
48, reservation 8, settlement 8, pre-send source checks 8, role-request
preparation 4 and control refresh 2. Full ancestry stacks, including callers
above `_load_stored`, are in `.local/delivery-history-callers/history.json`.

The source-level path explains the amplification:

1. [agent_runtime.py:405](../../backend/src/devflow/runtime/agent_runtime.py#L405)
   selects all accepted current-Run model steps and acquires each replay on
   every build. `_build` then loads their material, constructs the context and
   calls `prepare_context`.
2. [sources_v2.py:306](../../backend/src/devflow/runtime/sources_v2.py#L306)
   loads material again; `_load_dispatch` at line 589 loads it for dispatch
   verification again. Later safety boundaries also verify the source guard.
3. [sources_v2.py:81](../../backend/src/devflow/runtime/sources_v2.py#L81)
   calls `replay.fact` before the base `_current`, whose virtual `_fact` can
   revisit replay. The existing traversal scope sometimes deduplicates this;
   it is not correct to count every nested call as another successful load.
4. [replay_sources.py:396](../../backend/src/devflow/runtime/replay_sources.py#L396)
   loads and decodes the record, recomputes its binding, checks embedded bytes
   and hashes, validates the full output, reconstructs messages/data references
   and verifies referenced registry records. `_binding` also checks the original
   decision basis, returning to assembly/source/ancestor verification.
5. [agent_sources.py:437](../../backend/src/devflow/runtime/agent_sources.py#L437)
   starts `_lineage` with a new visited/verified set. Each traversal walks plan
   and evidence ancestors. Nested replay binding can initiate another lineage
   traversal. The existing `replay.verification` scope is bounded by transaction,
   thread, time and database revision; it intentionally cannot survive arbitrary
   later actions, writes or authorization changes.

The necessity is to reject obsolete or revoked prerequisites before using a
decision. Repeatedly decoding unchanged output bytes and reconstructing the same
dependency data is an incidental consequence of combining that check with full
materialization. Removing the source check outright would be incorrect.

### Work Measured And Its Limits

| Operation | Count | Accumulated Time Where Measured |
| --- | ---: | ---: |
| Strict JSON decoding | 46,727 | 5.346s |
| Canonical JSON encoding | 12,514 | 2.932s inclusive |
| SHA256 construction | 26,974 | 0.263s constructor time only |
| Instrumented UnitOfWork SQL execute | 63,829 | 2.470s |
| Artifact `_read_verified` | 335 | 1.821s |
| Replay `fact` | 5,011 | overlapping call time |
| Original-basis `_lineage` | 1,416 | overlapping call time |
| Registered `_load_assembly` | 905 | overlapping call time |
| `load_model_material` | 9 | overlapping call time |

Artifact counts include publication verification and catalog access as well as
rereads; SQL counts omit raw-connection PRAGMAs and do not establish storage-device
I/O. Hash constructors do not include every possible update operation. Inclusive
method times overlap and must not be summed into an elapsed-time breakdown.
The runner took 102.306s (wrapper 106.224s, CPU 97.719s), succeeded and released
its workspace and HTTP clients. Instrumentation and host conditions differ from
the earlier 122.321s sample: this is attribution evidence, not a speedup.

A separate fixed-content long-history probe used real SQLite selection and
`ContextSourceService._current`, with setup/acquisition excluded:

| Selected Messages | Three Check Times (s) | SQL Per Check | Snapshot Decodes | Total Snapshot Bytes Decoded |
| --- | --- | ---: | ---: | ---: |
| 1 | .014907 / .012261 / .011338 | 4 | 1 | 1,626 |
| 4 | .029364 / .024909 / .027471 | 13 | 4 | 17,100 |
| 16 | .037092 / .035088 / .032581 | 49 | 16 | 237,936 |
| 64 | .235387 / .235990 / .217443 | 193 | 64 | 3,664,320 |
| 100 | .470583 / .476487 / .450290 | 301 | 100 | 8,904,300 |

[sources.py:173](../../backend/src/devflow/runtime/sources.py#L173) joins the same
`run_inputs.input_snapshot` for each historical user source, hashes and decodes
the entire selection, then selects one ordinal. N selected messages therefore
cause N decodes of an O(N) snapshot. At 100 messages, the 89,043-byte snapshot is
decoded 100 times. This establishes quadratic bytes processed on this path,
not quadratic wall time for the whole product. This probe measures selected
cross-Run user history, not a 100-turn model-output ancestry run; that latter
case remains unmeasured. No synthetic projection is substituted for production.

### Active State, Persistence And Trust

DevFlow is not a pure Event Sourcing implementation reconstructing all current
state from an event log. It uses transactional business tables, append-only
source/binding/replay records, audit events and separate LangGraph checkpoints.
Here, "replay" primarily reconstructs Provider history and verifies provenance.
It does not mean reexecuting the historical tools.

[execution_owner.py:85](../../backend/src/devflow/runtime/execution_owner.py#L85)
holds identity/profile/driver, and
[run_graph.py:55](../../backend/src/devflow/agent/run_graph.py#L55) holds current
requests, outcomes and control cursors. These are active memory state, but they
are not a shared parsed transcript consumed across all the above services.
The persisted source/binding records remain authoritative. Existing
[run_driver.py:217](../../backend/src/devflow/runtime/run_driver.py#L217) rejects
`recovering`/`recovery_required` owner starts; this review does not claim a new
resume capability or propose changing that contract.

[Artifact storage](../../backend/src/devflow/infrastructure/artifacts/store.py#L85)
provides Run ownership and raw/projection separation, atomic no-replacement
publication, size/digest checks, and path/file/link/race checks. IDs are UUID-based
names with SHA256 metadata, not content-addressed filenames. Hashes bind bytes
to evidence and detect corruption; they do not grant authorization.

| Boundary | Required Work | Reusable Data |
| --- | --- | --- |
| External Provider/MCP/input/import | Bounds, strict parsing, applicable schema, identity and provenance checks | Parsed immutable value after admission |
| Same coherent internal operation | Check expected binding and object ownership; prevent mutation | Already decoded immutable bytes, messages and indexed selection |
| Persistent reopen/restart/import | Verify version, identity, digest/structure and cross-record consistency | Materialized objects after successful verification |
| Pre-send, pre-effect, acceptance or commit | Current owner/epoch, source head/version/status/expiry, policy/capability and durable approval/consumption rules | Immutable payload shape; never an old authorization decision |
| Artifact reopen or external exposure | Current registration/classification plus existing filesystem integrity checks | Verified bytes within the operation; no mtime-only integrity shortcut |

Source withdrawal and version advancement must still invalidate dependent actions.
Ordinary internal object reuse need not reopen a file or parse its JSON again.
However, extending reuse across actions would change corruption-detection timing:
keep existing filesystem checks at action boundaries until an explicit boundary
contract and tampering regressions establish equivalence. Same process does not
make a mutable dict, file path or arbitrary caller-supplied object trusted.

### Pinned Open-Source Comparison

- [Codex SessionState](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/core/src/state/session.rs#L90)
  owns a ContextManager. Its [history storage](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/core/src/context_manager/history.rs#L127)
  uses `Arc<Vec<ResponseItemEnvelope>>`, sharing read snapshots and using
  copy-on-write updates with history revisions. [RolloutRecorder](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/rollout/src/recorder.rs#L1072)
  queues appended items and offers acknowledged persist/flush operations.
  [Recovery](https://github.com/openai/codex/blob/d808db4dc8aa7223321d545ae6286dedd4f78273/codex-rs/core/src/session/rollout_reconstruction.rs#L563)
  reconstructs from a compatible retained history checkpoint plus its suffix,
  or the supplied history when no usable checkpoint exists. This supports
  separating active history from reconstruction, not copying its failure policy.
- [OpenCode history](https://github.com/anomalyco/opencode/blob/9f3a85d5eea6517f4e634681b7b46988021c58d8/packages/core/src/session/history.ts#L230)
  batch-selects ordered persisted messages from a usable compaction boundary,
  hydrates parts and decodes into entries consumed by
  [context loading](https://github.com/anomalyco/opencode/blob/9f3a85d5eea6517f4e634681b7b46988021c58d8/packages/core/src/session/context.ts#L274).
  It can expand the window when a native checkpoint is incompatible. This
  revision remains database-backed; it is not evidence that every agent keeps
  its entire session permanently in memory.

The useful common pattern is explicit materialization and ownership of parsed
history. Neither reference justifies dropping DevFlow's source revocation,
approval, sandbox or durable side-effect contracts. No new compaction or Event
Sourcing framework is needed for the measured issue.

### Recommended Minimal Sequence And Exit Criteria

1. **First implementation package: batch historical selection.** In one coherent
   read operation, load/hash/decode the selected input snapshot once and index
   it by message ID/ordinal. Pass that parsed selection to source checks; keep
   per-source eligibility/version checks and transactional rechecks. No global
   validation cache, new database table or owner lifecycle change. Primary
   targets: `sources.py` and its existing historical-source callers/tests.
   Exit: 100-message check decodes one snapshot rather than 100, with unchanged
   rejection for altered selection, ordinal, version, ownership or message bytes.
2. **Then consolidate replay/context materialization.** Pass already-materialized
   immutable data from `_build` into preparation/projector stages. Within one
   coherent operation, traverse each distinct dependency once, preserving cycle
   checks and distinguishing current versus historical verification modes.
   Keep authoritative action-boundary checks and fresh reads after revision
   changes. Do not simply widen the existing verification scope across awaits,
   transactions or writes. Targets: `agent_runtime`, `sources_v2`, `replay_sources`
   and `agent_sources`; define the smallest typed handoff supported by callers.
3. **Only if residual measurements justify it: owner-scoped active history.**
   Retain parsed immutable entries, append only after durable commit, and discard
   or rebuild after restart, owner/epoch/version mismatch or failed commit.
   Preserve input order, selected-window limits, tool call/result pairing and
   existing checkpoint reconciliation. Start with the supported active Run;
   do not introduce a second writable Session authority or new recovery promise.

No validation-result cache is recommended in the first package. Any later reuse
of validation results must include content digest, schema identity and full
transitive schema fingerprint, plus semantic-rule/validator-policy version.
Mutable authorization, expiry and source status are checked independently.
Typed internal values/Pydantic and jsonschema-rs remain separate measured
decisions, not prerequisites for this architecture repair.

Use the same serialized response corpus before/after for the structural replay
comparison; preserve response/schema hashes and outcomes. Separately run the
fixed four-role consumer without network or paid models, recording logical
top-level loads, empty probes, distinct records/assemblies, decode/hash/SQL/file
counts, CPU/wall, per-operation P50/P95/P99 and loop delay. Report every full-run
sample; three full runs do not establish an end-to-end P99. Add the 1/4/16/64/100
history sweep and a bounded accepted-model-history sweep, explicitly separating
fixture setup, recovery materialization and warm active processing.

Mandatory regressions cover malformed data and schema changes, snapshot/artifact
tampering, revoked/expired sources, cross-Run access, durable approval replay,
cancel/owner replacement, transaction rollback, and paired tool results. Scale
tests to the package touched; repeat the unchanged full matrix only at its exit.
Reduced CPU work and async responsiveness are separate acceptance conditions;
worker offload alone cannot establish less history work or safe cancellation.

Diagnostic reproduction (local scripts and raw output are not source artifacts):

```powershell
.venv/Scripts/python.exe .local/delivery-history-audit.py --output <new-directory>
.venv/Scripts/python.exe .local/delivery-history-length.py
```

The length script writes `.local/delivery-history-length.json`; preserve a prior
result before rerunning. This analysis adds no production edits, dependencies,
paid calls or release claims. The next implementation exit is package 1 above,
not a broad rewrite of all history, tools and persistence.

## Package 1: Batch Historical Selection

2026-12-10. User approved the architecture review and explicitly requested this
package. Baseline `3947ff9`, original worktree; production changes limited to
`runtime/sources.py`, `sources_v2.py`, `agent_sources.py` and `agent_runtime.py`.
This supersedes the analysis-only status above, not the R1b exit requirements.

The private selection dataclass owns an ID-to-(ordinal, version, message) index
for one unchanged SQL transaction. One actual `input_snapshot` read supplies the
same immutable bytes to SHA256 and strict JSON parsing. A batch read of the
selection rows checks count, unique IDs, contiguous ordinals, order and versions
against that parsed document. Reuse rejects a different Run, transaction or SQL
revision, including savepoint/rollback and schema changes. No global validation
result cache, new schema or dependency was added.

`acquire_many` reads and checks all sources, performs any Artifact I/O outside
the transaction, then reads a fresh selection and rechecks every fact before
atomic source registration. An invalid later item rolls back the whole batch.
Current message eligibility, version, status/expiry, Run/session/workspace
binding, content/reference integrity and source withdrawal checks remain.
Snapshot checks do not replace action-level Owner, approval or sandbox checks.

The actual Agent history acquisition now uses the batch API. Candidate and
SourceGuard checks use batch materialization. Context registration feeds its
already-checked candidate versions directly to the pure guard comparison;
subsequent action boundaries perform fresh authoritative source checks.
Ordinary message sources no longer probe `model_replay_sources` through
`replay.fact`; artifact/model replay still follows its existing verification.

The requested validation stack direction is retained: Pydantic v2 for future
fixed external/native-argument boundaries, JSON Schema for dynamic protocols/MCP,
and dataclasses/TypedDict for trusted internal values. This internal selection
index needs a dataclass, not another runtime schema or dependency migration.

### Identical-Snapshot Offline Results

`tests.runtime.history_selection_probe` loads the baseline source from Git into
an isolated module and compares it with current code on the **same persisted
snapshot bytes, Run and source versions** for each length. Three alternating,
uninstrumented samples exclude fixture setup and assertions. A separate pass
counts source-module hashes/JSON, UnitOfWork SQL, and traced Python peak memory.
SQL counts do not include raw PRAGMAs or measure physical device I/O.

| Messages | Before Wall (s), All 3 | After Wall (s), All 3 | Snapshot Reads/Hashes/Decodes, Each Before -> After | SQL Before -> After |
| --- | --- | --- | --- | --- |
| 16 | .018943/.019660/.018577 | .013609/.015259/.013056 | 16 -> 1 | 49 -> 35 |
| 64 | .079002/.079465/.077560 | .019935/.019600/.019624 | 64 -> 1 | 193 -> 131 |
| 100 | .172668/.166604/.169207 | .024421/.024238/.024137 | 100 -> 1 | 301 -> 203 |
| 500 | 3.528580/3.541604/3.556123 | .085281/.085250/.084177 | 500 -> 1 | 1501 -> 1003 |
| 1000 | 14.423041/14.449339/24.822011 | .158560/.161767/.445594 | 1000 -> 1 | 3001 -> 2003 |

| Messages | Snapshot Bytes Hashed And Decoded, Each Before -> After | Traced Python Peak Bytes Before -> After | Diagnostic Wall Before -> After (s) |
| --- | --- | --- | --- |
| 16 | 238,192 -> 14,887 | 74,533 -> 122,829 | .029319 -> .018220 |
| 64 | 3,668,416 -> 57,319 | 225,420 -> 437,522 | .205450 -> .037456 |
| 100 | 8,914,300 -> 89,143 | 321,429 -> 675,548 | .499471 -> .053048 |
| 500 | 221,371,500 -> 442,743 | 1,420,220 -> 3,773,832 | 10.082680 -> .241939 |
| 1000 | 884,743,000 -> 884,743 | 2,762,513 -> 7,705,901 | 82.052950 -> 1.236366 |

The batch index retains more data during the operation; this is a measured
linear-memory tradeoff, not a memory reduction claim. Peak is tracemalloc's
Python allocation peak during diagnostics, not total process RSS. Diagnostics
include counters, byte comparisons and allocation tracing and are intentionally
not mixed with production timing. Assertion time is separately recorded outside
both intervals (under 0.6ms per sample). Host load is uncontrolled; the slower
third 1000-message samples are retained rather than discarded.

The normal API and SQL ordinal contract allow at most **100 selected messages**;
the Agent has a separate 128-source total limit. The 500/1000 cases explicitly
extend a disposable SQLite fixture beyond those limits for storage scaling only.
Production constraints are unchanged. They are not supported desktop or full
Agent runs and cannot be used to claim that 1000-message requests are accepted.

The context pipeline additionally runs acquisition, unit/context building,
Artifact publication, registration commit and a later source check, using real
SQLite and Artifact storage, without a Provider:

| Messages | Before Wall (s), All 3 | After Wall (s), All 3 | Snapshot Reads/Hashes/Decodes, Each | SQL Before -> After |
| --- | --- | --- | --- | --- |
| 16 | 1.030883/1.033533/.993696 | .641708/.628077/.696944 | 112 -> 4 | 432 -> 231 |
| 64 | 4.473271/3.728252/3.702586 | 1.882256/1.874379/1.913634 | 448 -> 4 | 1584 -> 759 |
| 100 | 6.118683/6.110710/6.476664 | 2.840689/2.866738/2.995737 | 700 -> 4 | 2448 -> 1155 |

Four remaining reads are deliberate boundaries: acquire before/after external
content I/O, registration, and the later source check. At 100 messages, each
snapshot hash/decode processes 62,400,100 -> 356,572 cumulative bytes across the
pipeline. Its diagnostic Python peak is 2,115,100 -> 2,087,371 bytes and diagnostic
wall 15.941916 -> 10.886151s. Snapshot identities and full CPU/count/memory results
are retained in `.local/history-batch-comparison.json`. Context assembly IDs vary
to exercise new durable registration on each pass; history bytes do not vary.

This proves a benefit to the affected context workflow, not yet to all Harness
work. The full four-role consumer with 16 selected messages is measured separately
by `tests.agent.history_harness_probe`:

| Full Consumer Metric | Before | Package 1 |
| --- | ---: | ---: |
| Setup | 12.746s | 12.897s |
| Test body wall | 168.471s | 116.632s |
| Test body CPU | 135.875s | 98.047s |
| Top-level test assertion calls / time | 143 / .002116s | 143 / .001633s |
| Runner including setup/cleanup | 181.427s | 129.628s |
| Heartbeat delay P50/P95/P99 | 21.004/170.691/987.119ms | 16.649/145.312/1070.501ms |
| Heartbeat maximum delay | 7.689s | 4.660s |
| Fixed offline model responses / selected history | 4 / 16 | 4 / 16 |

Both finished successfully with formal-result, original-response and resource
release assertions. Test-body wall includes fixture orchestration and a 10ms
diagnostic heartbeat; only assertion method execution is separately timed,
not argument construction or every fixture helper. This is one full-run sample
per implementation, not an end-to-end percentile estimate or a passed R1b gate.
The local work is reduced, but large synchronous delays remain (P99 did not
improve in this sample). Do not generalize the ~31% observed wall reduction to
all requests or claim the <=15s/<=200ms goals have been met.

Other writers changed shared Runtime files during testing. The first attempted
baseline-module-only run failed because a concurrent replay implementation
required the new batch API; `.local/history-harness-before.json` is a failed
mixed-version diagnostic, not performance evidence. The final comparison uses
the same Git archive of `3947ff9`, with only this package's four-module edits
overlaid for the after case in a disposable non-Git test directory. It creates
no worktree and never replaces working files. The archived source identity and
measured module hashes are in `.local/history-harness-isolated-before.json` and
`.local/history-harness-isolated-after.json`. These runs intentionally exclude
concurrent entry-planner and replay-lineage changes; they do not certify the
whole mixed worktree. History text is identical; generated Run/artifact IDs
vary, unlike the byte-identical snapshot microbenchmark.

### Runtime And Audit Boundary Review

Model replay and decision lineage still define the full dependency graph. Their
structural work is reused only inside the existing transaction/thread/time/
validation-revision scope. The scope is discarded at the boundary; the table
states the protected invariant and its trigger, not permission to skip current
authorization checks.

| Current Check | Invariant Protected | Recommended Trigger |
| --- | --- | --- |
| Replay `_binding`: accepted attempt, retirement, closed Provider, epoch | Incomplete/unadopted/foreign results cannot become history; uncertain work cannot be silently replayed | Full binding verification when adopting or hydrating persisted replay; retain current owner/epoch and lifecycle checks at action boundaries |
| `_load_stored`: embedded bytes, hash, output shape, continuation, reconstructed messages | Stored representation matches the accepted output and exact continuation; corrupt data cannot enter model context | Initial materialization, persistent reopen/recovery/import, or changed immutable record; reuse parsed internal objects within the coherent operation |
| Replay tool mappings/results/closures | Complete ordered call/result pairing; no started/unknown operation represented as completed or retried implicitly | Group closure/adoption and hydration; current reservations/approval consumption before any new effect |
| `_load_assembly`: manifest, guard, exposure/dispatch, model input binding | Published context and tools are exactly what was measured/authorized, not a substituted model input | Registration, dispatch preparation and restoration; compare current binding/version at send and commit |
| `_lineage`: plan/evidence ancestors and original bases | Revocation of an ancestor invalidates derived acceptance; cycles cannot manufacture authority | Materialize immutable dependency edges once; check their current revocable heads at decision/acceptance/effect boundaries. Full structural traversal remains at hydration or detected structural change |
| `_current_snapshot`: current plan/evidence/input head | A decision cannot act on superseded requirements, plan or evidence | Every dependent decision/acceptance/commit; these mutable facts cannot be replaced by a successful old audit |
| Artifact read/publication | Run ownership, projection isolation, byte integrity, file identity/link/race safety | Keep current real filesystem checks on reopen/publication/exposure; reuse already-read bytes only within the established operation |

Audit-path candidates are immutable structure reconstruction and cross-record
representation checks at hydration/recovery/import. Runtime-path obligations are
current authority and dependency validity before decisions, sending, effects and
commit. An audit success must never grant execution authority. Moving the former
requires explicit object ownership and invalidation contracts, not a switch that
turns all ancestor checks off for normal traffic.

The current lineage scope caches a completed basis only after full validation;
cycle/depth checks run before a hit, writes change the validation revision, and
separate calls do not share the result. Five focused scope tests and two adopted
replay tests passed, covering same-transaction ancestor revocation, changed
current basis, exact-time/transaction boundaries, shared ancestors, and replay
revocation. This establishes the invalidation contract, not a broad speedup.

```powershell
.venv/Scripts/python.exe -m tests.runtime.history_selection_probe --baseline 3947ff9 --output <new-json-path>
.venv/Scripts/python.exe -m tests.agent.history_harness_probe --baseline 3947ff9 --history 16 --output <before-json>
.venv/Scripts/python.exe -m tests.agent.history_harness_probe --history 16 --output <after-json>
```

### Package Verification And Remaining Scope

Final targeted run: 50 tests, 49 passed and one host-dependent symlink test
skipped, 161.475s. Coverage includes the 13 historical-source/migration tests,
Artifact/catalog integrity and hardlink/reparse checks, source invalidation and
expiry, publication/candidate tampering, registration rollback, generic-context
revocation, the actual Agent selected-history preparation and replay group guard.
Native symlink creation was unavailable on this Windows host; the skipped case
is not counted as a passed real-symlink test. No Artifact reader protection was
changed. Strict mypy passed for all four modified production modules; diff checks
passed. The earlier source suite had one obsolete migration-fixture failure:
it used modern Run creation against a pre-creation-intent schema. The source-only
migration fixture now omits scheduling and stubs only the absent creation-intent
lookup; production admission is unchanged. That fixture passes in the final run.

Current working files also contain other writers' entry/replay changes, preserved
in place. Shared hunks have not been indiscriminately staged or committed. The
isolated full-consumer evidence above proves the package against its fixed
baseline; the final targeted tests prove the exercised paths in the working
tree at test time, not a complete release candidate. No paid model, dependency
replacement, new worktree, push, desktop build or broad recovery claim.

Package 1 removes the measured quadratic snapshot parsing. Package 2's bounded
material-handoff slice now uses one final-bundle traversal to identify replay
documents and load their artifact material, then carries read-only byte mappings
through context construction and publication. Current dispatch, source validity,
expiry, and revocation are still rechecked before publication; only immutable
bytes cross SQL read boundaries, never an authorization result. The bundle path reduces the fixture's
`_materialize_stored` invocations from 3 to 2; this is a call-count result, not an
end-to-end speedup claim. Publication refreshes the server clock after building,
so sources expiring during construction are rejected before publication.

Package 2 verification: 3 replay-materialization tests and 7 context-material
tests passed, including forged/split/duplicate groups, in-read revocation,
tool/source revocation, expiry during build, and exact byte reuse. Five
lineage-scope and two adopted-replay tests also passed. A current mixed-tree
offline Harness diagnostic completed four fixed responses and 16 selected
messages: body 135.204s, CPU 125.531s, assertions 0.002457s, runner 146.878s.
Heartbeat P50/P95/P99/max: 20.253/151.594/1240.224/6107.064ms. Report:
`.local/history-harness-package2-current.json`. Its history digest matches the
earlier fixture, but source identity was not captured and the tree contains
other concurrent edits; it cannot establish a package speedup/regression.
This sample preceded the final publication-clock correction. Strict mypy passed
for `sources_v2.py` and `agent_runtime.py`; scoped diff checks passed. Full
Harness performance and async responsiveness remain incomplete R1b exits. The next package must target a measured recursive
lineage/audit cost and retain live authority checks at action boundaries.
