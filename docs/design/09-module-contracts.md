# 模块交互与工具机器契约

版本：契约发布 2.0.0，保留 v1。日期：2026-12-05。状态：schema 与离线校验已实现，业务执行器、数据库事务和 LangGraph 适配器尚未实现。

本契约实现[系统架构](01-system-architecture.md)、[工具协议](04-tool-file-protocol.md)、[模型协议](05-model-protocol.md)和[人机协同协议](08-human-in-the-loop.md)中的模块边界。行为约定仍由各协议拥有；具体字段以 `contracts/schemas/` 为准。禁止在两个模块中复制另一套字段和枚举后分别演进。

## 1. 文件与入口

| 文件 | 职责 |
| --- | --- |
| [modules.json](../../contracts/modules.json) | 每个边界的生产者、消费者、方法、请求/响应 schema、失败处理、副作用所有者和运行时不变量 |
| [modules.schema.json](../../contracts/schemas/modules.schema.json) | 请求、结果、模型输入/输出及模块目录结构 |
| [modules.v2.json](../../contracts/modules.v2.json) / [v2 模块 schema](../../contracts/schemas/v2/modules.schema.json) | 模型 profile、续接引用、来源绑定和输入应用等新增载荷；未变化的方法显式复用 v1 |
| [tools.json](../../contracts/tools.json) | 六个首版工具的固定版本、参数/结果 schema、能力、审批策略、限额、恢复类别和验证 profile |
| [tools.schema.json](../../contracts/schemas/tools.schema.json) | 工具参数、逐工具结果及进程/文件证据 |
| [modules.py](../../contracts/modules.py) | 模块请求/响应关联、模型消息组完整性和跨字段校验 |
| [modules_v2.py](../../contracts/modules_v2.py) / [runtime_v2.py](../../contracts/runtime_v2.py) | v2 来源/续接/批次绑定，以及持久记录快照上的准备、确认、处置和采纳守卫 |
| [tools.py](../../contracts/tools.py) | 工具版本分派、参数/结果校验、字节限额和结果事实一致性 |

统一 JSON Schema 使用 Draft 2020-12，`$id` 为离线命名标识；校验器不联网取 schema。所有对象默认拒绝未知字段；接口的兼容演进使用显式版本。模块内 Python 方法可使用普通领域类型，但跨边界序列化必须满足同一份 schema，不传递 LangGraph、供应商 SDK 或平台进程对象。

下表保留模块责任映射。v1 和 v2 的具体结构按各自目录选择，调用方不能因方法同名就混用载荷。机器契约版本与 [10](10-runtime-dag.md)、[11](11-memory-context-compaction.md) 的设计版本独立；尚未发布的 AgentDecision、图写者核实、记忆与压缩接口不因本轮升级而成为已实现能力。

## 2. 交互接口

