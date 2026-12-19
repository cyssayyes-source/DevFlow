# 后端兼容入口清单

以第 5 批提交 `bd6126a` 为核查基线。模块路径省略 `devflow.`。按 Git 跟踪的 Python 文件解析绝对、相对和嵌套导入，同一文件对同一入口计一次。另查桌面脚本、探针、契约生成器、构建配置和字符串引用。数字表示直接导入的文件数，测试数包含测试目录内的探针，不推断仓库外使用情况。Agent 包内的入口见 [Agent 清单](agent-compatibility.md)。

## 仍有调用的旧入口

下表各项均保留。移除前须先迁完对应调用方，再核对外部导入、契约和持久化绑定。带原生工具指纹的文件遵守[发布规则](../implementation/native-release-boundary.md)。

| 旧入口 | 当前实现 | 调用方和保留原因 | 迁移完成的判据 |
| --- | --- | --- | --- |
| `api.server` | `api.transport.server` | 14 个测试文件，包括 `api/test_server` 和架构检查，要求旧导出的服务类与受控传输实现一致 | 测试及外部使用方迁至当前入口，确认 `HttpLimits` 和 `_Request` 旧导入可终止支持 |
| `conversations.messages` | `infrastructure.sqlite.repositories.messages` | 25 个测试文件含 `agent/history_harness_probe`，以及桌面 `run-cancellation-producer`、`run-failure-producer`、`run-finalization-producer`。保留仓储和异常类身份 | 三个生产器和测试均迁移，生成的事件、回执和错误语义不变 |
| `infrastructure.models.attempt_documents` | `application.models.attempt_documents` | `attempt_providers` 及 5 个测试文件仍使用尝试协议编解码 | 适配器和测试迁移并验证历史尝试文档 |
| `infrastructure.models.documents` | `application.models.documents` | 5 个适配器模块含 `providers`、`tool_projection`，另有 5 个测试文件 | 完成上述迁移并验证原模型文档和工具投影 |
| `infrastructure.models.documents_v2` | `application.models.documents_v2` | `generic_providers`、`retry_advice` 和 5 个测试文件使用 v2 文档 | 调用方迁移并验证 v2 请求与重试证据 |
| `infrastructure.models.request_projection` | `application.models.request_projection` | `tests/models` 下的 `langchain_candidate_contract`、`live_generic_probe`、`test_generic_source_sdk` 共用请求投影 | 迁移这三处并确认请求投影一致 |
| `memory.models` | `application.memory.models` | 7 个生产模块含包级导出、检索、向量索引，另有 2 个测试文件。保留值对象身份 | 迁移包级导出和内部导入，确认范围与版本类型一致 |
| `memory.service` | `application.memory.service`、`application.memory.policy`、`infrastructure.sqlite.repositories.memory` | 包级导出和 2 个测试文件。旧构造器接收数据库并包装存储，还提供索引维护函数。应用日志名也沿用旧路径 | 所有构造方改为注入存储，索引维护有直接入口，日志订阅单独核对 |
| `memory.workspace_version` | `infrastructure.memory.workspace_version` | 4 个测试文件含类型身份检查与逻辑执行集成 | 迁移调用并确认工作区版本观测类型一致 |
| `runtime.compaction_versions` | `agent.state.versions` | 11 个生产模块含受指纹保护的 `runtime.agent_sources`，另有 `test_run_profiles_compaction` | 先按发布规则处理受保护导入，再核对各图版本集合和旧 Run 读取 |
| `runtime.validation_tool_calls` | `application.tool_execution.validation_calls` | `bootstrap`、`runtime.replay_sources`、`test_frozen_validation_calls` 使用策略适配和原回放签名 | 组装及回放都改用显式策略读取器，保持同一事务和冻结策略 |
| `runtime.run_creation_intents` | `application.runs.creation_intent_service`、`infrastructure.sqlite.repositories.run_creation_intent_store` | 5 个生产模块含启动组装、生成与凭据服务，另有 10 个测试文件。该门面负责组装 SQLite 依赖 | 迁移组装与调用签名，验证创建意图的事务、幂等及恢复 |

