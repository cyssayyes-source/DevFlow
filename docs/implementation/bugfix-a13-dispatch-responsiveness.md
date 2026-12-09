# A-BUG-013: Owned Request Measurement

Date: 2026-12-09. This is a bounded repair on the shared current worktree, based
on `b158353` when the request-measurement tests began. It does not reproduce the
original isolated A108 candidate. The reporter-owned intake is unchanged.

## Confirmed Defect

`_OwnedProvider.request()` called `check()` synchronously before entering its
Provider. That check validates the specification, immutable request, original
Provider/transport bindings and same-Provider input measurement. A slow pure
measurement therefore prevented the event loop from servicing cancellation,
deadline callbacks or any other work during that interval.

The new deterministic regression posts an event-loop callback from inside the
original measurement call and checks whether the callback can execute before
measurement returns. It preserves the actual measurement, original registered
source, pinned SDK adapter and offline physical request. Before the repair,
`test_request_measurement_allows_event_loop_callback_before_return` failed in
14.909s: the posted callback could not run, yielding `[False]` instead of
`[True]`. Its one-second wait is a controlled responsiveness probe, not a
reproduction or attribution of the original 10.015s/10.625s interval.

## Repair

The async request takes an independent canonical input snapshot and runs its
original full `check()` with `asyncio.to_thread`. The original Provider and
preloaded source bytes still supply the real projector and measurement. No
unchecked measurement cache, alternate Provider or external I/O is introduced.
The existing synchronous factory/check admission remains in place.

The Provider retains every pending check task. Request cancellation shields and
joins the worker, including repeated cancellation, before propagating cancellation;
an original worker exception remains observable. A cancelled request cannot
continue to credential resolution or HTTP sending. Once the worker succeeds,
the original caller input, specification and live Provider/transport binding are
checked again before the underlying Provider receives the frozen request.
This final binding/specification check is synchronous and does not repeat input
measurement. This change does not establish that every synchronous preparation
step in the Gateway or underlying Provider is responsive.

Closure fences new requests immediately and uses one retained close task. That
task joins every pending pure check before closing the Provider and the original
HTTP wrapper. Concurrent close callers share it; cancellation of a close caller
cannot abandon the worker or report completed closure early. The existing HTTP
wrapper still closes the original supplied transport exactly once, including
when no SDK client was opened.

No product deadline, retirement bound, live source/revocation check, authorization
or settlement policy changes. Generic, compactor and successor dispatch use the
same owned Provider implementation; the generic compactor gate stays closed.

## Verification

Commands use the existing `.venv/Scripts/python.exe` with
`PYTHONPATH=backend/src;.`. No real endpoint or user credential is accessed.

| Invocation | Result |
| --- | --- |
| `-m unittest tests.runtime.test_attempt_dispatch -v` | 9 passed in 71.073s, no skips. |
| `-m unittest tests.runtime.test_models_v2.GenericGatewayTests.test_cancelled_paired_measurement_retains_gateway_attempt_until_join -v` | 1 passed in 9.072s, no skips. |
| `-m unittest tests.runtime.test_compaction_dispatch tests.runtime.test_langchain_dispatch tests.runtime.test_models_v2 -v` | 22 passed in 217.627s, no skips. The suite was loaded before adding the preceding Gateway regression, which was run separately. |
| Original `CompactionAdoptionTests.test_actual_stopped_link_adopts_once_and_history_survives_owner_stop`, with `dispatch_timeout_seconds = 10` set in memory | 1 passed in 72.336s, no skips. No fixture file or product timeout was changed. |
| `-m mypy --no-incremental backend/src/devflow/runtime/model_dispatch.py` | Strict normal-import check passed for one module. |
| Scoped tracked and new-file whitespace checks | No whitespace errors. |

The attempt tests cover OpenAI nonstreaming and DeepSeek streaming through the
original adapter, responsiveness, repeated cancellation, two concurrent close
callers, cancellation of a close caller, original error preservation and request
or transport mutation during the worker wait. Their barriers delay the actual
pure measurement only; original credentials and HTTP remain untouched in all
negative cases. Cleanup releases each barrier and joins the actual task.

