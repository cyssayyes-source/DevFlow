# B92 Named Tool Model Consumption

This round consumes T's existing candidate input schemas through the locked
ChatOpenAI/ChatDeepSeek adapters. It adds no tool implementation, catalog
publication, availability policy or per-tool graph branch. T owns the local
index/parser/embedding engines under the updated tool-session-handoff.md;
B consumes ordinary ToolRefs and model results.

## Actual Boundary

The test imports schemas for write_file, edit_file, list_directory, glob_search,
grep_search, semantic_search, get_symbols, execute_shell, git_status, git_diff
and manage_process. FixedToolProjection and ToolRegistry validate the original
schema artifacts. The request uses create_langchain_provider with the explicit
langchain_models_v1 profile, the same Provider's GenericRequestMeter and an
HTTPX MockTransport. Neither model method nor projection implementation is
patched. HTTP remains entirely local; credentials are synthetic fixture values.

Each of the four Provider/mode combinations checks:

- All eleven projected schemas retain every input constraint except the two
  root metadata keys deliberately removed by the existing projector.
- Actual HTTP request bytes equal the original meter result, and its complete
  tools array equals the verified projections.
- A six-call response retains original names, call IDs, ToolRefs and nested
  arguments, including null before-images, arrays, booleans, Unicode and escapes.
- A reconstructed Provider sends the complete original group and six fixture
  result messages. DeepSeek retains its original reasoning and fragmented
  arguments; streaming raw SSE is compared byte for byte with stored evidence.
- The fixed catalog contains distinct original/current fixture ToolIds. A new
  exposure reuses the provider names for the other refs. The historical group
  keeps its original mapping, while the second five-call response uses the
  current mapping. No catalog identity/version is changed within the Run.
- Removing the original exposure refuses replay before any credential lookup
  or HTTP, even though all current provider names still exist.
- Each used or unsent Provider closes its original supplied transport once;
  each streaming response is closed.

The fifth test covers five invalid later calls for each provider: malformed
nested before-image hash, excessive semantic top_k, unsupported symbol kind,
extra command permission field and unsupported managed-process operation.
A valid earlier call is not partially adopted: the result fails, no complete
output/continuation is produced, and the original native response remains as
evidence. The test exercises JSON-schema constraints, not every tool's additional
cross-field, filesystem, executable or resource-ownership validation.

## Verification

Final command, using the repository virtual environment:

```powershell
.venv/Scripts/python.exe -m unittest tests.models.test_named_tool_consumption -v
```

Five tests passed in 104.724s without skips. Module compilation and scoped
whitespace checks also passed. No production module changed, so existing
SDK/Gateway/graph matrices were not repeated. No independent review is claimed.

Initial test construction failures are retained here: invalid fixture ToolId
prefix (2.870s), changing the Run catalog during replay (14.449s), and placing
two versions of one ToolId in a catalog (3.432s) were correctly refused. The
fixture now uses distinct IDs in one fixed catalog. An intermediate four-test
run had three passes and one failure in 74.799s: its DeepSeek streaming assertion
compared the reduced empty content string to nonstream null. The final assertion
checks the stored continuation, original native calls/reasoning and raw SSE.
No production contract or behavior was changed to accommodate these fixtures.

## Limits And Handoff

Only input schemas are T production components here. Definitions, effect and
permission metadata, output schemas and tool-result messages are explicit
fixtures; none supplies authorization or executes a tool. No index engine,
subprocess, file write, managed resource or remote server is started. There is
no A transaction, durable business receipt, physical tool evidence, hosted
capacity calibration, paid model request or public capability in this test.

A must still publish exact immutable definitions and profiles, provide generic
Gateway/progress composition and preserve execution/approval/resource gates.
T/A/C's separate new-tool acceptance remains required. Combined graph business
retry receipts, completion continuation, old-history recovery, machine
validation, G3 and B6 remain open. Bug repairs remain with the dedicated chat.
This routine evidence is recorded locally without a cross-chat broadcast.
