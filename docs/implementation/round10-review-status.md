# Round 10 Consumer Review

Owner: `/root/round10_review`. Read-only review; no production/test edits or commit.

Root follow-up: all four reproduced findings are fixed. Never-started cancellation
disposes received entries and publishes input.not_applied atomically; started Runs
retain unresolved input. Snapshot input/messages use count-and-byte bounded pages;
invalid/foreign message cursors return422 and absent Session404. Parsed Run routes
retain frozen v2 error envelopes for early Origin/body/header failures. Invalid
request uses the declared v2 422 response. Query/HTTP/catalog/lifecycle35 pass;
combined HITL/storage/scheduler64 pass, with later receipt/batch fixes independently
covered by40 HITL tests. Owner-v2 committed fd24c9a.

## Findings Requiring Fix

1. **P2: queued cancellation leaves received inputs undisposed and breaks the
   terminal snapshot.** `runtime/desktop_runtime.py:_cancel_intents` predates the
   input ledger and still directly marks never-started Runs cancelled. Reproduced
   with real RunService.create -> InputService.guidance -> DesktopLifecycle.
   _cancel_intents: stored facts are `run cancelled input received`; calling
   RunQueries.snapshot raises `ContractError Terminal Run retains an undisposed
   input`. This affects normal managed shutdown and owner-pipe loss followed by
   restart/observation. In the same terminal transaction, dispose each pending
   input as not_applied with its real cancellation reason and any required event;
   retain the accepted message/receipt and do not advance applied_input_seq.

2. **P2: supported large input history makes the default snapshot unreadable.**
   `runtime/queries.py:snapshot` bounds each collection only by count; it returns
   the full input body and full corresponding message body. `api/observation.py`
   serializes everything then rejects above 4 MiB. Reproduced using real
   RuntimeFixture/RunService/InputService with supported `max_pending_bytes=16777216`:
   accept 34 guidance entries containing 16000 U+1F600 characters each, then call
   `ObservationApi.response(ObservationRequest('getRun', run_id, {}))`.
   Result: `QueryError PAYLOAD_TOO_LARGE`; an explicit `limit=10` returns 1226082
   bytes. All individual commands fit the actual 65536-byte input bound. The
   same history is reachable with the default backlog limit by applying batches
   before receiving further inputs. C RunStore requests getRun with its default
   limit, retries the same request, then blocks; there is no automatic smaller
   page retry. Ensure count-and-byte bounded pages with accurate continuation
   cursors (or trusted same-version content references) so a legal persisted Run
   always has a readable default snapshot. Do not simply raise the transport cap.

3. **P2: a malformed/foreign message cursor returns an internal server failure.**
   `runtime/queries.py:messages` lets MessageRepository's MessageConflict escape;
   `api/server.py:_error_code` maps it to INTERNAL_ERROR. Actual socket request
   `GET /sessions/<existing-session>/messages?cursor=absent` returns 500 with
   error.code=INTERNAL_ERROR. This is an invalid client cursor, not a backend
   failure; translate it to a declared bounded 4xx API error and add the HTTP
   regression. `GET /sessions/absent/messages` currently returns an empty 200
   page; decide that resource behavior explicitly while touching this boundary.

4. **P2: early Run-route HTTP rejections use the wrong error contract.**
   `_request` only tags authentication exceptions as observation errors.
   Actual `GET /runs/<existing-run>` plus an Origin header returns
   `403 {'error_code':'ORIGIN_FORBIDDEN','protocol_version':1}`.
   The frozen v2 route requires ErrorResponse (`request_id`, `error`). Other
   pre-dispatch framing/body rejections similarly have no route-aware tag after
   the target is already parsed. Preserve the rejection/status, but select the
   v2 error body for recognized observation paths. C strict codec otherwise
   diagnoses the backend protocol instead of the original request failure.

## Verification

`python -m unittest tests.runtime.test_queries tests.api.test_observation
tests.api.test_owner contracts.tests.test_desktop_v2 -q`: **21 passed**, no skips.
Additional real SQLite and socket reproducers above confirmed each finding.
No newly identified owner-watch safety defect: fixed fd3 validation, alias
rejection, noninheritability, EOF/data/error fencing, v2 HMAC separation and
conservative started-Run retirement match the reviewed scope. Full process tests
were already run by owner_watch (53); this review reran its 7 boundary tests and
3 contract tests as part of the 21 above.

Current missing run.observe/bootstrap composition, write/validation projections
and broader recovery use cases are known staged integration, not review findings.

One ad hoc socket fixture's unittest cleanup was invoked outside its async runner
and retained `C:/Users/24586/AppData/Local/Temp/tmp2us0szcc` after the test process
exited. Directory contents were verified as generated `.backend.lock` and
`business.sqlite3` only. Automatic approval review rejected the explicit verified
recursive cleanup with `blocked by policy`; no alternate deletion was attempted.
