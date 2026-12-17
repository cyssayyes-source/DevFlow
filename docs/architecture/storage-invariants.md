# Tool and approval storage invariants

This reference records the constraints enforced by the current SQLite schema and
the repository adapters. Migration files remain authoritative when the schema
changes.

## Transaction ownership

Application and runtime services open the unit of work and decide when to commit.
Repositories in `backend/src/devflow/infrastructure/sqlite/repositories/` execute
queries and writes on the supplied reader or unit of work. They do not commit.
Operations that update a decision, its resume intent, a tool result, and its Run
event must keep those writes in the same caller-owned transaction.

## Approval waits

`human_proposals` binds a request to one Run, execution epoch, tool call, review,
and Run-owned raw artifacts. The proposal is immutable and retained. An
`approvals` row must match that proposal. A partial unique index allows at most
one unsettled approval per Run, while migration `0013_human_inputs.sql` prevents
an approval and a question from occupying the same Run wait slot.

The approval state trigger allows these transitions:

| Current state | Allowed next states |
| --- | --- |
| `preparing` | `pending`, `invalidated`, `expired` |
| `pending` | `approved`, `denied`, `invalidated`, `expired` |
| `approved` | `invalidated`, `expired` |

Every state change advances the version. A recorded decision cannot be changed or
reopened. The wait binding, entry evidence, and first confirmed wait position are
also immutable once recorded.

Each approval has at most one `human_resume_intents` row. An intent retains its
target and payload and moves from `pending` to `dispatched` to `settled`. A
dispatched intent names its graph segment. Patch and process authorization rows
bind the consumed approval revision and intent, so an approval decision alone
does not reserve execution.

## Tool calls and mapped tool groups

`tool_calls` binds one request hash, execution identity, tool version, input
revision, and Run-owned artifacts. Its status is one of `planned`, `started`,
`succeeded`, `failed`, `cancelled`, `denied`, or `unknown`. A planned or started
call has no finish time. A terminal call has a result. Adoption is permitted only
for a successful result. At most one call per Run may be `started` or `unknown`.

Role tool groups and their ordered mappings are immutable. The mapping trigger
checks that each call, ordinal, provider ID, and provider name match the original
group document. A closure binds to that original mapping and may only be recorded
while the call is unreserved. Its reason is `denied` or `superseded`. A tool group
result is unique per group, belongs to the same Run, and is immutable.

## Repository ownership

| Data | Repository |
| --- | --- |
| Proposals, approval decisions, authorization evidence | `approvals.py` |
| Shared approval and question entry evidence and resume intents | `human_waits.py` |
| Tool call receipts, closures, group results, artifact metadata | `tools.py` |
| Original role group documents and call mappings | `role_candidates.py` |
| Patch change sets and file evidence | `patches.py` |
| Process plans and results | `processes.py` |
| Run version and execution policy facts | `runs.py` |

The database invariants are defined in migrations `0012_human_wait.sql`,
`0013_human_inputs.sql`, `0035_tool_observation.sql`, `0037_model_attempt_limits.sql`,
and `0040_compactor_preparation.sql`. The application rules for consumed denial
and tool result adoption are in `application/tool_execution/settle.py`.

Focused behavior coverage includes `tests/unit/application/test_tool_execution.py`,
`tests/runtime/test_human.py`, `tests/runtime/test_tool_cycle.py`,
`tests/runtime/test_tool_progress.py`, and
`tests/integration/test_mapped_tool_cycle.py`.

## Runs and workspace claims

`runs` is the durable execution identity and state head. Its identity fields are
immutable, its version and execution counters cannot decrease, and a terminal
status cannot be reopened. A terminal status must have `finished_at`, while a
nonterminal status must not. A session can own only one nonterminal Run.
`run_configurations` is immutable and retained after creation.

`workspace_claims` permits one active Run per workspace and binds the Run to the
same workspace ID. Run state, event rows, and command receipts are written by a
caller-owned unit of work so a state transition and its audit evidence remain
atomic.

