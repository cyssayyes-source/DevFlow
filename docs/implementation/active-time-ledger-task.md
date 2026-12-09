# Active Time Ledger Core

Implement A-owned runtime/active_time.py, backend/migrations/0029_active_time.sql,
tests/runtime/test_active_time.py, docs/implementation/active-time-status.md only.
No commit. Root integrates scheduler/model/tool/pause/termination after your stable
API. Do not edit B/C or other runtime files. Read existing budget_accounts and
UnstartedRunRecovery before coding. This is internal infrastructure, not public
control or a new scheduler. No periodic task in this core increment.

Use one cumulative monotonic time source per Run. Initial enrollment only permits
an actually claimed current GraphIdentity/worker, zero execution history and all
zero existing budget consumption/reservation. Preserve fixed limits. Original
mode/interval history never gets replaced by a new owner; do not derive duration
from UTC or reuse a monotonic origin after reconstruction. Open interval with
lost original in-memory owner explicitly rejects, preserving durable totals;
closed intervals can be read and later resumed without resetting consumption.

Suggested fixed API (report any required change before integrating):
RunActiveTime(scheduler, *, monotonic_ns=time.monotonic_ns).
configure(identity) -> None: explicit initial enrollment, idempotent only same
mode/zero initial facts; constructor alone does not start or configure a Run.
managed(tx, identity) -> bool.
begin(tx, identity) -> None: current identity/claim and configured mode; open if
closed and reuse same live interval if already open, using the first actual
reservation transaction. No new interval on idempotent operation replay.
checkpoint(tx, identity) -> dict: persist only uncharged elapsed delta and return
bounded original identity/mode/interval/version/total/limit facts. Exact integer
nanosecond high waters, existing budget_accounts.active_seconds stays the public
seconds projection. No double count on retry/rollback/same timestamp.
close(tx, identity, *, reason: str, evidence: dict) -> dict: call only after root's
actual quiescence/terminal proof, persist final delta+closed reason/evidence in
same UoW. Accept only explicit bounded reasons pause/human/terminal. Does not
stop tools/models/graph itself or infer quiescence from a Run status string.
snapshot(tx, identity) -> dict: no mutation, durable facts suitable for trusted
failure intent. require_available(tx, identity) -> None rejects when cumulative
time reaches fixed limit, does not grant execution authorization.

All begin/checkpoint/close changes occur in supplied SqliteUnitOfWork. Account
delta, interval high water and closure commit together. In-memory anchors must
not advance in a way that loses elapsed after rollback. Reuse exact interval ID
on failed begin only when safe; never trust caller elapsed or UTC. Strict exact
integer clock values, backward readings, owner/epoch mismatch, overflow and
clock loss fail without partial writes. Completed intervals/evidence retained.
Use no opaque catch-and-pass or relax typing. A configured mode must not mix
with legacy model elapsed/backoff; root's hooks will enforce this before release.

Tests use actual SqliteDatabase/Run fixture with controllable monotonic ns:
claim idle not billed, first begin and overlapping begin, tick/close/resume,
nested interval charged once, rollback of tick/begin/close, duplicate checkpoint,
immutable fixed limit, legacy nonzero/graph/model/tool history rejection,
new owner cannot reset open time, fresh owner can read closed total, clock
rollback and bool/float counters reject, exact limit refusal, persisted history
immutable. Run focused tests and strict normal imports. Report API and checks.

Recovery integration note: configure-only is not actual execution, so do not
prevent ec17d0d's zero-history takeover merely because the mode was selected.
Keep per-Run mode/limit fixed, but bind execution epoch/worker to actual intervals.
A configured zero-total Run with no interval may begin using its newly CAS-bound
current identity after legitimate UnstartedRunRecovery. Do not allow any old
open/closed interval to cross epochs without a separate verified migration.
Root will add active_time_intervals to the recovery execution-history guard.
