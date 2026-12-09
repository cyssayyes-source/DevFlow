# Active Time Boundary Consumer

Own tests/integration/test_active_time_boundaries.py only, no commit. Root owns
runtime activity/scheduler/models/tools/pause/failure/cancellation/finalization.
The ledger agent owns active_time.py + 0029. Read their current stable signatures
but do not edit either production set. B/C test paths remain untouched.

RunActiveTime(scheduler, monotonic_ns=callable) with configure(identity) before
any actual graph/model/tool history. RunActivityService(scheduler, ledger,
coordinator=actual, models=actual_gateway, tools=actual_tool_gateway) attaches the
shared owner via scheduler.activity. Arrange actual AgentRuntimeFixture.open_graph
so you construct this service after coordinator construction but before start.
Reuse actual dual SQLite/RunGraph/facade/SDK fixtures, no new business tables.

Cover meaningful boundary combinations with deterministic ns clock increments:
1. Claimed idle is zero; ordinary graph segments and inter-segment/retry boundary
   time remain active. Nested actual SDK 10 seconds plus 2 graph seconds must
   yield exactly 12, never SDK elapsed+graph duplicate or future backoff charge.
2. Real pause requested tail counts until RunPauseService confirmed with actual
   owners; paused idle and continue-only do not count. Actual next reservation
   resumes counting, and original pause receipt does not reopen.
3. Actual nested question checkpoint+drain and all original owners quiet closes
   interval; answered while paused does not resume; actual resume reopens. Do not
   infer closure from status or a fixture boolean.
4. Original same-owner cancellation reaches formal result with exact final
   clock and one closed interval; terminal receipt replay unchanged. A new empty
   timer cannot reset an open interval, configured mode without attached service
   must refuse dispatch, and legacy mode retains original behavior.
5. Exact cumulative bound refuses new graph/model/tool dispatch, preserving
   claim. This round does not implement automatic periodic flush or in-flight
   exhaustion stop, so do not assert those yet.

Focused tests only. Actual production results/drain must be used, but controllable
clock is intentional. Report first failures to root with precise facts. Do not
hide a failing owner check by replacing production callbacks with allowlists.
Run focused suite and provide elapsed/results, leave file uncommitted for root.
