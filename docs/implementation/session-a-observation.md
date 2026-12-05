# Run observation composition

The desktop entrypoint now advertises `run.observe` after actual reconciliation.
It composes `ObservationApi(RunQueries(database))` on the same authenticated
loopback `DesktopHttpServer` and private-pipe `DesktopSession`. It grants no Run
creation, control, model request or direct tool execution capability.

Supported frozen-v2 read operations:

- GET `/api/v2/runs/{id}`: one consistent read snapshot, bounded tools/changes pages,
  current wait/input/message/budget projections.
- GET `/api/v2/runs/{id}/inputs`: ordered input facts.
- GET `/api/v2/runs/{id}/events`: continuous durable event IDs and bounded SSE frames;
  heartbeats have no ID. Missing/expired history requires snapshot recovery.
- GET `/api/v2/sessions/{id}/messages`: stable message ordering and bounded pages.

All requests use the original main-process bearer binding; authentication and
Origin checks precede business reads. Errors use frozen API error bodies rather
than desktop lifecycle error bodies. Snapshot cursors bind collection, Run,
version and event sequence, expire after changes or instance restart, and never
authorize a different Run. Change summaries contain real set status and complete
file counts. No raw file images, manifests or evidence IDs are exposed through
the change summary. Validation summaries remain empty pending that ledger.

Desktop consumers may enable observation only after negotiated capability and
real readiness. Readiness never authorizes a command; `run.control` is absent.
The application currently has no public Run creation endpoint. Existing runs
from the same application data directory remain observable after restart,
including recovery-required records. Cancellation remains the lifecycle shutdown
path until the separately reviewed command capability is assembled.

Verification: actual CPython entrypoint negotiates the capability and checks
authenticated frozen 404 and unauthenticated 401 before normal safe shutdown.
Existing real HTTP/SSE and query suites cover snapshots and event replay; C must
still run the installed desktop consumer before claiming the product workflow.
