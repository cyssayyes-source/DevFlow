# B152: Parser Task Through Normal Desktop HTTP

Baseline:5c87c15. Isolated checkout:
`C:/Users/24586/.codex/worktrees/b152-parser-desktop/DevFlow`.
Consumer: `tests.models.test_parser_desktop_success`.

## Boundary

The test starts actual run_desktop(logical_tools_agent=True), the original
authenticated HTTP socket, combined catalog3, dynamic profiles.v3 registry,
local-index management, GenerationService, AgentExecutionOwner/RunDriver and
original Windows workspace/Gateway. The listening-pipe write is captured by
the fixture and model HTTP uses a trusted offline OpenAI transport. It is not
an installed Electron, native UI, OS-process startup or live model quality test.

No tool catalog/profile/source/claim or role request is inserted by the test.
It registers a provider through HTTP, creates Workspace/Session, prepares and
confirms the original send request, then observes the original retained driver.
The existing logical limit is five steps. Explicit fixed actor response selects
native.parse_symbols@2 under devflow_native_agent and its original call ID.
The normal build_index/semantic_search definitions may be in the selected
catalog, but semantic settings remain disabled/model-not-ready throughout.

Actual Tree-sitter is observed only to assert its call has already reached the
original started state. Its implementation runs unmodified. Embedding
construction and index-build preparation are failure sentinels; neither is
needed for parser work. The source invoice.py remains byte-identical. Its
complete symbol result/hash becomes the next actual LangChain request's
registered function-call result, not an invented assistant summary.

The final actor/evaluator/reporter responses select the actual registered
candidate. Acceptance checks five completed/retired attempts,100tokens,
zero reserved tokens, one succeeded/adopted parser call, one formal result and
finished event, no claim and no index snapshot/manifest artifacts. Result text
and hash are checked. Semantic validation remains not_run.

Duplicate confirm must return the original GENERATION_ALREADY_RECEIVED
refusal; resolve/wait/result/status reads must preserve business bytes with
no additional parser or model request. The authenticated shutdown request
must obtain safe_to_exit evidence and finish the original bootstrap before
both data-directory and checkpoint-store leases can be reacquired.

## Verification

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.models.test_parser_desktop_success",verbosity=2)'
```

The1800s full-task observation bound matches the existing logical success
consumer. HTTP, model and runtime production timeouts are unchanged. No
paid call, credential file read, dependency installation, semantic model
download, frozen contract or public capability modification is involved.

Initial run:693.751s, one error after formal success, on the test's invalid
ToolRef.owner_id assertion. ToolRef has no such field. The consumer now checks
the complete reference against the original frozen profile and separately
checks its catalog_id, without changing any production contract. Inspection
also corrected the test's final run_desktop result assertion from process
exit code0 to its documented None return. The initial run never reached that
later assertion; bootstrap cleanup still completed. A further static review
corrected duplicate confirm from an assumed200 replay to the existing409
refusal plus the explicit resolve endpoint.

Second run:631.007s, one failure at duplicate confirm. Its already-loaded test
still expected200, while the actual API correctly returned409 with
GENERATION_ALREADY_RECEIVED. Original parser/reference/continuation/report
assertions before that point passed. The final file uses409 plus resolve;
production behavior is unchanged and all original cleanup finished.

Final run:1 passed in594.707s/no skips. All parser/history/result assertions,
duplicate-confirm refusal and resolve, byte-unchanged business replay,
authenticated safe shutdown, completed bootstrap, both lease reacquisitions
and all five original HTTP closes passed. No production files changed.

Initial synchronous warnings include reporter preparation105.968s and final
lifecycle37.437s/37.094s. These remain B-BUG-004 evidence, not a performance
fix. The final test only raises asyncio's warning threshold to10s to avoid
dumping subsecond diagnostics; debugging and runtime limits are unchanged.

B7 semantic retrieval quality, actual enabled-index product tasks, installed
UI, fault/recovery matrix and G3 acceptance remain separate. A111 compaction
fallback is now stable7182f6d; its explicit graph route is a separate next round.
