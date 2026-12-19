# Agent 兼容入口清单

[第 6 批](backend-migration-plan.md#第-6-批依赖和发布边界)以 `bd6126a` 为盘点基线。下表模块名省略 `devflow.agent.` 前缀。对 Git 跟踪的 Python 文件解析 `import`、`from` 和相对导入，按调用文件去重，包含函数内和类型检查分支。测试列含探针，示例默认位于 `tests/agent/`。另外核对了字符串引用、桌面脚本、契约生成器和工具配置。桌面及契约代码未发现直接使用下列旧入口的情况。仓库外的调用不在统计内。

## 图契约与执行入口

- [state.ports](../../backend/src/devflow/agent/state/ports.py) 将 [devflow.application.runs.graph](../../backend/src/devflow/application/runs/graph.py) 的 11 个图契约原样导出。125 个后端文件及 5 个测试文件仍使用该路径，包括 `runtime/execution_owner.py`、`agent/graph_adapter.py` 和 `tests/architecture/test_application_layering.py`。保留原类型身份。应用层直接使用正式路径。待调用方和 mypy 文件清单迁完、兼容承诺结束后，才可移除转发。
- [ports](../../backend/src/devflow/agent/ports.py) 定义 Agent 能力协议和值对象，[graph_adapter](../../backend/src/devflow/agent/graph_adapter.py) 实现 `DurableGraphAdapter` 和 `GraphConflict`。两者都是现行入口，继续保留。图节点和编译模块导出的同名能力值沿用原类型。
- [执行所有者](../../backend/src/devflow/runtime/execution_owner.py) 依据 Run 版本从 `graphs.run_graph`、`graphs.logical_run`、`graphs.fallback_run` 选择编译函数。资源图独立启用，[资源边界](../../backend/src/devflow/agent/resource_boundary.py) 直接调用 `graphs.resource_graph` 的解码函数。移除 Python 转发时仍须维持检查点依赖的节点名、状态字段、路由和中断位置。

## 第 1 至 3 批转发模块

本批保留以下 20 个入口。除首行外均无生产代码直接导入。移除各行入口前，须迁完该行测试和探针，并确认[原有导入兼容承诺](../../backend/src/devflow/agent/README.md)已结束。三个无仓内导入的入口单列其兼容范围。仅凭引用数为零无法判定外部 Python 调用已停止。

| 旧入口 | 正式入口 | 测试文件数 | 调用示例及兼容事项 |
| --- | --- | ---: | --- |
| `agent_documents` | `documents.agent` | 16 | `test_agent_documents.py`。另有生产调用 `runtime/agent_sources.py`，须先按[原生工具发布规则](../implementation/native-release-boundary.md)迁移其导入并核对指纹和版本绑定 |
| `graph_documents` | `documents.graph` | 40 | `test_graph_documents.py` 使用图文档编解码 |
| `graph_recovery_documents` | `documents.graph_recovery` | 2 | `test_human_recovery_window.py` 使用恢复证据编解码 |
| `compaction_documents` | `documents.compaction` | 4 | `test_compaction_crash.py` 使用请求及重试解析 |
| `compaction_link_documents` | `documents.compaction_link` | 4 | `test_compaction_link_documents.py` |
| `compaction_fallback_documents` | `documents.compaction_fallback` | 4 | `test_compaction_fallback_documents.py` |
| `compaction_fault_documents` | `documents.compaction_fault` | 1 | `test_compaction_fault_documents.py` |
| `dispatch` | `nodes.dispatch` | 8 | `test_compaction_crash.py`。新旧入口共享任务内调度位置 |
| `human` | `nodes.human` | 5 | `test_human.py`。旧 `_entry`、`_consumption` 对应 `wait_entry`、`wait_consumption` |
| `human_control` | `nodes.human_control` | 0 | 保留问答返回判断函数。两处边界测试已替换正式模块的 `version` |
| `model_actions` | `nodes.model_actions` | 0 | 保留 `ModelCallActions`、`ModelCallState`。索引质量探针读取历史语料，见下文 |
| `model_call` | `nodes.model_call` | 7 | `test_prepared_model_gate.py`。旧 `_compile_model_call_graph` 指向公开编译函数 |
| `tool_cycle` | `nodes.tool_cycle` | 6 | `test_workflows.py`。旧 `_compile_tool_cycle_graph` 指向公开编译函数 |
| `run_graph` | `graphs.run_graph` | 21 | `live_runtime_probe.py`。旧 `_compile_run_graph` 对应 `compile_run_graph_variant` |
| `logical_run` | `graphs.logical_run` | 6 | `logical_replan_probe.py` |
| `compaction_run` | `graphs.compaction_run` | 4 | `test_compaction_run.py` |
| `successor_run` | `graphs.successor_run` | 7 | `test_compaction_adopted_run.py` |
| `adopted_successor_run` | `graphs.adopted_successor_run` | 7 | `test_compaction_adoption_durability.py` |
| `fallback_run` | `graphs.fallback_run` | 7 | `test_compaction_fallback_run.py` |
| `resource_graph` | `graphs.resource_graph` | 0 | [资源图说明](../implementation/session-b-resource-graph.md)仍引用旧编译入口。旧 `_state`、`_decision`、`_operation`、`_result` 分别指向同名 `decode_*` 函数 |

[性能归因探针](../../tests/agent/r1b_attribution.py)按 `documents.agent` 中的函数定义归集，转发入口应共享编解码函数和缓存。[索引质量探针](../../tests/agent/index_quality_probe.py)按[固定语料](../../tests/agent/fixtures/index_quality_v1.json)从 `00d617a` 读取原 `agent/model_actions.py`。这三条检索样本保留历史路径，不依赖当前工作树中的转发文件。