The main adapters are `runs.py`, `run_creation.py`, `run_control.py`,
`run_cancellation.py`, `run_history.py`, and `run_intents.py`. The foundational
constraints are in migrations `0001_a0_business.sql`, `0007_run_configuration.sql`,
and `0008_graph_dispatch.sql`; later migrations add domain-specific facts.

## Workspace protection

The authenticated checkpoint list accepts a single optional `run_id` query.
`POST /api/v2/workspaces/{workspace_id}/checkpoints/cleanup` applies the configured
retention policy. Supply `{"root_identity":"<registered identity>"}` and an
`Idempotency-Key`. A busy workspace returns 409. Reusing a completed key returns
the recorded outcome without pruning again. Use a fresh key to retry a failed operation.

Migration `0057_workspace_cleanup.sql` records the cleanup in `protection_cleanups`
and queues retired Git checkpoint IDs in `protection_pending_refs` in the same
transaction that retires the tasks. Only successful cleanup clears that workspace's
queue. Snapshot collection uses the remaining references within that workspace.

`protection_repositories` stores one root identity and format version per
registered workspace. `protection_tasks` binds a Run to that repository.
Checkpoint ordinals are bounded to 0 through 99. Non-rollback checkpoints are
unique by Run, phase, and tool call. File-state identity is case-insensitive by
path and records content hash, size, file identity, and parent identity.

Rollback state is durable as `started`, `completed`, or `unknown`. A workspace
maintenance row excludes an active Run claim, and the claim trigger excludes
maintenance in progress. These are database guards in migration
`0054_workspace_protection.sql`; per-file safety and conflict reporting are
owned by `application/workspace_protection/service.py`.

The repository adapter is
`infrastructure/sqlite/repositories/workspace_protection.py`. Runtime coverage
includes `tests/storage/test_workspace_protection_repository.py`,
`tests/workspace/test_workspace_protection_store.py`, and
`tests/workspace/test_workspace_protection_scanner.py`.

## Memory

`memory_records` keeps immutable content revisions. Only the active revision may
transition to `superseded` or `revoked`, and each transition advances the
validity version. A later revision must follow the immediately previous
superseded revision in the same scope and kind. One active revision per memory
ID is enforced by a partial unique index. A tombstone prevents the memory ID
from being recreated after it is forgotten.

`memory_candidates` binds a proposal to a terminal Run event, final result
message, and workspace version. A workspace/run pair has at most one candidate
for the current policy version. Resolution moves a candidate to `accepted` or
`revoked`; resolved rows clear proposal content. Accepted candidates bind to a
memory revision. Selected source paths cannot be changed after insertion and
are removed on revocation or workspace forget. The FTS index is derived from
active records by triggers.

The schema is in migrations `0051_memory_records.sql`,
`0052_memory_candidates.sql`, and `0053_memory_candidate_files.sql`. Repository
adapters are `memory.py`, `memory_candidates.py`, and `workspace_memory.py`.
Focused tests live under `tests/memory/`.

## Skill sources

`skill_sources` stores explicit user or workspace roots. User scope has no
workspace ID, while workspace scope requires one. Registration includes the
root identity, enabled flag, and monotonically managed config version. A
Run-bound catalog is stored once per Run with an artifact identity and content
hash so a running task does not silently change catalogs when a source is edited
later. The SQLite primary key permits one catalog row per Run.

The tables are defined in migrations `0055_skill_sources.sql` and
`0056_run_skill_catalogs.sql`. Source registration is implemented by
`infrastructure/skills/source_store.py`, while Run catalog persistence uses
`infrastructure/sqlite/repositories/skill_catalogs.py`. API and runtime tests
cover source registration and catalog binding under `tests/skills/`,
`tests/api/test_skill_sources.py`, and `tests/storage/test_skill_source_store.py`.
