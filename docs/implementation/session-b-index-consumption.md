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