| 调用方 → 接收方 | 方法 | 请求 → 结果 | 所有权约束 |
| --- | --- | --- | --- |
| ToolGateway → RunManager | `begin_tool` | `BeginToolRequest` → `BeginToolResponse` | 同一业务事务核实准入并登记启动预留 |
| ToolGateway → ToolExecutor | `execute_tool` | `ToolExecuteRequest` → `ToolExecuteResponse` | 执行器只能执行已匹配的计划和预留 |
| RunManager → GraphAdapter | `advance_to_boundary` | `GraphAdvanceRequest` → `GraphResponse` | 区分新图、普通边界继续、完成候选后继续 |
| RunManager → GraphAdapter | `resume_wait` | `GraphResumeRequest` → `GraphResponse` | 消费匹配 checkpoint/interrupt/revision 的唯一意图 |
| RunManager → GraphAdapter | `apply_inputs` | `ApplyInputsRequest` → `ApplyInputsResponse` | 先固定批次写 checkpoint，再由 RunManager 确认水位 |
| GraphAdapter → HumanInteraction | `prepare_question` | `QuestionProposal` → `QuestionProposalResponse` | 运行时先按 [08](08-human-in-the-loop.md#question-protocol) 检查可回答性，再登记 ID、revision、到期策略与唯一等待名额 |
| ToolGateway → ApprovalService | `evaluate_policy` | `ToolPlan` → `PolicyResponse` | 策略判断不替代实际执行准入或用户决定 |
| RunManager → Conversations | `capture_context` | `ContextSnapshotRequest` → `ContextSnapshotResponse` | 固定来源消息和初始快照；引导使用追加日志 |
| GraphAdapter → ModelGateway | `generate` | `ModelStepRequest` → `ModelResponse` | Gateway 拥有预算和重试；图不执行供应商请求 |
| ModelGateway → ModelProvider | `request_once` | `ModelAttemptRequest` → `ModelResponse` | 每次只发起一个可计量的实际请求 |
| RunManager → ExecutionBackend | `capabilities` / `prepare` | 能力请求 / 准备请求 → 已核实能力 / 执行工作区 | 不得降级模式；准备阶段不得执行仓库代码 |
| ToolExecutor → ExecutionBackend | `start` | `ExecutionSpec` → `ProcessResponse` | 绑定 reservation、call、epoch 和策略后启动 |
| RunManager → ExecutionBackend | `stop` / `inspect` | `ProcessRequest` → `ProcessResponse` | PID、创建时间及后端身份共同识别进程 |
| RunManager → ExecutionBackend | `collect` / `dispose` | `WorkspaceLifecycleRequest` → 产物 / 清理证据 | 仅操作受管副本；先核实停止和必要证据 |
| ToolGateway → WorkspaceAdapter | `inspect_file` / `write_file` | 文件观察请求 / 单文件写请求 → 观察 / 写入事实 | 运行时拥有逐文件 journal，适配器不写业务库 |
| RunManager → BusinessUnitOfWork | `append_events` | `EventAppendRequest` → `EventAppendResponse` | 仅暂存同一事务内事件；事务提交后才发布 SSE |

`RunContext` 固定携带 `run_id/workspace_id/execution_epoch/context_revision/based_input_seq`。它用于关联，不是权限令牌；接收方仍须核对当前数据库事实。`ModuleError` 统一包含稳定错误码、有界摘要、可重投提示和证据引用。`retryable` 不授权重放工具或再次消费等待点。执行已经开始而结果未知时返回带未知事实的结果，不用普通参数错误掩盖副作用。

`GraphAdvanceRequest` 不含 interrupt 意图。`GraphResumeRequest` 显式使用互斥的 `approval_id/question_id`，普通 continuation 不能伪造成 answer/decision。`GraphBoundary` 是持久位置报告，不自动等于业务 `paused` 或 `succeeded`。`AppliedInputs` 返回 `checkpoint_saved`，不宣称业务水位已确认。

`ModelStepRequest.input_ref` 指向符合 `ModelInputBundle` 的不可变输入；完整响应引用符合 `ModelOutput`。输入中的每组 assistant 工具调用必须由对应 tool 结果闭合后，才能插入新的人类输入。未执行的旧计划使用 `not_executed` 及明确原因，不伪造成功。`ModelOutput` 只接受完整的 stop/tool_calls 结果；中断或 length 截断属于 partial 证据，不能形成可执行计划。供应商 ID 只用于该消息组关联，业务 call ID 仍由运行时分配。

记忆选择、输入组装和压缩行为见 [11](11-memory-context-compaction.md)。MemoryEntry、构建 manifest、摘要结构、purpose 分派和候选采用的图证据属于该文列出的待实现扩展；不得向冻结的闭合对象直接追加字段，也不能把文档中的逻辑字段视为已实现 schema。

节点之间的内部 TypedDict、父子图 I/O 投影与 StateGraph 构造见 [12](12-graph-state-typeddict.md)。这些设计类型不自动满足当前 v1/v2 schema；图状态和角色决策接入前仍须独立版本化、验证与迁移。

## 3. 六个工具

本节是已发布的六工具基线。十二项原生工具的目标目录和通用 Harness 见 [13](13-tool-harness.md#native-catalog)；工具重命名、regex、动态 MCP、通用 ToolRef 与后台资源尚未发布对应 schema，不能直接注入现有 v1/v2 模型或工具载荷。

| 工具 | 参数边界 | 恢复类别 | 权限要求 |
| --- | --- | --- | --- |
| `list_files` | 相对目录、是否递归、条数和可选游标 | `read_only` | 文件读取策略 |
| `read_file` | 相对文件、起始行、行数、可选原始字节 hash | `read_only` | 文件读取策略 |
| `search_text` | 相对范围、有界字面文本、大小写和条数 | `read_only` | 文件读取策略；首版不接收任意正则/参数 |
| `apply_patch` | 有序逐文件操作、存在状态、原始字节 hash、单文件 unified diff | `verifiable_write` | 审批、前像、journal、逐文件核实 |
| `execute_process` | 明确 argv 或解释器/版本/原始文本、相对 cwd、超时、输出上限 | `non_replayable` | 审批及进程树监管 |
| `git_observe` | status/diff_worktree/diff_index/head、路径、输出上限 | `read_only` | 已验收的 `git_observation_v1` profile |

路径统一使用工作区相对路径和 `/`；禁止路径穿越、绝对路径、Windows 设备名称及不明确的别名。此处的字符串规则只定义可接受输入，真实根、符号链接、junction、父目录和文件身份必须由适配器核实。补丁还须通过成熟的 unified-diff 解析器验证头部路径、编码与目标一致；此基线不实现补丁解析或写文件。

参数不能携带 `approved`、环境变量映射、后端选择、恢复类别或关闭 journal 的字段。`execute_process` 不把命令字符串猜测拆为 argv，显式 shell 记录解释器版本；环境由受信 `environment_profile_ref` 解析。工具限额是 v1 协议上限，生效值仍与 Run 策略取更严格者。规范 JSON、路径事实及策略摘要的计算必须由受信运行时完成，不信任模型自报的 hash。

`git_observe` 不接受模型附加的 Git 程序路径、`-c`、任意选项或解释器文本。只有实现通过[Git 观察 Profile](06-sandbox-security.md#git-observation)验收后才可发布该能力；配置、扩展或执行路径不能核实时拒绝。普通 Git CLI 不因工具名称成为只读。

`ToolResult` 必须绑定原 `call_id/tool_version`，其 `data` 再按注册工具校验。成功进程需要已停止且 exit code 为零的证据；它仍不等于需求验证通过。补丁 `partial` 保留已应用文件，`unknown` 保留未知证据，不能把部分应用标成完整成功。数据超限时转为受管 artifact，并真实标记 `truncated`；artifact ID/hash 不以本地任意路径替代。

## 4. 校验位置与运行时责任

```python
from contracts.modules_v2 import validate_module_request, validate_module_response
from contracts.tools import validate_tool_arguments, validate_tool_result

validate_tool_arguments(tool_name, tool_version, arguments)
validate_module_request("tools.execute", request)
# The trusted executor is invoked only after runtime admission.
validate_module_response("tools.execute", response, request=request)
validate_tool_result(tool_name, tool_version, result, call_id=call_id, arguments=arguments)
```

生产者在发出边界数据前、消费者在使用前调用对应校验。模型输入引用读取后调用 `validate_model_input`，完整输出在形成计划前调用 `validate_model_output`。通用 `validate()` 负责形状、类型、限额、格式和引用；专用校验器还核对工具类型、call/epoch/策略绑定、批次区间、模型消息组以及结果的内部一致性。

尚需后端实现并用集成测试证明的规则包括：外键归属、Session/Workspace 唯一占用、幂等回执事务、等待点唯一性、暂停与启动竞争、Run 准入、备份屏障、真实文件身份、进程树停止以及两个 SQLite 的恢复协调。schema 校验不能证明这些外部事实，也不能让任意字符串形式的 reservation 或 artifact 成为可信证据。

v2 的 `storage.append_events` 使用 event schema v2，其他未变化模块保留显式 v1 引用。`runtime_v2` 的输入确认和模型互斥仅检查传入的当前快照；调用方必须在同一业务事务核对同样的 CAS 条件并写事实/事件。旧 v1 读取仍用原入口，不自动补齐来源、profile 或 checkpoint 事实。

运行 `python -m contracts.check` 检查 schema 引用、目录、正反例、边界关联、迁移基线和测试。工具版本与其参数/结果/恢复语义共同冻结；改变已有工具的意义必须发布新版本，并重新取得审批和能力验收。API、事件、问题、工具和模块 schema 的发布检查共用同一基线机制，不单独复制版本判断。
