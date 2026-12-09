# B147: Persisted Parser Tool Consumption

## Scope

Baseline: b97b420, including the stable A2 local-index integration merged by
6a59d86. Isolated checkout:
`C:/Users/24586/.codex/worktrees/b147-index-consumer/DevFlow`.

`tests/agent/test_index_tool_recovery.py` consumes the actual LocalIndexCatalog,
LocalIndexRuntime, ObservationGateway, Windows workspace, Tree-sitter worker,
RoleCandidateService and persisted ToolCycle. Model traffic is one offline
ChatOpenAI request through the explicitly selected langchain_models_v1 adapter.
The test reuses the existing trusted actor/source fixture and a small ToolCycle
root; it does not claim full production Owner/profile or desktop composition.

The fixture publishes a parser-only catalog containing the original exact
native.parse_symbols ToolRef. The original definition and implementation digest
are unchanged. Only that tool is enabled; build_index and semantic_search remain
disabled. Installed tree-sitter 0.27.0 and tree-sitter-python 0.25.0 are used;
there is no dependency installation, credential-file access or paid request.

## Evidence

- The accepted model call maps the original provider call to the exact parser
  ToolRef and Run identity. The original reserved call is already started when
  the real parser executes.
- The result contains invoice_total, the exact source hash, complete=True and
  no diagnostics. The source file bytes remain unchanged.
- The Gateway commits success/adoption while the graph is still at its original
  execute_one_tool checkpoint. The original driver and writers are stopped.
- Reopening the same saver/epoch and rebuilding the consumer reads the original
  result and completes one group receipt. Patches reject any reprepare,
  redispatch or parser execution during replay. Physical parser visits remain1;
  original role/mapping/attempt/call/observation tables remain byte-equivalent.
- There is one adopted observation and one model attempt. No local-index
  snapshot or manifest artifact is published. Semantic model construction and
  implicit build are patched to fail; both remain unused.
- The original Gateway proves its own drain before and after reopening. The
  new result-reading Gateway cannot prove the original execution's retirement.
  Historical result consumption is not a transfer of execution ownership.

Command, run from the isolated checkout:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_index_tool_recovery",verbosity=2)'
```

Final: **1 passed in 19.156s, no skips**.

Initial test failures are retained as test-development evidence:

1. 4.510s: the reused legacy Run fixture requires every catalog member enabled;
   the full index catalog correctly failed admission with disabled build/search.
   The fixture now publishes only the original parser ToolRef.
2. 22.168s: parsing and replay passed, but the test incorrectly expected a new
   result-reading Gateway to prove original ownership. The final test explicitly
   requires that new proof to fail and the retained original proof to succeed.

No production repair or independent review is claimed. This is same-epoch
stopped checkpoint consumption, not process takeover or resumed unknown work.
Semantic build/search, full retrieval acceptance, public composition, G3 and
the overall B objective remain outside this round. Engine ownership stays with T.

## B148: Original Parser History In The Next Request

Baseline4483e58; isolated checkout
`C:/Users/24586/.codex/worktrees/b148-index-continuation/DevFlow`.
Added `tests/agent/test_index_model_continuation.py`, composing the B147 fixture
without inheriting/discovering its separate test cases. This one chain needs the
actual original parser result, then exercises the previously unverified consumer
from that result into the next model input.

After the original ToolCycle result reopen, a fresh GenericContextSourceService
acquires the original accepted response and complete mapped tool group. Its
history contains the actual symbol data/hash, provider_call_id, original internal
call_id and explicit historical/complete_result_data coverage. A new empty tool
exposure does not erase the old call's original definition/protocol material or
authorize another tool call.

GenericContextBuilder measures the original trigger plus the whole mandatory
replay unit using measure_dispatch and the same explicit LangChain provider.
The actual source ledger registers that input/spec. The next model step is
prepared in a real SQLite graph, stopped and inspected on a new same-epoch
adapter, then sent through the original active verify_prepared_step and Gateway.
The captured offline HTTP body must contain exactly the original function call
and result, with the original provider call ID and full parsed historical facts.
Its byte length must equal the registered measurement; tools is empty.

The second result is accepted. Total: two physical offline requests,48 native
tokens, one physical parser call; no change to role/mapping/tool/observation
facts and no source-file change. Parser redispatch, implicit build and semantic
model construction are forbidden during continuation. Finally the test revokes
the original replay SourceVersion, reopens the source service and verifies that
reacquisition is refused without a third request or changed execution rows.
This is original-source revocation, not proof of semantic-index stale-hit checks.

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.agent.test_index_model_continuation",verbosity=2)'
```