The added Gateway regression uses the real paired dispatch and actual reserved
attempt. While its measurement worker is held, cancelling the passive caller
leaves capture busy, original result and retirement reference absent, reserved
tokens held and the original transport open. After release and Gateway drain,
the original attempt records cancellation and local retirement, releases its
reservation and closes the original transport once. No output or physical
request is published. This proves the worker participates in existing Gateway
cleanup ownership; it does not simulate a physical storage failure.

The compactor positive retains its actual graph/source checks, original offline
send and once-only transport closure, and now also verifies that its event-loop
callback runs during measurement. Adapter regressions preserve pinned-package
refusal, source lineage, default compactor refusal, original transport capture
and legacy SDK selection. Gateway compatibility includes live tool revocation,
rejected adoption of mixed results/artifacts, original input retry/backoff,
conservative missing usage and retirement accounting.

## Acceptance Boundary

The original A108 10-second request failure is retained as unresolved evidence.
Prior current-worktree profiling did not reproduce that long interval, and the
new controlled callback/barrier tests cannot establish its root cause. A-BUG-013
must not be closed solely from these results. The original adoption consumer
passes on this candidate at its original 10-second dispatch bound, retaining its
exactly-one-send/credential/close and original link/history assertions. That is
one current-worktree pass, not a timing guarantee or reproduction of the former
isolated failure. Its 72.336s duration includes graph preparation and adoption;
it is not an individual request duration. The test was invoked without source
edits using:

```python
import unittest
from tests.runtime.test_compaction_adoption import CompactionAdoptionTests

CompactionAdoptionTests.dispatch_timeout_seconds = 10
suite = unittest.defaultTestLoader.loadTestsFromName(
    "test_actual_stopped_link_adopts_once_and_history_survives_owner_stop",
    CompactionAdoptionTests,
)
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
```