## 兼容成员和转发候选

- `runtime.scheduler._event`、`_stamp` 对应 `infrastructure.sqlite.repositories.events.append_run_event` 和 `application.common.time.utc_timestamp`。桌面 `run-observation-seed.py`、`tests/memory/candidate_fixture.py` 依赖前者，`test_run_deadline`、`test_human` 等依赖后者。迁移原调用及事件时间断言后方可移除。
- `infrastructure.sqlite.database._canonical_json` 对应 `application.common.serialization.canonical_json`。数据库内部和 `test_workbench_queries` 仍依赖相同的序列化字节，待两侧迁移并核对回执和分页体积。
- `runtime.tools.ReadOnlyToolGateway._document` 转至 `document`，`test_process_gateway`、`test_patch_gateway` 等仍调用。`runtime.sources.ContextSourceService._run` 对应 `require_source_run`，`runtime.agent_sources` 内部和回放测试仍调用。须分别处理工具网关和技能目录指纹后再清理。来源的 `_units` 仍承担子类分派。
- `application.workspace_protection.write_boundary` 仅转发 `application.tool_execution.boundary.protected_workspace_write`。基线中 `runtime.patches`、`runtime.processes` 和 `test_workspace_write_boundary` 均已使用当前入口。未检出旧路径的导入、构建、指纹、契约或持久化引用。确认无需继续支持外部导入后可独立移除。

## 已退出的路径

`73be740` 移除了 `runtime.run_profiles`、`runtime.compaction_policy` 和 `runtime.graph_retirement`。配置经 `application.runs.profiles` 读取，压缩策略归 `application.context.compaction_automatic`，未退役图段查询归 `infrastructure.sqlite.repositories.graph_segments`。

下表依照删除提交中的最后一次转发关系归纳全部 48 个 `runtime.ports` 源模块。未发现仍导入这些旧模块的受版本控制 Python 文件。旧测试中的禁止名单、[G0 清单](../implementation/g0-manifest.json) 和遥测注入补丁保留其历史基线。新接入使用下表路径。

| `runtime.ports.` 后缀 | 当前模块，按左列顺序 |
| --- | --- |
| `artifacts`、`credentials`、`storage` | `application.common` 下的 `artifacts`、`credentials`、`ports`，存储异常归 `errors` |
| `admission`、`control`、`graph` | `application.runs` 下的同名模块，准入异常归 `application.common.errors` |
| `model`、`model_retry`、`model_retry_resolution` | `application.models` 下的 `ports`、`retry`、`retry_resolution` |
| `execution`、`backend_process` | `application.tool_execution` 下的 `ports`、`backend_process` |
| `tools`、`validation_facts`、`workspace` | `tools.types`、`tools.validation_facts`、`workspaces.models` |
| `checkpoint_backup`、`checkpoint_binding`、`checkpoint_recovery` | 均归 `application.workspace_protection.checkpoint` |
| `telemetry`、`telemetry_product` | `integrations.telemetry` 下的 `ports`、`ports_product` |
| `context`、`context_v2` | `context.ports`、`context.historical` |
| `compaction_candidate`、`compaction_exchange`、`compaction_input`、`compaction_response` | 均归 `context.compaction_contracts` |
| `compaction_facts`、`compaction_sources` | `context.compaction_fact_ports`、`context.compaction_source_ports` |
| `compaction_history`、`compaction_instruction`、`compaction_selection`、`compaction_summary` | `context` 下对应名称加 `_port` |
| `agent`、`resource_boundary`、`resource_graph` | `agent.ports`，后两者归 `agent.state.resource` |
| `graph_boundary`、`graph_continuation`、`graph_recovery`、`controlled_run`、`logical_model`、`role_preparation`、`tool_control` | `agent.state` 下同名模块 |
| `compaction_adopted`、`compaction_boundary`、`compaction_fallback`、`compaction_fault`、`compaction_link`、`compaction_request`、`compaction_successor` | `agent.state` 下同名模块 |
