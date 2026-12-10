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

P1 next: remove duplicate parsing within a single trusted call, then separate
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