Final: **1 passed in22.392s, no skips**. Initial24.025s test failed because it
called Gateway.request_once again outside the original active graph operation;
the live verifier correctly refused it. The test now consumes the outcome saved
by the original request_once node. The same correction also made the HTTP
assertion follow the existing outcome/content wire wrapper rather than expecting
bare history. No production guard or timeout changed.

This is actual ledger/context/ChatModels consumption with explicit fixture
role context and small graphs, not full production Owner/task success, a new
public capability, cross-epoch recovery, semantic retrieval quality or G3.
No paid call, dependency change, secret-file access or duplicate engine code.

## B149: One Original Build And Reopened Stale Query

Baseline2f8264e; isolated checkout
`C:/Users/24586/.codex/worktrees/b149-semantic-consumer/DevFlow`.
Added opt-in `tests.agent.test_semantic_tool_recovery.actual_suite()` using the
already installed, hash-verified local model at
`C:/Users/24586/.codex/tmp/devflow-t-index-model`. The test explicitly enables
that local model only in its temporary service. It neither downloads a model
nor changes production/default configuration.

One offline ChatOpenAI response produces three exact provider calls in one
original group: build_index, semantic_search and a second semantic_search.
The fixture publishes the original build/search ToolRefs, keeps their actual
definitions/digests, and registers them through normal metadata and the Run
catalog. Trusted actor context and the small ToolCycle root remain explicit
fixtures, not production Owner composition.

The real Windows Gateway reserves and executes a bounded build using the
installed local embedding model and native LanceDB. Both cache artifacts are
registered through the original build job settlement. The first actual search
returns invoice.py with the original SHA-256 and invoice_total text; coverage
correctly remains incomplete for the explicitly selected file set.

At the third call's original execute checkpoint, the graph is stopped and its
saver closed. The test changes the workspace file, then reopens the same
checkpoint/epoch with the actual original Gateway still retained. The second
search keeps the same index revision but returns no matches and stale_hits=1.
prepare_build is forbidden throughout both query phases, so no query rebuilds
or replaces the original cache. The externally changed source bytes remain
unchanged by query execution.

