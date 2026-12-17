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
