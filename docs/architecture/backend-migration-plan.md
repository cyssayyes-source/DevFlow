# DevFlow 后端架构重构剩余任务分批实施方案

以 `main@73be740` 和编写时的本地 Agent 改动为基线。本文规划剩余工作，实施进度以合入提交和验证结果为准。接手时先看 [中文阶段记录](migration-73be740.md) 和 [迁移状态](../architecture-migration.md)，再用 `git log -1 --oneline`、`git diff --cached --stat`、`git diff --stat`、`git status --short` 核对变化。已完成的批次只补缺失的验收证据。

## 目标和范围

沿用[系统架构第 3 节](../design/01-system-architecture.md#3-总体结构)的模块化单体。完成后，应用层拥有可独立验证的业务规则，Runtime 负责运行时协调和事务时序，Agent 隔离 LangGraph，基础设施提供具体适配器，启动入口组装依赖。一次 Run 从启动到恢复、结算和终止，仍使用原有的授权、持久化和审计规则。

已有受控 HTTP、工作区保护、SQLite 仓储、Run 准入与恢复策略、工具及模型结算策略和桌面执行组装均沿用现有实现。保留桌面子进程边界、业务库与图检查点分离、现有 API 和历史 Run 读取能力。本轮不拆微服务、不重写存储、不按文件大小拆类。规则归属见[规范索引](../design/00-design-governance.md)，事务约束见[存储不变量](storage-invariants.md)。

## 执行顺序

| 批次 | 当前状态 | 前置 | 可单独验收的交付物 |
| --- | --- | --- | --- |
| 0 | 已提交 `2d9cfb3` | 无 | 恢复模型网关架构检查 |
| 1 | 已提交 `732ee07` | 0 | 七个文档模块与兼容导出 |
| 2 | 已提交 `48e8438` | 1 | 六个节点模块、生产导入和测试替换目标 |
| 3 | 已提交 `f0c3103` | 2 | 七个图编译模块、资源解码及执行入口 |
| 4 | 已提交 `78b5d58` | 3 | 图适配器统一管理状态访问和恢复证据 |
| 5 | 本地分组验收通过，待提交 | 4 | Runtime 中来源、压缩、等待与账本的协作接口 |
| 6 | 待核查 | 3–5 | 依赖检查、兼容路径清单与发布边界核查 |
| 7 | 待验收 | 0–6 | 整体回归、构建和迁移结果记录 |

批次按依赖排序。每批可拆成多个能独立回退的小提交，改动、对应测试和类型检查范围一起提交。第 1–3 批已有改动交叠，验收单批时按该批实际文件集确认导入闭合，尤其注意未跟踪的新目录。禁止用整树暂存或重置来划分批次。第 6 批的依赖盘点可提前做，删除旧入口要等调用方迁完。

## 第一阶段　恢复基线并完成在途迁移

### 第 0 批　校准架构检查

修复前，架构检查 **33 通过、1 失败**，模型结算与两组问题边界测试合计 **16 通过、2 失败**。这是混合工作区的定向结果，未跑完整回归。

- [架构测试](../../tests/architecture/test_application_layering.py) 的 `test_model_gateway_collaborators_use_public_capabilities` 只收集函数定义。`7e06144` 已将 [ModelGateway.charge](../../backend/src/devflow/runtime/models.py) 改为 `staticmethod(token_charge)`。核对 `73be740` 和工作区的语法树，两者均只漏识别 `charge`。
- 保留跨模块私有访问检查。对公开能力验证其实际绑定和可调用性，覆盖缺失、不可调用以及合法静态方法三种情况。确认计费仍复用 `application/models/budget.py` 的同一规则，避免复制实现或移除断言。
- **通过条件**　`--quick` 和模型结算单测通过。另两项失败归第 2 批，不能通过跳过测试处理。

**本地验收记录**　在 `73be740` 加在途改动的工作区，保留协作者的 AST 私有访问检查，另行验证 3 个可读属性、12 个可调用方法及 `charge` 对 `token_charge` 的静态绑定。新增缺失和不可调用的反例。生产代码未改动。

| 验证命令 | 结果 |
| --- | --- |
| `python -m devflow.check --quick --workers 1` | 36 项测试、147 项子测试通过 |
| `python -m pytest -q --tb=short tests/unit/application/test_model_settlement.py` | 8 项通过 |
| `python -m ruff check --no-cache tests/architecture/test_application_layering.py` | 存量 F401 告警 29 条，与基线逐项一致，无新增 |

### 第 1 批　文档编解码

1. 核对 `agent/documents/` 中 Agent、图、图恢复、压缩及其回退、故障、链接共七个模块与共用校验。旧模块仅转发需要兼容的符号，新旧入口应共享同一实现和缓存。
2. 核对调用方、包发现和 `pyproject.toml` 的 mypy 清单。保留 `runtime/agent_sources.py` 对旧 `agent.agent_documents` 的导入，原因见下文发布约束。
3. **通过条件**　运行 `tests/agent/test_*documents.py` 对应测试。原有样本编码字节、非法输入拒绝、恢复证据和缓存上限不变。确认单独检出本批无需依赖后两批的新目录。

**本地验收记录**　沿用已暂存的 [七个编解码模块](../../backend/src/devflow/agent/documents/) 和共用回退校验。35 个兼容导出均指向同一对象，55 份样本的编码结果与 `73be740` 逐份比对，SHA-256 全部一致。七类原生工具的 45 个指纹输入文件未变。保留 `runtime/agent_sources.py` 的旧导入，无需升级工具目录。

核对包发现配置和 mypy 清单后，以暂存区版本加载与后续批次重叠的 13 个模块，并禁止导入 `agent.nodes` 和 `agent.graphs`。六个文档测试文件共 61 项测试、670 项子测试通过。编解码包 9 个文件的 mypy 检查及本批 Python 文件的 Ruff 检查通过。未构建 wheel。

本批同时更新了 [Agent 模块说明](../../backend/src/devflow/agent/README.md)、[文档测试的端口导入](../../tests/agent/test_agent_documents.py) 和[性能归因探针](../../tests/agent/r1b_attribution.py)。探针按函数定义模块筛选，已验证从新旧入口各调用一次会在同一个解码函数下记录两次。

### 第 2 批　节点和调度上下文

1. 迁完 `agent/nodes/` 的 `dispatch`、`human`、`human_control`、`model_actions`、`model_call`、`tool_cycle`。核对 `graph_adapter.py`、`stopped_boundary.py`、Runtime 和图编译模块的局部及顶层导入。旧入口复用同一个调度上下文，避免生成第二个 `ContextVar`。
2. 将 `test_human_control_boundary.py` 和 `test_question_return_boundary.py` 的替换目标改为 `devflow.agent.nodes.human_control.version`。旧模块没有该属性，修复前两项测试在进入拒绝分支前抛出 `AttributeError`。将节点目录纳入 mypy。
3. **通过条件**　下文第二组测试全绿。未知引擎版本仍被拒绝，正常回答、暂停、撤回及重开后的历史检查均无额外写入。补跑 `test_human.py`、`test_consumed_boundary.py` 和 `test_mapped_tool_recovery.py`。

**本地验收记录**　六个模块的实现已集中到 [agent/nodes](../../backend/src/devflow/agent/nodes/)。图编译、图适配器和 Runtime 调用方已改用新路径，旧入口继续转发。调度位置只在 `nodes/dispatch.py` 定义，新旧入口共享同一个任务上下文。模型和工具子图通过公开编译函数选择变体，工具循环与人工节点共用等待记录解码函数。

验证时从暂存区加载与第 3 批重叠的七个图模块，禁止导入 `agent.graphs`。本批五个指定的 Agent 测试文件和 `test_workflows.py` 共 40 项测试、65 项子测试通过，两处未知引擎版本拒绝路径已恢复。模型结算 8 项通过，节点包 mypy 和修改文件的 Ruff 检查通过。第 3 批的目录迁移仍保留在工作区。

### 第 3 批　图编译和执行入口

1. 核对 `agent/graphs/` 的基础、逻辑、压缩、后继、已采纳后继、回退和资源图。将 `role_preparation.py` 切到 `compile_run_graph_variant`，将 `resource_boundary.py` 和资源图测试切到 `decode_state`、`decode_operation`、`decode_decision`、`decode_result` 中各自需要的函数。
2. 对齐 `runtime/execution_owner.py`、压缩边界及延迟导入。保留原有图选择条件、节点名称、路由、状态字段和版本。将图目录纳入 mypy，验证第 1–3 批组合后的实际导入链。
3. **通过条件**　运行 Agent、checkpoints 和下文桌面启动用例。原有只读、逻辑和压缩配置仍选择对应图，旧检查点可恢复，错误身份或版本仍被拒绝。若需改变持久化语义，先独立制定版本兼容方案。

**实施记录**　七个图模块集中在 [agent/graphs](../../backend/src/devflow/agent/graphs/)。执行入口、角色准备、资源读取及压缩相关边界已改用正式路径，旧模块保留兼容导出。图选择条件、节点名、状态字段、路由和中断位置保持不变。图目录已加入 mypy 清单。

**验证范围**　用第 2 批暂存版本分别创建基础、受控、逻辑和压缩回退图的初始检查点。新编译器重开后读到相同位置，均从 `input_sync` 推进至 `prepare_role`。九个 Agent 图与边界测试文件、完整 checkpoints 套件及只读、逻辑、压缩三组桌面启动测试共 189 项、115 项子测试通过。其余 Agent 用例留待整体验收。

## 第二阶段　收敛跨模块访问

以下数字来自编写时源码的 Python 语法树，按属性表达式计数，用于定位调用方。验收看具体行为及调用关系，重命名变量不能算完成迁移。

### 第 4 批　图适配器与检查点读取

在 `f0c3103` 中，[DurableGraphAdapter](../../backend/src/devflow/agent/graph_adapter.py) 外部有 8 个模块访问 `driver._active`、`_stopped`、`_expected`、`_position`、`_owned`、`_snapshot`，合计 69 处。

| 顺序 | 改动范围 | 验收重点 |
| --- | --- | --- |
| 4A | 以 `role_preparation`、`resource_boundary`、`model_loop_limit` 为第一组。由适配器提供按预期位置验证的读取操作，区分活动任务内验证与停止排空后的只读检查。 | 同一时刻只有一个执行所有者。位置变化、仍有写入或排空失败时拒绝读取。不能把任务对象和可变标志直接公开。 |
| 4B | 迁移 `stopped_boundary`、`completion_continuation`、`compaction_boundary`、`successor_boundary`、`fallback_boundary`。保留各自的证据判定和异步读取前后复核。 | 伪造祖先、错位恢复、重复消费和过期证据仍被拒绝。被动检查不推进图、不触发模型或工具。 |
| 4C | 在调用方稳定后整理适配器实现和导出。保留 `DurableGraphAdapter`、`GraphConflict` 对外身份，补充针对上述调用方的架构测试。 | 8 个调用方不再直接访问所列私有成员。运行 Agent、checkpoints、图所有权和终止回归。 |

**实施记录**　对照 `f0c3103`，上述八个模块对六个私有成员的直接访问从 69 处降为 0。适配器和 `GraphConflict` 保持原有路径。运行中的校验复用原派发上下文。停止后的读取独占原存储，等待异步证据读取结束后再次确认位置、存储绑定和写入状态。历史快照仅用于投影位置，父子关系和回执仍由各读取器验证。详见[检查点读取约定](../../backend/src/devflow/agent/README.md#one-owner-per-scheduled-segment)。

**本地验证**　覆盖 Agent、checkpoints、架构检查和图所有权、图退出、终态退出三个集成文件。采用分组执行和失败项复跑。并行组首次 571 项通过，7 项失败，3 项缺少离线模型路径。另两个含函数对象的子测试文件串行执行，11 项通过。修正旧测试的模型校验入口、角色字段、子进程目录参数及报告参数后，指定已有离线模型的 `DEVFLOW_TEST_MODEL_PATH`，上述 10 项均通过复跑。新增存储替换用例验证异常退出时释放原所有权。9 个生产模块通过 mypy，修改文件无新增 Ruff 告警。未进行全后端或跨平台验收。

### 第 5 批　Runtime 协作接口

| 顺序 | 已定位的调用 | 最小实施范围 | 重点回归 |
| --- | --- | --- | --- |
| 5A 来源与回放 | `self.sources._run` 25 处、`_units` 6 处 | 从 `sources.py`、`sources_v2.py` 和 `replay_sources.py` 理清来源验证职责。按实际调用提供读取与校验能力，保留原事务、撤销检查和原始证据。涉及受指纹保护的实现时执行下文版本流程。 | `test_run_source_composition`、`test_agent_replay_lineage`、`test_model_tool_replay` |
| 5B 压缩与回退 | `self.ready._open` 12 处、`self.inspector._facts` 7 处、`self.runtime._request` 4 处 | 先处理准备与后继，再处理失败与回退。复用 `application/context` 的注册、选择和采纳规则。保留协调器与模型网关双重校验、产物读取后的复核和提交前检查。 | `test_compaction_crash`、`test_compaction_successor_crash`、`test_fallback_result_commit_window`、`test_compaction_adoption_durability` |
| 5C 等待与账本 | `self.human._run` 4 处、`self.ledger._identity` 7 处 | 在 `inputs.py`、`agent_runtime.py`、`finalization.py` 改用各自服务的身份验证能力。保留不同生命周期条件，避免合并成一个宽松的通用检查。 | `test_human_wait`、`test_input_application`、`test_cancel_transaction`、`test_run_finalization` |

**通过条件**　上述协作者不再跨对象调用所列私有成员。版本冲突时，业务状态、回执和事件一起回滚。重复请求不产生第二次计费、工具执行或输入消费。仓储不自行提交，应用层不反向导入 Runtime 或基础设施。各组分别补失败用例和有针对性的依赖检查。

**实施记录**　以 `78b5d58` 为回退点。计入局部变量和嵌套属性后，表中七类跨对象私有访问从 70 处降为 0。另有 5 处针对来源身份的私有检查并入同一事务中的读取操作。架构检查覆盖这八类访问。

- 5A　`require_source_run` 按 Run ID 校验活动记录和配置摘要，`require_bound_run` 额外核对图身份。回放读取产物后重新验证原绑定。`verify_source_units` 通过 `self._units` 分派到对应的来源实现，保留 Agent 证据和回放检查。基类保留 `_run` 供受指纹保护的 `agent_sources.py` 内部使用，原生工具版本不变。
- 5B　`require_open` 同时检查图协调器和模型网关。`require_role_request` 核对账本身份和原角色请求。成功交换和失败证据分别由 `require_accepted_exchange`、`require_failure_evidence` 核验。调用方传入事务时复用该事务，产物读取后和提交前仍执行复核。
- 5C　`require_wait_run` 保留执行身份和工作区占用检查。`require_ledger_run` 保留账本归属检查，允许结算路径按原生命周期规则执行。输入确认、角色准备和终态提交仍由各调用方管理事务。

**本地验证**　在 Windows 上用 `python -m pytest -q --tb=short -n 3` 执行表中 11 个重点文件和 `test_compaction_failure`、`test_logical_preparation`、`test_human_optional_limits`、`test_replay_sources`、`test_sources_v2`，129 项通过。串行执行 `tests/architecture`、`test_native_source_digest`、`test_native_agent_catalog` 及新增的执行轮次过期、角色请求用途不符两个用例，48 项通过。补充压缩失败证据冲突后单独复跑，5 个子场景均通过，回滚后原始证据一致。`python -m devflow.check_architecture` 通过。23 个生产模块通过 mypy 和 Ruff，架构测试文件保留基线的 29 个 F401 告警。全后端及跨平台验证留待第 7 批。

## 第三阶段　兼容性与整体验收

### 第 6 批　依赖和发布边界

- 对照[依赖检查器](../../backend/src/devflow/check_architecture.py)核对生产代码、测试、探针、桌面脚本和契约生成器。逐项记录兼容入口的调用方、保留理由、移除条件。无调用方且无外部或持久化兼容要求的转发模块才可单独删除。
- `memory`、`conversations`、`integrations` 未列入检查器的主扫描表。先区分仓储适配、兼容导出、遥测组装和业务策略。仅对已确认的依赖规则补正反例，覆盖相对导入、函数内导入和类型检查分支。无需为扩大扫描范围重写合法适配器。
- **通过条件**　新增违规依赖能被测试捕获。旧路径均有处理结论，兼容保留项可追溯。核对桌面启动、契约和原生工具清单，不能通过放宽断言、缩减指纹覆盖或修改历史记录过关。

**贯穿所有批次的发布约束**　先检查 [GATEWAY_SOURCES](../../backend/src/devflow/runtime/native_source_digest.py) 和各目录独有的源码清单。[技能目录](../../backend/src/devflow/runtime/native_skill_catalog.py) 包含 `runtime/agent_sources.py`，仅修改导入也会改变摘要。基线组合目录无索引为 9、有索引为 10。保持实现不变时核对摘要与绑定一致。确需改变受保护内容时，单独按[原生工具发布规则](../implementation/native-release-boundary.md)评估受影响组件、组合 ToolRef、目录与配置版本，验证旧配置拒绝静默替换。不得覆盖已发布的同版本定义。历史 Run 和用户数据升级不包含在本计划中。

### 第 7 批　整体验收与交接

1. 在同一候选提交上完成下列回归。对照[后端 CI](../../.github/workflows/backend.yml) 核对 Windows、Ubuntu 的 Python 3.12 和 3.13 结果，并按[契约 CI](../../.github/workflows/contracts.yml) 验证契约。记录 Ruff、mypy、模型传输契约和 wheel 构建结果。若要交付桌面安装包，再执行原生工具发布文档中的打包和验证步骤。
2. 用已有集成用例核对完整路径。正常 Run 能完成并结算，审批或询问暂停后能重开恢复，取消和崩溃后无重复副作用，压缩失败能正确回退，工作区回滚保留用户后续修改并报告冲突。
3. 更新[迁移状态](../architecture-migration.md)和受影响的模块说明。每批记录提交号、验证命令、结果、未覆盖平台、保留兼容项及回退点。未验证项标为待验收，全部通过后再标记本轮完成。

## 验证命令与回退

在项目根目录使用已安装锁定依赖的开发环境。临时目录和缓存放在项目内，测试副本遵循 [AGENTS.md](../../AGENTS.md) 的清理要求。

```powershell
# 第 0 批和第 2 批的失败复现
python -m devflow.check --quick --workers 1
python -m pytest -q --tb=short tests/unit/application/test_model_settlement.py tests/agent/test_human_control_boundary.py tests/agent/test_question_return_boundary.py

# 第 1–4 批按影响范围选跑，合并后完整跑一遍
python -m devflow.check --suite agent --suite checkpoints
python -m pytest -q tests/integration/test_graph_owner_access.py tests/integration/test_graph_retirement.py tests/integration/test_logical_desktop_bootstrap.py tests/integration/test_compaction_desktop_bootstrap.py

# 第 5–6 批
python -m devflow.check --suite unit/application --suite runtime --suite storage --suite context --suite models
python -m devflow.check --smoke
python -m devflow.check_architecture

# 第 7 批，包括未被 --core 覆盖的 Agent、工具、工作区等套件
python -m devflow.check --all --workers 2
python -m tests.models.langchain_transport_contract
python -m ruff check backend/src/devflow
python -m mypy
python -m contracts.check
npm --prefix desktop run contracts:check
uv build
```

**回退原则**　单批失败时先保留最小复现和诊断结果，停止依赖该批的合入。按依赖逆序撤回本批提交，保留上一版兼容入口和其他在途改动。若已发布目录或写入新版本配置，先核对运行中任务与配置绑定，按发布流程处理，不能仅回退代码或改写历史数据。