The completed group contains exactly three succeeded/adopted calls, one group
receipt, two index artifacts and one model attempt. ReplaySourceService reads
all three original provider-call identities and the complete stale-query data
as one four-message history unit. Original Gateway drain succeeds. No test or
local worker process remains running.

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import os,sys,unittest; sys.path[:0]=["backend/src","."]; os.environ["DEVFLOW_TEST_MODEL_PATH"]="C:/Users/24586/.codex/tmp/devflow-t-index-model"; from tests.agent.test_semantic_tool_recovery import actual_suite; result=unittest.TextTestRunner(verbosity=2).run(actual_suite()); sys.exit(not result.wasSuccessful())'
```

First run: **1 passed in61.878s, no skips**. No production fix, dependency
installation or separate engine implementation. This verifies the persisted
model-to-tool consumer and stale-hit boundary, not a new ranking-quality matrix,
whole-repository coverage, cross-epoch recovery, production/public profile or
installed desktop acceptance. T's engine-quality evidence remains separate.

## B158: Enabled Index Through The Original Production Owner

Baseline5639229; reused the existing B checkout. Added the opt-in
`tests.models.test_semantic_owner_success.actual_suite()` consumer. It reuses
the actual desktop Owner composition, registered Run, original retained driver,
SQLite business/checkpoint stores and Windows workspace. The test explicitly
enables the already-installed, hash-verified local embedding model in a
temporary service; no model download or production default change occurs.

The original task creates a local index for `invoice.py`, then invokes the
catalog-bound `native.build_index` and `native.semantic_search` tools in one
mapped group. Embedding work, LanceDB, source hashing, tool reservations,
artifacts and settlement are real. Only model HTTP responses are supplied by
offline `httpx.MockTransport`; the original ChatOpenAI/LangChain, Gateway,
retry/accounting, planner/evaluator/reporter, graph and finalizer run. The next
actor request must contain both original provider call IDs and the complete
registered observation data. Assertions cover exact source digest and index
revision agreement, stale-hit count, incomplete coverage, five accepted
attempts/100 tokens, two adopted calls, two artifacts, one formal result and
finished event, released claim and no-write replay.

Command from the reusable B checkout:

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import os,sys,unittest; sys.path[:0]=["backend/src","."]; os.environ["DEVFLOW_TEST_MODEL_PATH"]="C:/Users/24586/.codex/tmp/devflow-t-index-model"; from tests.models.test_semantic_owner_success import actual_suite; result=unittest.TextTestRunner(verbosity=2).run(actual_suite()); sys.exit(not result.wasSuccessful())'
```

Final: **1 passed in540.177s, no skips**. The initial run reached formal
success but failed a test-only assertion that expected tool names in
`operation`; the ledger correctly records `observe` and identifies tools by
`tool_id`/ToolRef. The corrected assertion passed without production changes.
This long local run had substantial synchronous setup/model-call waits; it is
functional evidence, not a responsiveness or performance pass. B-BUG-004
remains separately tracked. No paid call, dependency change, real credential,
public/installed UI activation or G3 acceptance is claimed. Engine ownership
and ranking-quality acceptance remain with T; B7 still needs normal
management/installed UI and fault/recovery acceptance.

## B163: Fixed Repository Function Localization Measurement

Added opt-in `tests.agent.index_quality_probe` and the fixed
`tests/agent/fixtures/index_quality_v1.json` query manifest. The sixteen queries
(eight English, eight Chinese) and exact target symbols were fixed before the
first run. Corpus bytes come from seven real Python files at
`00d617aaea764323ca5ff831f714d36114b81f6e`, loaded through Git, with target line
ranges resolved by Python AST. No labels or queries were changed after scoring.

The probe reuses LocalEmbeddings, LocalSemanticIndex and IndexQueryTools with
the original Windows workspace guard. It builds once, queries the exact index
revision once per query, verifies returned snippet bytes/hash against the fixed
corpus, then closes the index and checks worker retirement. It neither downloads
weights nor invokes a model API. Errors count as misses; exit0 only means the
measurement completed, not that retrieval quality passed.

```powershell
.venv/Scripts/python.exe -m tests.agent.index_quality_probe --model-path C:/Users/24586/.codex/tmp/devflow-t-index-model --output .local/b163-index-quality/report.json
```

First and only measurement: all16 queries completed without error; all workers
reaped. Build32.614s; query total88.030s, mean5.502s, range5.140-6.797s. All
queries reported seven indexed files, zero failed/excluded files and complete
coverage of this small corpus. These timings include the actual per-query
worker path; they are not isolated embedding or whole-application latency.

| Sample | Queries | Hit@1 | Hit@5 | MRR@5 |
| --- | ---: | ---: | ---: | ---: |
| All | 16 | 31.25% | 68.75% | 0.473958 |
| English | 8 | 50.00% | 75.00% | 0.593750 |
| Chinese | 8 | 12.50% | 62.50% | 0.354167 |

