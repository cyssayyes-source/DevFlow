# Tool session T progress

Date: 2026-12-07. Status: implementation in progress.

This record distinguishes component checks, actual Gateway/graph composition,
and real platform acceptance. A registered schema is not a delivered tool.
Ownership follows tool-session-plan.md; historical C work is reused.

## T0 baseline

- Existing modules: tools/{registry,validation,executor,readonly,patch,process,hooks}.py.
- Frozen harness: contracts/tools_v2.py and schemas/tools-v2; six native v1
  operations remain unchanged. Published baseline is 2.4.0.
- A53 (3efa45d): internal AgentExecutionOwner with exact native read binding.
  A54 Run creation intents are in progress, not public execution authorization.
- B72: actual owner/read/SDK consumer in progress. Index/Tree-sitter/embedding
  ports and background graph gates are not implemented in context/.
- C67: desktop retry requires native generation confirmation. Windows workspace,
  supervised foreground execution and fixed Git observations already exist.
- L: optional exporter components are in progress; runtime commit wiring and
  actual target authorization remain open. Existing tool queue is maintained by T.
- Shared dirty paths at entry include A runtime/runs.py, B design/progress,
  C desktop/progress, L integrations/telemetry and tests. They are not T changes.

## Per-tool acceptance

| Tool | Existing component / contract | Gateway / graph | Real platform / remaining |
| --- | --- | --- | --- |
| read_file | readonly.py; frozen read_file v1 | native_catalog and exact A53 read binding | Reverified range/BOM/encoding/hash/limits/permission cases; existing beyond-end empty behavior retained |
| write_file | text_write.py fixed PreparedPatch; independent v1 input | A PatchJournal named binding/catalog pending | Real Windows create/replace/BOM/hash/race tests pass; no actual new-tool journal call |
| edit_file | text_write.py exact bounded match count/overlap refusal | A PatchJournal named binding/catalog pending | Real Windows exact images and stale plan refusal pass |
| list_directory | directory_search.py + directory-search-v1.json | A named binding/catalog; B fixed exposure pending | Real Windows depth/pages/access/link tests pass |
| glob_search | directory_search.py, pinned pathspec 1.1.1 | A dependency/lock and catalog pending | Real Windows hidden/case/recursive/pattern limits pass |
| grep_search | grep.py + grep-v1.json; original supervised process | A original-input owner/capture/drain/Gateway binding pending | Actual rg 15.2.0 regex/literal/no-match/error/stop tests; C69 unknown-lock issue fixed |
| semantic_search | index_queries.py consumer; local_embeddings.py + semantic_index.py actual local LanceDB engine | Product defaults off; A generic Gateway/config/index-job composition pending | Pinned offline model downloaded; real ONNX/LanceDB English/Chinese ranking, exact cosine/cache/scope/hash/cancellation checks; no B engine dependency |
| get_symbols | index_queries.py consumer; symbol_index.py actual Tree-sitter engine | A generic Gateway/catalog composition pending | Actual pinned Python grammar, decorated/async/nested/UTF-16, diagnostics and bounded worker cleanup pass; no B engine dependency |
| execute_shell | terminal.py foreground/spec adapter + independent schema | A new binding pending; C production shell capability absent | Actual argv success/cancel/timeout pass; user selects Windows PowerShell 5.1 with original-script/actual-exit semantics; C70/C71 prototype only |
| manage_process | managed_process.py ledger consumer/input/output proposals | A ledger/B graph/C background gates absent | Fixture identity/authorization/log/unknown tests only; no background management claim |
| git_status | terminal.py structured fixed-profile observation | A named binding/catalog pending | Actual Windows Git NUL records/HEAD/index/dirty file tests pass |
| git_diff | terminal.py exact-file observation/artifact binding proposal | A named binding and C exact comparison-scope lease pending | Actual test-owned lease/held-file tests pass; default refuses unverified historical expansion |

## Framework acceptance

| Component | Baseline | Remaining |
| --- | --- | --- |
| Registry / SchemaCatalog | Candidate validation and fixed catalog_tools now reuse one verifier; 7 discovery cases pass | A management CAS/availability transaction retained; B old-step exposure stays authoritative |
| Executor | Native and exact-ToolRef MCP dispatch share original reservation/result checks | No production MCP or background enablement |
| Trusted discovery | discovery.py explicit bounded native refs, detached verified candidates/live availability view | No imports/activation; A persists approved candidates |
| MCP | Official SDK 2.3.0 actual memory-stream client/server protocol checks pass | A dependency/lock; trusted bounded HTTP/stdio transport and actual Gateway absent |
| Hooks / tracing | Existing veto/after/queue | L committed-fact integration remains with owners |

