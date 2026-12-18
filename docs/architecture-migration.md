# Backend architecture migration status

[中文阶段记录 · 73be740](architecture/migration-73be740.md) 汇总已提交的业务切片、工作区回滚边界及尚未提交的 Agent 迁移。

[后端架构重构剩余任务分批实施方案](architecture/backend-migration-plan.md) 列出后续批次的依赖、验收条件和回退方式。

This document records the implemented part of the modular-monolith migration.
The existing controlled HTTP transport, SQLite unit of work, and desktop
subprocess boundary remain unchanged.

## Implemented boundaries

- `application/workspace_protection` owns checkpoint, rollback, protection
  ports, and the workspace-protection service.
- `application/tool_execution` owns the shared before/after boundary used by
  patch and process adapters.
- `application/runs` owns public Run projections.
- `application/runs/admission.py` owns Run admission facts, workspace claims,
  and admission validation.
- `agent/state/ports.py` owns framework-independent graph positions, waits,
  inputs, and graph capabilities.
- `agent/ports.py` owns Agent capability values and protocols.
- `application/tool_execution/ports.py` owns execution backend, process, and
  reservation contracts.
- `application/tool_execution/backend_process.py` owns backend process identity
  and observation facts.
- `tools/validation_facts.py` owns validation manifests, environment facts, and
  report DTOs.
- `tools/types.py` owns tool wire types, invocation results, and tool capability
  protocols.
- `application/common/credentials.py` owns provider binding and secret
  capability contracts.
- `application/common/artifacts.py` owns immutable artifact references, access
  errors, and trusted artifact capabilities.
- `application/models/ports.py` owns provider, model binding, schema, and
  model artifact capabilities.
- `application/models/retry.py` and `retry_resolution.py` own provider timing
  and retry decision facts.
- `application/context` owns role evidence selection, snapshot binding, and
  compaction selection, failure eligibility, and adoption policy.
- Agent context and compaction repositories own the SQLite reads used to
  verify stored evidence. Context, request, successor, adoption, and failed
  fallback registration use the caller's transaction for domain rows,
  artifact metadata, and any associated command receipt. The runtime keeps
  the current owner and graph checks, including the checks made after
  artifact I/O and immediately before commit.
- The Agent ledger repository stores decision receipts, completion candidates,
  and loop history. The runtime owns the transaction so a failed version check
  rolls back the event insert together with its state change.
- Loop append and replay rules are tested without a database in
  `tests/unit/application/test_loop_policy.py`. Role candidates and ordered
  tool mappings share a transaction. Validation requests, captures and
  assessments use the validation repository with caller-owned commits.
- Agent plan, plan-head, invalidation, and step-acceptance SQL is owned by
  the plan repository. Evidence authorization remains in the runtime ledger.
- Generic context exposure, provider binding, tool definition, model step,
  and assembly reads and writes use their SQLite repository adapters.
- Approval and question wait persistence is grouped in `approvals.py` and
  `human_waits.py`. Tool group verification, closures, receipts, artifact facts,
  and progress evidence use domain repositories. The runtime SQL guard scans
  every Python module under `runtime` and permits only the four native executor
  `execute` calls that are not database operations.
- `application/tool_execution/settle.py` owns the rule that a denied approval
  is consumable only after its graph intent has settled. The runtime coordinates
  the database query and calls that rule rather than encoding a positional row
  comparison.
- The replay repository stores original model and tool group evidence in the
  caller's transaction. Replay authorization and revocation checks are owned
  by the runtime service.
- `context/ports.py` owns context units, source guards, measurements, and
  builder capabilities.
- `context/historical.py` owns immutable historical Run result facts.
- `application/common/errors.py` owns storage, artifact, admission, query, and
  run application errors.
- `workspaces/models.py` owns workspace identities, snapshots, and write
  capability protocols.
- `application/common/ports.py` owns the artifact capabilities consumed by
  application use cases.
- `tools/contracts.py` owns exact native read, patch, and process bindings.
- `infrastructure/sqlite/repositories/workspace_protection.py` is the SQLite
  adapter for the protection repository.
- `api/routes/workspace_protection.py` is the dedicated checkpoint route
  dispatcher.
- API adapters consume explicit capabilities for health state, lifecycle
  execution identity, artifact registration/root identity, local-index lease
  ownership, profile operation guards, and scheduler readiness. They do not
  reach through adapter private members for these checks.
- Architecture tests enforce that API, application, tools, and agent modules
  do not construct concrete storage, execution, artifact, or workspace
  protection adapters. Those composition-owned objects are created by
  `bootstrap.py`.

## Composition and compatibility

`bootstrap.py` constructs concrete protection adapters and passes them into
the runtime composition. The retired `runtime/ports` package has no source
modules. Internal desktop test producers and generated contract inputs use the
canonical application and domain modules. New application modules may depend
on contracts and application or domain ports. They must not import
infrastructure or runtime modules. The architecture check rejects every
`devflow.runtime` import from `application`.

## Fast verification

Use focused `unittest` modules for local iteration. Protection repository,
scanner, snapshot, route, and write-boundary tests complete substantially
faster than the complete integration suite. The architecture test checks the
application dependency rule.

The recommended local loop is:

```powershell
# Boundary-only check, usually a few seconds
python -m devflow.check --quick

# Architecture plus controlled HTTP transport smoke tests, usually under 20s
python -m devflow.check --smoke

# Pure policies and application use cases
python -m devflow.check --suite unit/application --durations 3

# One integration method without collecting inherited fixtures
python -m unittest -q tests.integration.test_graph_retirement.GraphRetirementTests.test_stopped_boundary_retires_exact_segments_without_new_writes

# One domain after a change
python -m devflow.check --suite workspace
python -m devflow.check --suite tools --suite execution
```

`--smoke` is the default. It covers architecture, pipe protocol, controlled
HTTP, routing, and tool execution boundaries. The pipe tests start a child
process. For local work on a single policy use its unit test module.
Use `--core` for the core regression suites and `--all` for all registered
backend suites. Release verification also requires the separate contract,
type, and build checks in the backend workflow.