All commands finished. This round covers 33 distinct passing cases without
skips, with the failed pre-repair responsiveness probe retained above. This
request-measurement repair is uncommitted after the earlier user-requested
validation/SQLite commits; no other chat was messaged. Candidate source hashes:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_dispatch.py` | `2920A87431936F7A4B97C9C0E7756417742C39EC3A0B36991F32BE7E3047F65C` |
| `tests/runtime/test_attempt_dispatch.py` | `597A69BE1FABA7DC7F9DFC9191844EF94E684D6DFA3D85BBB0728662FD1FD14E` |
| `tests/runtime/test_compaction_dispatch.py` | `A18F1DAA10BBB630D13B14C30A5E5166F858C5B6914E8B2852C1BADFB0F42432` |
| `tests/runtime/test_models_v2.py` | `BF6B3FDEABCB7039534B6C748F4A9E32F70FD051EAFEDDDCB69EA822153C2146` |

## Follow-Up: Final Specification Check

Date: 2026-12-09. Continued inspection found that the preceding candidate still
ran complete specification validation on the event loop after joining the worker.
The new `test_request_specification_validation_keeps_event_loop_responsive`
posts a fresh callback from each real specification check. Against that candidate
it failed in 15.786s, recording `[True, False]`: the worker check permitted its
callback, but the repeated synchronous check blocked the next callback. The
controlled one-second callback probe does not reproduce the original ten-second
interval.

The correction separates full validation from the final live binding check.
Every request still validates its specification, adapter selection and original
measurement in its retained worker. Before starting it, the request retains the
original frozen specification, Provider and transport identities and transport
mode. After joining, it rejects replacement of any of those objects, then checks
the original request bytes, closed state and live Provider/transport bindings
against the original validated configuration. The specification is a frozen,
slotted object containing immutable bytes; its unchanged identity and unchanged
request bytes permit using that request's completed validation without executing
the full validator again on the event loop. No result is reused across requests,
and no source or authorization decision is cached.

This supersedes the preceding description of a final synchronous specification
validation. Synchronous factory/Gateway admission and underlying Provider
preparation remain outside this bounded responsiveness claim. Product timeouts,
credential resolution, live Gateway authorization and retirement ownership are
unchanged.

Verification for this correction:

| Invocation | Result |
| --- | --- |
| `-m unittest tests.runtime.test_attempt_dispatch -v` | 10 passed in 77.477s, no skips. Includes the new callback regression, specification substitution during the worker wait, measurement, cancellation and original adapter sends. |
| Expanded mutation test, compactor original-send test, `tests.runtime.test_langchain_dispatch`, paired Gateway actual-send test and retained-measurement cancellation test | 9 passed in 117.187s, no skips. Covers the added Provider replacement/profile mutation cases, original transport ownership, legacy selection and live Gateway cleanup. |
| `-m mypy --no-incremental backend/src/devflow/runtime/model_dispatch.py` | Strict normal-import check passed for one module. |
| Scoped whitespace checks | Passed. |

The mutation regression additionally checks replacement with a distinct Provider
object sharing the original transport/binding and a change to the original
Provider's profile while the worker is held. Each negative case requires refusal
before any credential resolution or HTTP request. The nine-case invocation used
these exact unittest selectors:

```text
tests.runtime.test_attempt_dispatch.AttemptDispatchTests.test_request_and_transport_mutation_during_measurement_refuse_before_send
tests.runtime.test_compaction_dispatch.CompactionDispatchTests.test_explicit_original_send_uses_owned_attempt_provider_and_default_stays_closed
tests.runtime.test_langchain_dispatch
tests.runtime.test_models_v2.GenericGatewayTests.test_actual_paired_dispatch_sdk_transport_and_registered_spec
tests.runtime.test_models_v2.GenericGatewayTests.test_cancelled_paired_measurement_retains_gateway_attempt_until_join
```

The two successful invocations cover 18 distinct cases (the expanded mutation
case is repeated), without skips. All commands completed, no commit was made and
no other chat was messaged. The earlier original adoption pass remains historical
evidence; it was not rerun for this narrow final-check correction. The original
A108 timing root cause remains unconfirmed, so A-BUG-013 is still open beyond
the two reproduced responsiveness defects. Updated source hashes supersede only
the corresponding rows above; the other two test files did not change:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/model_dispatch.py` | `12D04AA74016F75CA6FB35BC23F468FE130A0EB6044595FDF5A5331F65984D76` |
| `tests/runtime/test_attempt_dispatch.py` | `7009EE21988D0893470E65386E21F09CBB33016B7AD2F8524FE513C83DECC1E6` |

## Follow-Up: Original Reason After Late Cleanup

Date: 2026-12-09. Continued verification of the retained measurement worker
reproduced a separate Gateway defect: `_late_cleanup()` always passed
`cancelled=True, timed_out=False` to result extraction. If a request timed out
and cleanup exceeded the retirement wait, eventual cleanup changed its original
timeout into a user cancellation. An exceptional request with slow closure could
also be mislabeled as cancellation.

The new real paired-dispatch regression holds the original pure measurement
behind a thread barrier. It keeps both existing bounds unchanged: the registered
request timeout is five seconds and the Gateway retirement wait is five seconds.
After both waits, the original caller receives `MODEL_RETIREMENT_UNVERIFIED`.
Capture remains busy, drain refuses retirement, the original attempt has no
result or retirement reference, reserved tokens stay held, and a second request
is refused as unsettled. No credential resolution, output publication or HTTP
request occurs. The test's twenty-second barrier-release safeguard and
fifteen-second observer wait do not change either product timeout.

After the barrier is released, original request/close tasks join and the transport
closes once. Against the preceding production code, the regression failed in
18.781s: the persisted tuple was
`('unknown', 'MODEL_CANCELLED', 'cancelled', 'MODEL_CANCELLED')` rather than
`('unknown', 'MODEL_TIMEOUT', 'unknown', 'MODEL_TIMEOUT')`. The SQL attempt had
remained unknown, but its original cause and result status had been changed.
This is a controlled slow-measurement reproduction of incorrect late-result
classification, not a reproduction of the original A108 synchronous interval.