## Current work

T1-T4 independent component work is implemented, with named-tool integration
and actual external engines/platform capabilities still open. Production
enablement remains subject to G3, published contracts, native authorization,
resource and index gates. T5 is not complete.

## Round T1 evidence and corrections

- Existing baseline: 133 tool tests passed in 54.483s without skips.
- Original actual Gateway/read/catalog/upgrade: 34 cases passed in 168.272s.
- Published contract check: 27 schemas, OpenAPI, six baselines and 145 tests pass.
- New discovery: seven cases pass; empty exposure now verifies original catalog.
- New text writes: 19 real Windows cases; old patch plus new cases 33 pass.
- Directory/Grep: latest 29 cases pass. C69 reproduced unknown-stop input guards
  releasing early; required GrepInputOwner now retains original handles until
  verified stop/collection and explicit retirement. A must strongly own it.
- Terminal: 16 cases pass, including original Windows process/Git execution;
  historical-directory expansion requires a real comparison-scope lease.
- Index: 18 consumer/real-file cases pass; providers are explicitly fixtures.
  Total semantic byte budget now reserves a per-file bound before source I/O.
- Managed process: 14 final consumer fixture cases pass. An overlapping draft
  was consolidated before final regression; no duplicate public API remains.
- PowerShell: three actual binary/profile/gate cases pass. Observed Windows
  PowerShell 5.1.26100.9818 and Core 7.7.0; neither is enabled by the tool.
- MCP: nine official SDK in-memory protocol cases pass, no mocked SDK methods.
  A first test fixture selected an unnegotiated modern protocol/invalid ToolId;
  another omitted successful error_code=null. Corrected without relaxing gates.
- Twelve non-MCP production modules/ports pass strict normal-import mypy.
  MCP strict checking uses its separate verified SDK environment.

The first aggregate run encountered the managed-process in-flight draft import
window and is recorded as failed, not acceptance. The subsequent stable aggregate
passed 239 tests in 59.908s without skips before the final hardening below.
No paid calls, credentials, automatic server startup, production tool enablement
or public graph changes were made.

## Final review and owner refresh

- Independent review reproduced MCP new-candidate/old-ToolRef rebinding. The
  immutable definition now binds the full candidate digest via description_ref;
  changed descriptions/output schemas cannot borrow old approval or handlers.
  Nine official SDK cases passed in 3.264s and normal-import strict passed.
- Semantic verification now charges the reserved file maximum on failed reads
  or decoding, releasing unused bytes only after a verified observation. Two
  actual-file counterexamples cover failed reads and successful refunding.
- New directory/Grep/Git/managed-process numeric inputs reject integral floats
  before I/O or ledger dispatch. The frozen six-tool contracts are not changed.
- Grep now retains inputs when original collection fails despite verified stop;
  the original owner must collect late evidence before retirement. Git status
  and diff also retain their parameter snapshots across authorization callbacks.
- The final affected component run passed 86 tests in 14.356s, no skips. Final
  full tools/SDK/contracts evidence is recorded below after the last source edits.
- A56 now enforces consumed native Run authorization/revocation. B74 supplies
  a separate LangChain model candidate, not an index/parser engine; context/
  still has no semantic or Tree-sitter implementation. C72 consumed stable
  telemetry spawn; C70/C71 supplied PowerShell experiments but no production
  shell capability. L's exporter is stable at eb4e6fa; mainline fact notification
  and real target acceptance remain open. No owner changes enable T's new tools.

## Final stable verification

| Check | Result | Scope |
| --- | --- | --- |
| `python -m unittest discover -s tests/tools -q` | 248 passed, 135.829s, no skips | Old harness/native behavior plus T components and actual Windows adapter work; no new named-tool Gateway claim |
| Isolated MCP SDK `unittest discover -s tests/tools/mcp_sdk -q` | 9 passed, 2.500s, no skips | Official ClientSession/Server over actual memory streams; no production transport |
| `python -m contracts.check` | 27 schemas, OpenAPI, six release baselines, 145 tests passed (4.242s) | Existing published contracts unchanged |
| Strict mypy, normal imports | 12 non-MCP files passed; MCP client/Executor two-file check passed | No ignored production type errors or shared dependency edits |
| C70/C71 PowerShell 5.1 experiment, independently consumed by T | 12 passed, 13.502s, no skips (14.234s including native version probe) | Exact user-prioritized interpreter, original Job lifecycle and unchanged script/status semantics; test-owned admission only |

