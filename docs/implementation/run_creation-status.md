# Run creation subagent status

Completed, uncommitted, for parent integration only:
backend/migrations/0007_run_configuration.sql,
backend/src/devflow/runtime/runs.py, tests/runtime/test_runs.py.
Tables: immutable run_configurations (graph/state, exact provider version,
model/profile, execution mode/policy/catalog snapshot/hash, budget/deadline, root),
run_inputs (trigger message, source IDs, canonical input snapshot/hash), and
run_source_messages (retained actual source references). Existing runs is not
rebuilt; bare A0 rows remain without executable configuration and fail closed.
Root scheduler should read run_configurations joined with runs. No claim/epoch
or mutable runtime columns are added here. Public get reads optional later Run
control/result columns when present; waiting/terminal states lacking those facts
must fail validation rather than fabricate values.

Interface: RunService(database, metadata, observe_root=...). prepare(session_id,
request, binding=ProviderBinding, catalog=ToolCatalogSnapshot, graph_version=...,
state_schema_version=..., capabilities=frozenset(...), permission_preset='ask')
returns issuer-bound immutable PreparedRun. create(session_id, request,
idempotency_key=..., prepared=...) returns frozen v2 Run; replay accepts
prepared=None and returns original receipt before current config checks.
get(run_id), configuration(run_id), input_snapshot(run_id) are committed reads.
Only validated enabled read_only definitions in controlled_local are accepted.
No filesystem callback in creation transaction; real provider/head/tool/artifact
rows rechecked there. A6 result pointer remains root-owned; assistant source
eligibility requires that actual pointer, not just a run_result label.

Additional integration exports: run_projection(row, configuration), PreparedRun,
and RunCreationError.code. Parent scheduler can read graph_version,
state_schema_version and deadline_at directly from run_configurations. Immutable
configuration and initial input JSON are detached from caller mutation and each
bounded to 8 MiB. Requested deadline_seconds becomes an absolute UTC deadline;
values outside datetime range are rejected. Configuration stores the exact
provider config/version, root identity, catalog and tool availability revisions.

Current supported policy is an internal read-only ask snapshot, not the public
three-preset permissions API. No scheduler, bootstrap, Gateway reservation or
write authorization readiness is implied. Source messages from input entries
fail closed until A5 provides its real ledger. Assistant history requires the
actual A6 result_message_id pointer on a terminal Run; without that column it
also fails closed. Initial user trigger messages and unsourced Session user
messages are eligible when complete/current and from the same Session.

2026-12-06 final verification:
- 17 Run creation tests passed on Python 3.12.
- The same 17 tests passed on Python 3.13 (.venv-contracts).
- All 21 existing SQLite storage tests passed with migrations 0001-0008.
- Strict mypy passed for runtime/runs.py with --follow-imports=silent.

The 0008 ALTER TABLE integration failure is resolved: parent updated the migration
authorizer for SQLite's internal read-only quick_check PRAGMA. The full migration
chain succeeds on both Python versions. No temporary migration workaround remains.
Parent owns adding runtime/runs.py to the root mypy check list and commits only the
explicit files after its integration checks. This subagent has not committed.
