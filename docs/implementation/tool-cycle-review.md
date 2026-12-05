# Tool Cycle Independent Review

Date: 2026-12-06. Scope: migration0020, ToolCycleService, ToolCallVerifier and
their actual0018/HumanWait/Gateway composition. No production or test files were
edited by this review.

## Reproduced And Corrected During Review

P2: expiration of one member did not close the remaining unreserved group.
The original `_close_record` required each individual call to have an invalidated
approval when its source was still current. B's ToolCycle calls
`close_tool_group` for the whole original group after one stale disposition.

The reproduction used `MappedPatchTests` with the actual OpenAI SDK MockTransport
returning two native calls: first one.txt, then two.txt. The production role
service registered both original mappings. `HumanWaitService.stage_approval`
received an expiry30 seconds after the test's scheduler time for the first call.
The graph reached the real nested interrupt; the scheduler clock advanced31
seconds, then `reconcile_control` and the original `pending_intent` were consumed
through `GraphCoordinator.resume`. Continuing ToolCycle raised
`TOOL_GROUP_STILL_CURRENT`: first call was cancelled with a superseded closure,
second call had no row or closure, and Run became recovering. No files were
written. The full temporary probe passed its reproduction assertions in24.115s.

Root changed the lookup to verify the latest invalidated approval of any member
bound to this exact original group. An independent revalidation passed: both
mapped calls closed, the graph returned needs_sync, and Run remained running.
The new production regression covers that outcome as well.

## Second Finding Corrected During Review

P2: a closed mapped call still passes the Gateway's transaction authority check.
`ToolCallVerifier.__call__` checks original mapping and current source, but never
checks `tool_group_closures`. After the real two-call expiry sequence above, the
second mapping has a durable superseded closure but no tool_calls row. Its source
is still current. Preparing that mapping, invoking the actual verifier in a UoW,
and calling `gateway.plan(prepared)` succeed. A new row appears with
`status='planned', reservation_id=NULL` despite the immutable not_executed fact.
The independent temporary probe completed in29.200s.

The reproduction did not execute the second patch: it had no approval. The
defect nevertheless permits new execution ledger facts after group closure;
a read-only sibling would not have that approval barrier. The facade's `_result`
check is insufficient for a prepared-call race: the durable closure must be
rechecked in the Gateway transaction before planning/reservation. Any correction
must preserve settlement of already committed physical work and keep caught
adoption denials from poisoning the UoW.

Root added the transactional `TOOL_CALL_CLOSED` guard and migration triggers
rejecting a new call row or a restart of a closed call. Independent revalidation
repeated the real two-call expiry flow, then checked both verifier phases,
`gateway.plan` and `gateway.execute` against the closed unplanned second mapping.
All four rejected with `TOOL_CALL_CLOSED`; each caught verifier denial still
allowed a healthy UoW commit. No second call row appeared, both closures remained,
and Run remained running. One temporary test passed in26.112s. No remaining
confirmed defect was identified in this review's bounded scope.

## Additional Verified Boundary

A real nested approved patch was stopped at `execute_one_tool`, then actual
`InputService.guidance` arrived before the next advance. Against the latest root
stale-result fix, the next segment settled normally, Run remained running, the
planned call was cancelled without reservation, and one.txt remained original.
This temporary independent probe passed in29.739s. It does not establish full
input application or A6 epoch recovery.

## Review Limits

The root composition and role requirements remain explicit fixture boundaries.
Actual SDK response adoption,0018 mapping, both SQLite stores, HumanWait receipt
confirmation, tool reservation and Windows file journal are production components.
No live model request was made. Process pre-plan preparation cleanup is reviewed
separately by the process owner. Complete continuation-source authorization and
the public AgentRuntime/Run control assembly are outside this unit.