These commands use `.venv/Scripts/python.exe`, except MCP tests which use
`C:/Users/24586/.codex/tmp/devflow-t-mcp/Scripts/python.exe`. The exact MCP mypy
command is in tool-mcp-handoff.md. The 34-case actual Gateway/catalog/read/upgrade
regression above remains earlier integration evidence, not proof of new named
tools. The full suite emitted asyncio slow-task diagnostics under concurrent
workspace load but completed successfully. No test was skipped or reclassified.

T5 remains open: A ToolRefs/generic Gateway/journal and release composition, B
managed-resource graph, C production PowerShell/profile and
exact Git comparison-scope capability, A/C bounded MCP transport and A/L committed
fact composition. Those dependencies and precise inputs are in the handoff files.

## Direct local engine implementation and user product decision

The user clarified that a tool implementation should not wait for another chat
to implement its engine. T now owns both local engines through the existing
ordinary ports. Earlier B engine ownership/dependency descriptions above are
historical; they do not block these implementations. B retains graph/exposure
ownership and consumes normal tool contracts.

SemanticSearchSettings defaults disabled. Enablement with no model requires
explicit download confirmation (approximately 252 MB including tokenizer/config)
or a user-selected local directory/weight path. Queries are offline and never
download or build implicitly. Development has downloaded and verified the exact
six-file model in C:/Users/24586/.codex/tmp/devflow-t-index-model. Desktop settings,
download service and formal Gateway composition are not claimed as implemented.

The pinned real model is multilingual MiniLM-L12-v2, quantized ONNX CPU, with
384-dimensional vectors; the first implementation used sqlite-vec for exact
cosine ranking, corrected to LanceDB in the follow-up below. Tree-sitter
uses the real pinned Python grammar. Source snapshots, hashes and current access
guards remain mandatory. CPU work runs in fixed bounded Windows child Jobs;
original children are joined on cancellation and model files remain locked while
native libraries consume them.

17 actual engine/platform cases passed in 38.636s, no skips. The first semantic
run found a missing cache-coverage check; the permanent forged-cache regression
now passes. A build-worker trial exposed tokenizer thread-pool memory pressure;
tokenizer parallelism is now disabled and CPU threads capped. The final suite
includes real multilingual ranking, independent exact-cosine comparison,
restore/profile/revision/coverage validation, live source staleness and read
denial, model file locks, settings defaults and cancellation/deadline cleanup.
Strict mypy passes the four new production modules. No optional dependency or
shared lock file was edited by T. Exact interfaces, versions and reproduction
commands are in tool-local-index-handoff.md.

Independent review also reproduced a shutdown cancellation spin and blocked
IPC bypassing the deadline. The raw executor Future, parent-held limited Job
and supervised original transfer thread now cover both; closing pipes before
joining the transfer is mandatory. Actual suspended-child/loop-shutdown
regressions pass, and independent re-review closed both findings. One failed
repair trial was terminated and not counted as acceptance. Existing query
consumer regression passed 20 cases in 0.613s, no skips.

## LanceDB correction required by the implementation plan

The user correctly identified the planned vector store: architecture/01,
three-session-plan B7 and design/13 line 112 all select LanceDB after evaluation.
Choosing sqlite-vec was T's unauthorized implementation deviation. The real
storage/query implementation now uses LanceDB 0.42.1/PyArrow 26.0.1 with the same
offline model, ordinary ports and admission boundaries. Existing sqlite cache
artifacts are explicitly rejected, not silently migrated or used as fallback.
The shared uv.lock sqlite-vec entry is independently required by
langgraph-checkpoint-sqlite and must not be removed as part of this correction.

LanceDB native datasets, sealed file manifests, fixed float32 vector schema and
exact cosine prefiltered queries replace SQLite construction/search. Parent-owned
temporary directories are removed after the original limited worker exits,
including cancellation. No cached source bodies are persisted. Tests now read
the actual Lance dataset for independent cosine comparison and reject forged
metadata/files, compressed/duplicate/traversing archives and old SQLite bytes.
The original default-off/download/manual-weight product requirement is unchanged.

Final LanceDB round: 19 actual engine/lifecycle cases passed in 48.869s, no skips;
20 ordinary query-consumer regressions passed in 0.584s. Strict mypy passed all
four index modules. Native-vector cosine comparison, multilingual ranking,
permission prefilter top_k=1, empty dataset and parent-owned cache cleanup pass.
The initial Windows socketpair ordering failure and archive-path exception
classification failure were corrected and retained as failed-run history in the
local index handoff. No shared dependency/lock or other owner's code was edited.
