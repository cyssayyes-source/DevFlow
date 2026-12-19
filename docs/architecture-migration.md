# Backend architecture migration status

[中文阶段记录 · 73be740](architecture/migration-73be740.md) 保留了当时的业务切片、工作区回滚边界和 Agent 迁移起点。

[分批实施方案](architecture/backend-migration-plan.md) 记录各批提交、验收范围、待验证项和回退方式。旧路径的调用方与移除条件见 [Agent 兼容入口清单](architecture/agent-compatibility.md) 和[其他后端兼容入口清单](architecture/backend-compatibility.md)。

## 第 7 批验收进度（2026-12-19）

第 0–5 批已提交至 `bd6126a`，第 6 批依赖检查与兼容清单见 `f570cad`，第 7 批修复与回归测试见 `be252e2`。Windows 与 Ubuntu 的 Python 3.12、3.13 已完成架构检查、冒烟测试、模型传输契约和包构建。Windows 已验证 Run 结算、问题暂停与恢复、取消重放、崩溃恢复、压缩回退和工作区回滚冲突保护。已修复退出时漏查等待状态及已退役图段阻止退出的问题。

**待验收**　四组环境尚缺同一候选提交的全量通过记录。Ubuntu 原生 mypy 仍报 43 条 Windows API 诊断，WSL 上 Python 3.13 的两项计时测试最近一次复测失败。详见[验收矩阵、复验条件和回退点](architecture/backend-migration-plan.md#本地验收记录2026-12-19)。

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
- [Application graph contracts](../backend/src/devflow/application/runs/graph.py)
  define graph positions, waits, inputs and driver capabilities. They expose
  `GraphIdentity` from `application/runs/ports.py`. The compatibility module
  `agent/state/ports.py` re-exports the same objects for existing callers.
- `agent/ports.py` owns Agent capabilities. [Agent graphs](../backend/src/devflow/agent/README.md)
  use `agent/documents` for codecs, `agent/nodes` for execution and task-local
  dispatch, and `agent/graphs` for versioned graph compilation.
  `DurableGraphAdapter` verifies active reads against the dispatch origin and
  holds the original saver exclusively during stopped reads. Evidence readers
  still verify checkpoint ancestry, receipts and protocol markers.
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
  `require_source_run` checks the frozen configuration and `require_bound_run`
  additionally checks graph identity. `verify_source_units` dispatches to the
  active source service for replay and Agent evidence checks.
- `CompactionReadyService.require_open` checks both the graph coordinator and
  the model gateway. `require_role_request` verifies the original ledger owner
  and request. `require_accepted_exchange` and `require_failure_evidence`
  independently verify accepted attempts and failed attempts.
- `HumanWaitService.require_wait_run` checks execution identity and workspace
  ownership. `AgentLedger.require_ledger_run` checks ledger ownership without
  admitting new work. Input confirmation and finalization keep their own
  transaction boundaries.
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

`bootstrap.py` constructs concrete adapters and passes them into the runtime.
The [dependency checker](../backend/src/devflow/check_architecture.py)
scans all Python files under `devflow`, including relative, function-local
and type-only imports. Application code uses application and domain ports.
It must not import API, infrastructure, runtime or `agent.state.ports`.
Storage and telemetry exceptions are scoped to individual modules in
`memory`, `conversations` and `integrations`.

Production imports of retired Runtime modules and old Agent codec, node
and compiler paths are blocked. The released skill fingerprint includes
`runtime/agent_sources.py`, which retains its `agent.agent_documents` import
under the [native tool release rules](implementation/native-release-boundary.md).
Some desktop test producers still use the `conversations.messages` repository
exports. See the compatibility inventories above before removing a forwarder.

## Fast verification

Use focused `unittest` modules for local iteration. Protection repository,
scanner, snapshot, route, and write-boundary tests complete substantially
faster than the complete integration suite. The architecture test checks the
application dependency rule.

The recommended local loop is:

```powershell
# Static imports across the backend
python -m devflow.check_architecture

# Architecture tests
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