The fix passes the original `was_cancelled` and `timed_out` facts from `_execute`
to its retained late-cleanup task. Both timely and late result extraction now
use the same original cause. Unknown attempts remain unknown; late cleanup still
cannot adopt a result or authorize retry. Retirement still requires actual
request/Provider cleanup, and usage verification and conservative accounting
are unchanged. There is no new timeout, cache, replacement attempt or synthetic
retirement evidence.

Verification:

| Invocation | Result |
| --- | --- |
| New paired-dispatch timeout case plus three legacy late-cleanup cause cases | 4 passed in 25.818s, no skips. |
| `-m unittest tests.runtime.test_models tests.runtime.test_models_v2 -v` | 51 passed in 182.118s, no skips. Includes the four cases above. |
| `-m mypy --no-incremental backend/src/devflow/runtime/models.py` | Strict normal-import check passed for one module. |
| Scoped whitespace check | Passed. |

Exact new regression selectors:

```text
tests.runtime.test_models_v2.GenericGatewayTests.test_timed_out_measurement_retains_original_reason_after_late_cleanup
tests.runtime.test_models.ModelGatewayTests.test_late_timeout_keeps_original_reason_and_partial_usage
tests.runtime.test_models.ModelGatewayTests.test_late_request_failure_is_not_classified_as_cancellation
tests.runtime.test_models.ModelGatewayTests.test_late_cancellation_keeps_original_reason_and_partial_usage
```

The three legacy cases use the existing Provider fixture and delay its actual
close completion. They cover timeout, request exception and genuine passive
caller cancellation. They retain the original fixture's partial usage of 22
tokens for timeout/cancellation, and its conservative 150-token bound for an
exception with unknown usage. All require exactly one original retirement,
release only after closure, no accepted result and no late retry receipt. These
are offline fixture usage facts, not external billing measurements.

The full two-module run covers 51 distinct cases, including ordinary retry and
backoff, real paired SDK sending, live tool revocation, stale/mixed result
refusal, idempotent reuse, partial usage, failed closure and settlement SQL
fault propagation after the passive caller or original runner has returned.
Late cleanup still does not reopen unknown attempts. This round does not change
the existing request-responsiveness source or repeat the adoption acceptance.
The original A108 ten-second synchronous interval remains unattributed and
A-BUG-013 stays open beyond the bounded repairs recorded here.

All commands finished. This correction remains uncommitted, the reporter-owned
intake is unchanged and no other chat was messaged. Current source hashes (the
new `test_models_v2.py` hash supersedes its earlier row above):

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/models.py` | `5BF024F7067B7E081492F2D8B3D746A1A7686354B03978D8D33CE91432C3397F` |
| `tests/runtime/test_models.py` | `EF990E657D2B8CAE7EC3E5BDBDAD86949AF5274EEAB2528BF1444131B6223F7D` |
| `tests/runtime/test_models_v2.py` | `A50BD21C100FB8887D90C56F3FA5597A70C4B79FBC252570161824A8F37D9542` |

## Follow-Up: Failed Unknown-State Write

Date: 2026-12-09. Continued retained-worker verification reproduced a separate
Gateway ownership loss when SQLite refused the initial unknown marker. Late
cleanup is now registered before that write, storage errors fault health and
the marker is retried after original request/Provider completion. A persistent
failure keeps the full reservation and produces no retirement or usage evidence.
A separate legacy-role exception before Provider closure was also corrected.

See [cleanup ownership evidence](bugfix-model-cleanup-ownership.md) for failed
history, actual paired-dispatch worker acceptance, the persistent-fault negative
case and current source hashes. The Gateway modules passed 56 cases in 221.569s;
the additional persistent-fault case gives 57 distinct passing cases without
skips. Strict nonincremental mypy for `models.py` passed. Product waits and
retirement/accounting rules are unchanged. This correction is uncommitted; the
intake is unchanged and no other chat was messaged. The original A108 timing
root cause remains unconfirmed, so A-BUG-013 remains open beyond these repairs.