| Query ID | First relevant rank |
| --- | ---: |
| checkpoint-cancel-en | 4 |
| checkpoint-absence-zh | miss |
| embedding-offline-en | 1 |
| embedding-offline-zh | miss |
| vector-permission-en | miss |
| vector-cache-zh | 2 |
| search-stale-en | miss |
| search-stale-zh | 3 |
| model-retry-en | 1 |
| model-retry-zh | 1 |
| context-trim-en | 1 |
| context-source-zh | 2 |
| symbol-parse-en | 1 |
| symbol-parse-zh | miss |
| guard-identity-en | 2 |
| model-result-zh | 2 |

Relevant means the correct file and any overlap with the fixed target function
range. It does not prove the returned fragment fully answers the question;
large functions have more opportunities to match. Language subsets are not a
fully paired translation study. This selected seven-file corpus has fewer
distractors than a whole repository, no held-out tuning split and no repeated
latency samples. The observed Chinese top1 result and five top5 misses are
limitations to retain, not a pass or a correctness defect inferred from scores.
Broader retrieval-quality acceptance and improvement remain open. No new
production threshold, engine, dependency or public capability was introduced.

Evidence hashes (SHA-256):

- Fixed query manifest: `2e92a1909dda1fc0b89743e2b6f7169a10d7058603a9b007e4e115d2a681e589`.
- Executed runner: `5215a07c12d44eb740cb119b9516eadae5f400ff96ed3b0a917d1ee3ee0d5e29`.
- Full local report `.local/b163-index-quality/report.json`: `f4d426bbd629f3c12ee2d34cb3ee9634fd3ef74d0496a0c1a542eac5aeccecfb`.
- Index snapshot: `d96dc520e468eff92a86f7cad0a77dabb496597ae1738843c9d5502a58a35ad5`.
- Embedding profile: `2ac1539468711c37642ec10e28d0fc393eeff622d517a5db0206b43441f16327`.

The full local report preserves every ranked snippet, score, coverage,
per-query duration, corpus hash, model manifest, package version and source
dirty listing. Engine files were clean. Concurrent A runtime/telemetry changes
were not staged by B and this is not a clean-build acceptance claim. Installed
FastEmbed0.9.1/ONNX Runtime1.32.0/LanceDB0.42.1 use the existing pinned
multilingual MiniLM model; no package installation was performed by this round.

## B164: Current Source And Scope After Actual Vector Ranking

Added opt-in `tests.agent.test_index_query_invalidation` on743e5ac. It builds a
real local LanceDB index with the existing verified offline model, then holds
each query after the original worker returns real ranked hits and has exited,
but before LocalSemanticIndex/IndexQueryTools deliver the result. The barrier
does not replace rankings or simulate the embedding engine. Three independent
queries exercise current changes at this exact delivery window:

- Replace the indexed file: original hash mismatch removes every old excerpt,
  records stale hits and incomplete/truncated coverage, and preserves the new
  workspace bytes. No file observation is published for rejected hits.
- Revoke file read permission: the original index filters the ranked hit before
  any WorkspacePort file read. Matches/observations are empty, bytes_read=0 and
  coverage reports exclusion/incompleteness.
- Revoke scope listing permission: the complete query refuses with
  FILE_ACCESS_DENIED; no result is returned to the caller.

Each case checks exactly one actual semantic worker invocation, an unchanged
original cache snapshot and no live multiprocessing children. The fixture uses
one small file for deterministic boundary checks, not retrieval-quality scoring.
It uses no model HTTP, Provider, Gateway or graph simulation and is not evidence
of concurrent native file mutation during an OS read, installed UI or B6.

```powershell
$env:DEVFLOW_TEST_MODEL_PATH='C:/Users/24586/.codex/tmp/devflow-t-index-model'
.venv/Scripts/python.exe -m tests.agent.test_index_query_invalidation
```

First execution: **3 passed in22.584s, no skips**. Existing production behavior
passed without repair; no production source, dependency or engine was changed.
The opt-in entry refuses missing local model configuration rather than silently
downloading weights; normal unittest discovery does not run model provisioning.
B163's weak ranking results remain unchanged and broader B7 quality, installed
management and fault/recovery acceptance remain open.

