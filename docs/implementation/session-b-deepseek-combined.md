# B150: DeepSeek Streaming Combined Owner

Baseline0348b22; isolated checkout
`C:/Users/24586/.codex/worktrees/b150-deepseek-combined/DevFlow`.
Test: `tests.models.test_deepseek_combined_owner`.

This consumer uses the real compose_desktop_execution/AgentExecutionOwner,
registered backend owner and data-directory lease, frozen combined profile,
creation intent and Run credential slot, original RunDriver, model Gateway,
PatchJournal, ProcessJournal and Windows execution backend. The HTTP transport
and response contents are explicit offline fixtures. It is not an installed
Electron/native authorization test or a live DeepSeek call.

The fixture reuses A94's original combined catalog/setup/response content,
selects a new explicit DeepSeek binding, thinking=True and streaming=True,
and retains the actual attempt LangChain adapter. It transforms only the
offline response framing into DeepSeek SSE: reasoning, incremental planner
text, three independent tool-call indices with split arguments, terminal
tool_calls/stop, usage-only frame and [DONE]. No provider implementation is
reimplemented by the test.

## Actual Acceptance

- The original trusted configuration contains exact apply_patch/write_file/
  edit_file allowlists and the exact process binding. This task selects only
  read_file/apply_patch/execute_process.
- One planner and one actor request produce the original three-call group.
  Read succeeds before any write; the patch and process each require their own
  original approval. Before the first approval note.txt is unchanged; before
  process approval it contains the one adopted patch.
- Actual Windows process stdout is `after\r\n`. Its original recorded process
  tree is stopped, writers drained and environment disposed.
- All three calls are succeeded/adopted with unchanged original provider call
  IDs. The third logical model step is refused by the normal typed limit:
  failed/MODEL_LOOP_LIMIT_REACHED, one formal result and one finished event,
  no retained claim. There is no third HTTP request or model attempt.
- Both actual model attempts validate model-attempt.v1, preserve original
  retirement and complete streaming continuation (including private reasoning,
  terminal_seen/done_seen, no truncation/error). Both stream objects are closed
  and both original HTTP transports close exactly once.
- Accounting is two attempts/40tokens/zero reserved tokens. Original result
  reads and driver.wait replay do not change business bytes. Terminal release
  succeeds. Validation remains not_run; a process exit is not machine acceptance.

## Verification

```powershell
& D:/Desktop/python_learn/DevFlow/.venv/Scripts/python.exe -c 'import sys,unittest; sys.path[:0]=["backend/src","."]; unittest.main(module="tests.models.test_deepseek_combined_owner",verbosity=2)'
```

Final: **1 passed in139.860s, no skips**. `git diff --check` passed.

Initial42.734s run failed before sending: directly invoking A94's historical
test method asserted a one-entry patch allowlist, while the newly integrated
catalog correctly includes apply_patch/write_file/edit_file. The B consumer
now asserts the exact current three-entry allowlist and retains the original
three selected-tool/approval/terminal assertions. A's fixture file and all
production files are unchanged. Initial setup35.969s and final setup24.188s
emitted synchronous-loop warnings; this round does not fix or validate the
separate B-BUG-004 responsiveness issue. No timeout/capacity increase is used.

No paid request, real secret read, dependency installation, catalog publication
change, default profile change, frozen schema change or public activation.
This fills the DeepSeek thinking/streaming combined-tool Owner consumer gap;
full successful task evaluation, installed user flow and the overall B goal
remain unaccepted.