## B166: Coverage Versus Ranking Diagnosis

Added opt-in tests.agent.index_quality_depth_probe. It reuses B163's unchanged
manifest, exact seven-file corpus, installed model and original LocalSemanticIndex.
It inspects the actual self-built LanceDB rows rather than simulating chunking,
then asks the existing plain query port for100 candidates per original query.
This is an explicitly separate diagnostic surface: it does not expand the
production tool's top5/snippet budget or imply all100 snippets can be delivered.
No query, target, embedding, chunker, ranking or source authorization changed.

```powershell
.venv/Scripts/python.exe -m tests.agent.index_quality_depth_probe --model-path C:/Users/24586/.codex/tmp/devflow-t-index-model --output .local/b166-index-depth/report.json
```

First run measured all16 queries without errors and reaped all original workers.
The actual index contains401 chunks. Build27.535s; query total91.325s,
mean5.708s, range5.292-7.264s. All16 top5 candidate paths/ranges/scores exactly
match the original B163 report. Engine/embedding/query/worker source files have
no diff from B163's00d617a. Manifest and all three index-profile hashes are also
unchanged. Independent cutoff/error arithmetic checks passed: ranks6/20/100
do not inflate Hit@5 or MRR@5, and a query error counts in the denominator.

| Sample | Hit@1 | Hit@5 | Hit@20 | Hit@100 | MRR@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| All16 | 31.25% | 68.75% | 93.75% | 100% | 0.473958 |
| English8 | 50% | 75% | 100% | 100% | 0.593750 |
| Chinese8 | 12.5% | 62.5% | 87.5% | 100% | 0.354167 |

| Original top5 miss | First relevant rank | Target-overlapping chunks | First relevant lines | Includes declaration line |
| --- | ---: | ---: | --- | --- |
| checkpoint-absence-zh | 30 | 5 | 267-273 | no |
| embedding-offline-zh | 7 | 9 | 114-117 | no |
| vector-permission-en | 7 | 13 | 210-215 | yes |
| search-stale-en | 8 | 26 | 368-371 | no |
| symbol-parse-zh | 6 | 15 | 52-58 | no |

All five missed targets have actual indexed chunks, including their declaration
line elsewhere. Their misses therefore do not demonstrate absent source coverage.
They demonstrate poor ranking under the original top5 function-overlap metric.
Four first-relevant fragments lack the declaration, but no causal benefit from
adding symbol context has been established. The broad target ranges still make
the metric optimistic: a matching import/declaration or tail fragment is not
proof that the result answers the question. Hit@100=100% is not a product pass
or a justification for returning100 fragments to the model.

Next engine-owner quality experiment should compare an explicitly versioned
symbol/path-context representation or reranker against this fixed baseline,
with a separately fixed holdout and unchanged original-source range/hash checks.
Do not silently reinterpret existing cache profiles or replace semantic retrieval
with keyword search. T owns that engine change; B supplies this reproducible
consumer evidence. Exact-symbol/get_symbols and broad natural-language retrieval
should remain separately scored, rather than feeding expected labels to queries.
No production implementation, dependency, worktree, public gate or paid call
changed. Overall B7 quality and installed acceptance remain open.

SHA-256 evidence:

- Runner: `4dfd79ef114bacd0e6ff2b1ad4f9a8ff2bfdaafc4fad67ee2797f763a9c341b5`.
- Full local report: `8f5da3af23841663f4680e2cb14076886e265ac35c67fef4d0e3e3d85b3e3dbe`.
- Original manifest: `2e92a1909dda1fc0b89743e2b6f7169a10d7058603a9b007e4e115d2a681e589`.

The report retains all100 candidate ranges/scores per query, original target
chunks, source/model/profile identities, actual package versions and shared-tree
dirty listing. It is not a clean-build or whole-repository quality claim.
