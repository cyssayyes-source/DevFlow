# 节点数据流、TypedDict 与 StateGraph 结构

版本：设计草案 v3。日期：2026-12-05。状态：类型与拓扑参考可检查，业务节点、事务和持久 GraphAdapter 尚未实现。

[10](10-runtime-dag.md) 拥有 Agent Loop 的业务流程，本文具体化节点读写、Python 类型和 StateGraph 连接；记忆与压缩继续遵循 [11](11-memory-context-compaction.md)。本设计不把 TypedDict 当作 JSON Schema，也不向已发布 v1/v2 载荷直接添加字段。

2026-12-07 补充：10 已明确 Plan-and-Execute、Executor 内部 ReAct 和关键交付 Reflection 的目标组合。本文现有类型、图和参考代码仍描述已定义的构图基线；新增交付 Reflection 的差异与接入门槛集中在[第 6.4 节](#reflection-mapping)，不是已完成的运行时能力。

## 1. 两种状态机分别负责什么

| 对象 | 所有者 | 表示什么 | 怎样改变 |
| --- | --- | --- | --- |
| Run 业务状态机 | RunManager / 业务 SQLite | queued、running、等待、恢复、取消及终态；pause_status 是独立控制维度 | 按 [02](02-runtime-state.md#run-lifecycle) 的事务、准入及终结协议提交 |
| LangGraph StateGraph | GraphAdapter / checkpointer | 当前执行节点、父子图调用栈，以及继续执行所需的身份、游标和事实引用 | 节点返回局部 update，由 checkpointer 持久保存 |

因此，不为 queued、running、paused 分别创建一套 LLM 节点；也不把 `state["status"] = "succeeded"` 当作成功提交。调度器先判断业务状态是否允许推进，再继续原图位置。图产生完成候选并停靠，图外排空写者、复核当前事实后才提交终态。

## 2. 类型和拓扑来源

| 文件 | 内容 |
| --- | --- |
| [graph_state.py](reference/graph_state.py) | 根状态、共享值对象、互斥决策、11 种图的独立输入/输出/内部状态 |
| [stategraph.py](reference/stategraph.py) | 11 种图的完整节点、普通边、条件边、子图调用点与静态边界；`build_run_graph` 使用真实 StateGraph 构造器 |
| [tool_harness.py](reference/tool_harness.py) | 通用工具定义/来源、Registry/Executor 端口、模型曝光映射、Hook、追踪及受管进程结果类型；规则归属见 [13](13-tool-harness.md) |
| [test_graph_design.py](reference/test_graph_design.py) | 类型引用、I/O 投影、拓扑、错误转移、操作边界及真实 LangGraph 编译检查 |

这些文件是设计参考，位于 docs，不是新增后端。构图器要求调用方提供真实业务节点、纯路由和输入输出映射；没有默认成功节点、模拟审批或隐式模型/工具实现。未提供的绑定直接报错。引用中的 ArtifactRef 对齐现有工具契约，其余新类型仍须发布对应 schema 和迁移策略后才能进入真实运行时。

<a id="state-shape"></a>

## 3. 根状态保存什么

根类型为 `RunState`，初次调用只输入 `RunInput`；`initialize_run` 完成全量初始化后，后续节点才能读取内部必需字段。子图内部的初始化/产出也遵守同一规则；TypedDict 的必填标记是静态约束，不负责在运行时填默认值。

| 根通道 | 类型 | 含义与写入边界 |
| --- | --- | --- |
| identity | RunIdentity | Run/Session/Workspace/thread、epoch、图版本和状态 schema 版本；来自可信启动/接管用例 |
| initial_context_ref / policy_ref | ArtifactRef | 原始快照与版本化 Loop 策略；不随角色切换重新选择 |
| execution_policy | ExecutionPolicySnapshot | Run 固定的权限预设、执行模式、策略版本/digest 和完整配置引用；与 Loop policy_ref 不同 |
| tool_catalog | ToolCatalogSnapshot | Run 固定的已审查工具目录、版本和摘要；实际定义/启停通过 Registry 核实 |
| frame | GraphFrame | 当前已确认输入、图水位、计划/步骤指针、消息/观察/验收快照及持久计数引用 |
| plan_readiness | plan / execute / finalize / blocked / invalid 或 None | inspect_plan 核实当前计划和依赖后产出，plan_route 只读该标签 |
| planning_result | PlanningResult 或 None | 已接受计划、问题提案或 needs_sync；规划 wrapper 写入，父图消费后清空 |
| step_result | StepResult 或 None | 步骤验收候选、重规划或 needs_sync；不是步骤已经 accepted |
| human_result | WaitResult 或 None | 唯一等待已消费或证实从未进入的撤回；不包含要再次追加的答案正文 |
| finalize_result | FinalizeResult 或 None | completion_candidate 或 needs_sync；不表示 Run 已成功 |
| completion | CompletionCandidate 或 None | 报告、验收及来源依据；新输入/证据失效时清空当前投影 |
| replan_reason_ref | ArtifactRef 或 None | 触发当前修订的固定原因和证据 |
| boundary | Boundary 或 None | 本次有界推进请求；具体 checkpoint 身份由图外存储完成后取得 |
| fault | Fault 或 None | failure / recovery_required / storage_fault 的诊断，不是新的 Run 状态 |

`GraphFrame` 是有界视图，不是完整业务数据库副本。它的 `identity`、`execution_policy`、`tool_catalog` 必须与根输入一致；接管 epoch 只能由恢复用例协调更新，节点不能自己递增。plan、step、消息、观察和验收集合保存稳定版本引用，不能把所有历史塞进列表。

### 3.1 输入水位必须分开

| 类型 | 表达的事实 |
| --- | --- |
| GraphInputCursor | 图已经写入哪个批次、水位和 revision；尚不证明业务已确认 |
| ConfirmedInput | RunManager 已确认的 applied_input_seq/context_revision 及确认回执 |
| InputBatch | 固定 batch_id、epoch、连续 seq 范围、旧水位、旧/新 revision、输入 hash 与原文引用 |

通常两个游标相等。`append_inputs_once` 后、图外确认前允许图游标领先；此时禁止模型组装和执行。`require_confirmed_batch` 核对同一 batch/epoch/hash/checkpoint 回执后才更新 confirmed。received_input_seq 是业务库当前事实，节点通过用例读取，不把 checkpoint 中旧副本作为“没有新输入”的证明。

`context_revision` 仅代表已确认人类输入版本。计划版本、工具观察、源有效性和压缩各有自己的版本/hash，不能拿一个 revision 代表全部变化。

### 3.2 决策依据、模型身份和工具身份

`DecisionBasis` 贯穿规划、actor、评估、报告与执行前提，包含 Run/epoch、ConfirmedInput、SourceGuard、plan/step 指针和 evidence_digest。`SourceGuard` 含 assembly_id、source_validity_digest 和 manifest_ref；即使 context_revision 没变，记忆纠正、删除、到期或证据失效也必须阻断旧结果。

`ModelRequest` 固定 role、model_step_id、expected_step_version、input_ref/hash、profile、输出 schema 与输出上限，以及 tool_catalog/tool_exposure_ref。曝光 artifact 绑定本次 provider_name 到 ToolRef 的映射和供应商 schema；工具描述/schema 和映射也参加输入 hash 与容量计算，不能独立热更新。单次 attempt 身份由 Gateway 登记；失败重试不修改原 step 输入，格式反馈或重新组装产生新 step。`DecisionSource` 把采纳的角色结果绑定 model_step_id、attempt_id、response_ref 和完整 basis。

这些业务身份、hash 和来源绑定由受信运行时补齐并验证，模型不能自行声明可信的 call/step、已批准或已完成标记。内部 ModelCallOutput 也不是现有供应商线协议的 ModelOutput。

`PlannedCall` 记录业务 call_id、provider_call_id、ordinal、ToolRef、参数引用/hash、文件前提、策略摘要及 basis。ToolRef 绑定开放命名空间的 tool_id、版本、定义摘要和引用，替代写死六种工具的 Literal；模型原始名字必须经该 model_step 固定曝光映射解析，不能让模型自报可信 ToolRef。`ToolGroup` 记录一组最多六个调用、原 assistant 消息、next_ordinal 和结果引用；provider_call_id 不能替代业务 call_id。目录工具总数与每组调用数是独立限额，任何结果引用都不能替代实际启动预留和审批绑定。

### 3.3 互斥输出用标签联合

| 输出 | 允许分支 |
| --- | --- |
| PlannerDecision | plan_proposal / ask_question |
| ActorDecision | tool_calls / ask_question / step_candidate / replan_request |
| EvaluationDecision | accept_step / continue_step / replan / ask_question |
| ModelOutcome | accepted / retry_wait / stale / unavailable |
| ContextOutput.context_result | ready / needs_sync |
| PlanningResult | plan_accepted / ask_question / needs_sync |
| StepResult | accept_step / replan_request / replan / needs_sync |
| FinalizeResult | completion_candidate / needs_sync |
| CompactionOutput.compaction_result | ready / unavailable / needs_sync |
| ToolPolicyDecision | allow / require_approval / deny；allow 必须携带策略或人工授权来源 |
| ToolPolicyResult | 上述三种权限决定，或 stale / fault 控制结果 |

例如 ActorDecision 的 tool_calls 分支有 group，step_candidate 分支有 candidate_ref；不会用 `action: str` 配十几个可空字段表示所有情况。每个 role 必须验证其专属 union，不能因为 RoleDecision 总联合包含某种输出，就允许 reporter 返回工具计划。

`ModelOutcome.unavailable` 只表示本地 attempt 已处置、计量已登记且没有可用决策的已知失败；普通角色通常提交确定失败，compactor 可按 11 回退。运行中未知工具副作用、存储故障和无法核实的写者不属于这个普通结果，由控制故障通道处理。

ResumeIntent 另外拆成 QuestionResumeIntent 和 ApprovalResumeIntent：前者仅 answer/withdraw 且绑定 QuestionWait，后者仅 decision/refresh/withdraw 且绑定 ApprovalWait。不能组合出“给审批提交答案”或“给问题刷新批准”的非法状态。

## 4. 节点之间实际流转的数据

<a id="edge-payloads"></a>

边传递的是当前 state 的已声明通道；节点不逐边发送任意 payload。节点返回 update 后，LangGraph 先合并，再把下一节点所声明的输入视图交给它。下表列出关键流转，完整边集合以 stategraph.py 为准。

| 流转 | 上游产出 | 下游读取和校验 |
| --- | --- | --- |
| initialize_run -> InputSyncGraph | GraphFrame、固定初始引用和 ExecutionPolicySnapshot、空结果通道 | 身份、原图位置、业务/图水位、旧消息组及策略快照归属 |
| prepare_input_batch -> append_inputs_once | InputBatch | 原批次身份、范围、epoch、预期旧水位；重入复用 |
| append_inputs_once -> 图外确认 -> require_confirmed_batch | 新 GraphInputCursor、checkpoint 证据 | 业务确认回执与原批次逐项匹配；随后才产出 SyncResult |
| InputSyncGraph -> inspect_plan -> plan_route | 更新后的 frame、失效原因、plan_readiness | CHECK 节点核实计划/依赖/验收，纯路由只读有限标签 |
| ContextGraph -> ModelCallGraph | ContextReady.model_request | input_ref/hash、role/schema、basis、profile 与容量；实际预留再次准入 |
| prepare_model_step -> request_once | 原 model_step 和固定 ModelRequest | 新 attempt 与预算预留；不是重新建立逻辑步骤 |
| request_once -> 角色校验 | ModelOutcome.accepted.decision | 正确角色 union、唯一采纳、当前 basis 及引用归属 |
| planner -> validate_plan -> accept_plan_revision | PlanProposal、校验依据 | DAG 无环、目标覆盖、验收条件及能力；保存 PlanPointer |
| select_ready_step -> StepAgentGraph | 指定计划版本与 StepPointer 的 frame | 前置验收仍适用，首版只选一个 ordinal 最小的就绪步骤 |
| actor -> ToolCycleGraph | ToolDecision.group | 所有 call 的 ID/参数、ordinal、完整消息关联与来源依据 |
| validate_call -> 条件路由 / 审批子图 | ToolPolicyResult；require_approval 才携固定审批请求 | ApprovalWait.permission_binding 绑定原 call/参数/目标/前提/策略/basis，不能批准一组未来任意动作 |
| allow -> reserve_tool_start -> execute_one_tool | ToolAllowed.authorization、current_call，准入后 reservation_ref | 核实自动策略证据或真实人工批准；原子准入成功后才启动 |
| execute_one_tool -> persist_tool_observation | 原始 tool_result_ref 与停止/文件证据 | 真实 call/version、确定性、状态、覆盖及 journal；unknown 交恢复 |
| ToolCycleGraph -> record_observation | 闭合组、messages_ref、observations_ref、失效引用 | 更新运行时观察/证据与持久计数，再构建新 frame |
| actor 候选或进度触发 -> EvaluationGraph | StepCandidate 或 progress_limit、当前证据 frame | 必需条件、候选引用和证据适用性；不自行执行测试 |
| EvaluationGraph -> accept_step | AcceptStep.acceptance_ref 与 DecisionSource | 父级事务再次核对 plan/step、输入、源有效性和验收证据 |
| reporter -> stage_completion | FinalReport 和实际全局验收事实 | 报告不能覆写验证状态；保存 CompletionCandidate |
| completion_boundary -> 图外终结 | 候选、当前边界、待执行 completion_gate | 排空真实写者与预留后 CAS 提交；先收到引导则继续原 gate |
| await_human -> record_wait_consumption | 原 interrupt 返回的 ResumeIntent | wait ID/revision、checkpoint/interrupt 及唯一 intent 匹配 |
| recheck_wait_entry -> before_wait | 当前业务等待事实和 wait_route | 静态停靠后重新读取；按 08 仲裁进入派发与未进入撤回，路由不执行查询 |
| await_human -> settle_unentered_wait | entry_outcome=withdrawn_unentered | 仅接受旧驱动/写者已停止且原等待从未进入的受信证据，不能跳过已有 interrupt |
| CompactionGraph -> ContextGraph | ready/unavailable/needs_sync 与原 cursor | 恢复 return_role/return_request_ref；不把摘要当 actor 决策 |
| link_compaction_adoption -> 图外确认 -> require_adopted | 固定任务/新输入/摘要关联的 checkpoint 证据 | ready 与图引用、adopted 分阶段；确认后才能返回 ModelRequest |

不跨边传递 SDK response 对象、凭据、数据库连接、进程句柄、协程、完整日志或异常堆栈。报告大文本、补丁、原始输出与完整计划正文保存在受管 artifacts，引用读取后仍校验正文及归属。

### 4.1 条件边的有限结果

`plan_route` 返回 plan / execute / finalize / blocked / invalid。blocked 有具体原因且受重规划上限约束；invalid 进入控制故障。有效人工等待由原等待子图和 RunManager 停靠，不通过“没有 ready step”猜测全部完成。

其他路由只读上游已经持久化/校验的标签和事实，不调用模型、不读写数据库、不生成 ID、不修改计数。StepResult 的 replan_request/replan 在父级路由统一映射为 replan，其原始来源和原因仍保留。模型 retry_wait 是 ModelCallGraph 内部继续位置，不是父图可以消费的角色决策。

如果选择分支需要读取计划正文、验收记录或计数，必须由前置 CHECK/STATE 节点读取并产出路由标签；不能让条件边解引用 artifact。内部状态为这些结果声明专用通道：

| 前置节点 | 路由读取的状态通道 |
| --- | --- |
| inspect_plan / check_step_basis | plan_readiness / basis_status |
| inspect_pending_inputs / require_confirmed_batch | pending_input_status / confirmation_status |
| verify_context_basis / validate_and_bound_input | basis_status / capacity_result |
| freeze_model_input | adoption_required |
| validate_plan / validate_final_report | plan_validity / report_validity |
| validate_call / recheck_after_wait | policy_result.kind / wait_basis |
| validate_tool_result / persist_tool_observation | result_certainty / group_route |
| record_observation | progress_result，同时更新 frame.loop 的已确认计数引用 |
| recheck_wait_entry | wait_route |
| await_human | entry_outcome、resume_intent；真实消费与未进入撤回互斥 |
| verify_run_completion / validate_summary | completion_basis / summary_validity |

角色调用 wrapper 保留 model_outcome，并仅在 accepted 时投影相应 decision；stale/unavailable 不能依靠“decision 为空”猜测。

## 5. update、合并与父子图映射

<a id="state-updates"></a>

首版同 Run 串行，每个 superstep 只有一个业务分支。所有通道使用默认 LastValue 替换语义，暂不设置 `operator.add` 或 messages 自动追加 reducer。没有读取全量历史和复制父 state 的需要。

| 更新对象 | 规则 |
| --- | --- |
| 标量/游标 | 返回新值；运行时验证版本单调与预期旧值，不能仅依赖 TypedDict |
| frame | 父 wrapper 或父 STATE 节点构造新的完整 GraphFrame；嵌套字典不会自动深合并 |
| 消息/观察/计划集合 | 业务模块按稳定 ID 幂等保存，节点替换集合版本引用；重放不重复追加 |
| 计数 | runtime 用稳定动作 ID 登记一次并返回 LoopView；节点/wrapper 不做 `+= 1` |
| 临时结果 | 生产者写入，父消费者处理后显式置 None；省略 update 字段表示保留旧值，不表示清空 |
| 终态与授权 | 不写入图通道作为权威；需要时调用所属 runtime 用例核实 |

RunUpdate 是根节点的局部更新类型，允许只返回 frame 或某个结果槽。各子图节点同样只返回自己拥有的通道；不能返回未经校验的任意 dict。后续实现应为节点端口提供更窄的参数/update 注解，并对保存前的数据做 schema、大小和跨字段校验。

例如消息/观察更新返回新的 frame 引用，不能把 `{"frame": {"messages_ref": ...}}` 当成只修改嵌套字段；那会覆盖掉 frame 的其他键。需要清除旧候选时必须在同次 update 中显式写 `completion=None` 和对应的旧结果槽为 None。

### 5.1 子图输入输出

| 子图 | 输入类型 | 输出类型 | 父级映射 |
| --- | --- | --- | --- |
| InputSyncGraph | InputSyncInput(frame) | InputSyncOutput(sync_result) | frame=sync_result.frame；消费失效原因 |
| ContextGraph | ContextInput(frame, role, request_ref) | ContextOutput(context_result) | ready 提取 ModelRequest；needs_sync 返回上级，不请求模型 |
| ModelCallGraph | ModelCallInput(model_request) | ModelCallOutput(model_outcome) | 只 accepted 映射为当前角色 decision；stale 回同步 |
| PlanningGraph | PlanningInput(frame, replan_reason_ref) | PlanningOutput(planning_result) | 根图保存结果，再按标签更新计划或提问 |
| StepAgentGraph | StepInput(frame) | StepOutput(frame, step_result) | 保存更新后的引用与步骤候选；父级决定验收 |
| ToolCycleGraph | ToolCycleInput(frame, group) | ToolCycleOutput | record_observation 处理闭合消息、观察和失效引用 |
| HumanInteractionGraph | HumanInput(frame, request_ref) | HumanOutput(wait_result) | 问题回 InputSync，审批回原 call 重查；不重复追加答案 |
| EvaluationGraph | EvaluationInput(frame, trigger, candidate_ref) | EvaluationOutput(evaluation) | accept/continue/replan/question/needs_sync 分别路由 |
| FinalizeGraph | FinalizeInput(frame) | FinalizeOutput(finalize_result) | 保存完成候选或重新同步 |
| CompactionGraph | CompactionInput(frame, cursor) | CompactionOutput(compaction_result) | 原 ContextGraph 按 cursor 恢复角色及选择过程 |

候选引用仅在 trigger=step_candidate 时必需；progress_limit 不伪造候选。step.plan 必须与 frame.plan 相同，next_ordinal 必须在调用组范围内，引用/hash/归属必须匹配。CompactionCursor.phase=checkpoint_linked 是图本地进度，业务任务此时仍为 ready，不能当作新业务状态。

wrapper 必须只做输入投影、调用原子图实例和输出投影。它可能因动态 interrupt 重入，因此不能生成 ID、计数、追加消息、创建审批或执行工具。恢复使用父 thread + checkpoint namespace + task/调用实例；这些位置从 GraphAdapter/框架取得，不由业务节点猜字符串。namespace/task 不混进对外 v1 GraphPosition。

## 6. 完整 StateGraph 的连接

<a id="whole-stategraph"></a>

根图正常路径如下；每个双边框节点对应 reference 中真正编译的子图。控制面始终先于业务图派发。

```mermaid
flowchart TD
    RM[RunManager 检查控制与执行权] --> INIT[initialize_run]
    INIT --> SYNC[[InputSyncGraph]]
    SYNC --> INSPECT[inspect_plan]
    INSPECT --> ROUTE{plan_route}
    ROUTE -->|plan| PLAN[[PlanningGraph]]
    PLAN -->|plan_accepted / needs_sync| SYNC
    PLAN -->|ask_question| HUMAN[[HumanInteractionGraph]]
    HUMAN --> SYNC
    ROUTE -->|execute| SELECT[select_ready_step]
    SELECT --> STEP[[StepAgentGraph]]
    STEP -->|accept_step| ACCEPT[accept_step]
    ACCEPT --> SYNC
    STEP -->|replan| REPLAN[record_replan_reason]
    ROUTE -->|blocked| REPLAN
    REPLAN --> SYNC
    STEP -->|needs_sync| SYNC
    ROUTE -->|finalize| FINAL[[FinalizeGraph]]
    FINAL -->|needs_sync| SYNC
    FINAL -->|completion_candidate| BOUNDARY[completion_boundary]
    BOUNDARY --> PARK[停在 completion_gate 之前]
    PARK -->|新引导被接受且允许推进| SYNC
    PARK -.->|图驱动与写者已排空| COMMIT[RunManager 终态事务]
    ROUTE -->|invalid| FAULT[控制故障 / 保留原位置]
```

首次进入才使用 START/initialize_run，恢复不是重新走初始化。root 不注册通往 END 的业务边。completion_gate 仅在新输入/完成候选失效且 RunManager 允许继续时执行，随后回 InputSync；成功提交后不再驱动图补一个 END。

### 6.1 构图方式

reference 使用 GraphSpec 表达连接，再统一调用实际 SDK：

```python
graph = StateGraph(
    spec.schema,
    input_schema=spec.input_schema,
    output_schema=spec.output_schema,
)
graph.add_node(node_name, application_node_or_child_wrapper)
graph.add_edge(START, spec.entry)
graph.add_edge(source, target)
graph.add_conditional_edges(source, deterministic_route, finite_path_map)
compiled = graph.compile(
    checkpointer=root_checkpointer_or_inherited,
    interrupt_before=list(spec.before),
    interrupt_after=list(spec.after),
    name=spec.name,
)
```

上面说明构造方式，不是省略节点的实现；完整节点名、路径标签和调用点都在 stategraph.py 的 SPECS 中。`build_run_graph` 递归编译每个调用点，要求注册 `<GraphName>.<node>`、`<GraphName>.<route>`，通过 wrap 工厂绑定该调用点的纯 I/O 映射。模型角色也在调用点映射中固定，不由模型正文选择。

根图使用持久 checkpointer；子图 compile(checkpointer=None) 表示继承父 checkpointer、每次调用独立位置，不是显式关闭持久化。编译引用示例中的 InMemorySaver 仅用于测试，不可作为生产恢复存储。应用服务通过节点工厂闭包或框架 Runtime context 注入，不能放进 State。

### 6.2 StepAgentGraph 内层

`sync_inputs -> check_step_basis -> step_basis -> ContextGraph(actor) -> ModelCallGraph(actor)`，随后根据 ActorDecision 分流：

| 分支 | 路径 |
| --- | --- |
| tool_calls | ToolCycleGraph -> record_observation -> 同步下一轮或 EvaluationGraph |
| ask_question | HumanInteractionGraph -> InputSyncGraph -> 重新核对当前步骤 |
| step_candidate | EvaluationGraph -> 验收候选 / 继续当前步 / 重规划 / 提问 |
| replan_request | 返回父 RunGraph，记录原因并修订计划 |
| stale/needs_sync | 返回父图先同步输入和计划 |

EvaluationGraph 只产生提案，父图 accept_step 才做业务验收事务；reporter 不参与步骤验收。ToolCycleGraph 按 ordinal 串行，每个 call 单独判定权限，必要时审批，再预留/执行；未执行余项闭合后才接新输入。模型、工具失败与 unknown 不能被 step_candidate 覆盖。

<a id="tool-permission-flow"></a>

### 6.2.1 三档权限共用一个 ToolCycleGraph

三档行为由 [06 权限规则](06-sandbox-security.md#permission-presets) 拥有，不为每个预设复制一套图。`PermissionPreset` 是用户配置，`ToolPolicyResult.kind` 是当前具体调用的判定；两者不能直接等同。例如 ask 下普通读取可 allow，allow 下硬限制仍 deny，专项操作仍 require_approval。

```mermaid
flowchart TD
    CALL[select_call] --> CHECK[validate_call]
    SNAP[frame.execution_policy 与当前可信事实] --> CHECK
    CHECK --> ROUTE{policy_result.kind}
    ROUTE -->|allow| RESERVE[reserve_tool_start / begin_tool]
    ROUTE -->|require_approval| WAIT[[HumanInteractionGraph]]
    ROUTE -->|deny| DENY[record_not_executed]
    ROUTE -->|stale| CLOSE[close_unexecuted_calls]
    ROUTE -->|fault| FAULT[report_control]
    WAIT --> RECHECK[recheck_after_wait]
    RECHECK -->|valid| CHECK
    RECHECK -->|stale| CLOSE
    RECHECK -->|fault| FAULT
    RESERVE --> EXEC[execute_one_tool]
    EXEC --> RESULT[validate_tool_result]
    RESULT -->|known| SAVE[persist_tool_observation]
    RESULT -->|unknown| FAULT
    DENY --> SAVE
    SAVE --> NEXT{group_route}
    NEXT -->|next| CALL
    NEXT -->|stale| CLOSE
    NEXT -->|closed| VERIFY[verify_message_group]
    CLOSE --> VERIFY
```

| 类型/通道 | 保存的内容与约束 |
| --- | --- |
| ExecutionPolicySnapshot | policy_id/version、preset、execution_mode、execution_policy_digest、snapshot_ref；正文保存范围、工具/规则版本和限额，创建时由可信 runtime 固化 |
| ToolPermissionBinding | call/完整 ToolRef、arguments_hash、真实目标身份 hash、前提 hash、execution_policy_digest、DecisionBasis；各字段来自已核实调用，不信任模型自报 |
| ToolPolicyResult | allow / require_approval / deny 的绑定与原因证据，或 stale / fault 控制结果；替换旧的裸标签，不另存一份可能冲突的 allowed 布尔值 |
| ToolAllowed.authorization | PolicyAuthorization(kind=policy, decision_ref)，或 ApprovalAuthorization(kind=approval, approval_id/revision/binding_hash/decision_ref/expires_at)；两者互斥 |
| ToolApprovalRequired.request_ref | 固定调用的审批请求引用；不是已经批准，具体等待 ID/revision 经原 prepare_wait 协议创建 |
| ApprovalWait.permission_binding | 当前审批的调用绑定，必须与 wait.call_id、wait.basis、current_call 和请求正文一致 |

`ToolPermissionBinding` 保存调用绑定的组成字段；人工审批的 `binding_hash` 另外覆盖 02 要求的审批 revision 和 expires_at，不能拿参数 hash 代替。自动授权不制造 ApprovalAuthorization；专项操作也不能用 PolicyAuthorization 替代人工批准。上述类型是图内部设计，不是将新增字段直接传入现有 `PolicyDecision` 闭合 schema。

`tool_policy` 只读取已保存的 `policy_result.kind`，分支标签直接对齐 allow / require_approval / deny / stale / fault；未初始化结果不能默认 allow。审批的 decision/refresh/withdraw 消费后均回原调用核实，deny 决策不得因重新进入 validate_call 又创建同一 call 的新等待。处理 next call 前清空旧 policy_result、wait_result 和 reservation_ref，防止复用上一调用的授权。

根 RunInput 和 GraphFrame 均携同一快照；InputSync、角色切换、压缩及恢复不得覆盖它。Context Builder 只能把权限的有界说明当作模型信息，实际执行仍从可信快照和业务库核实。预留前的静态边界之后，`begin_tool` 再次检查策略、授权、暂停/取消、输入水位和 epoch；checkpoint 中的 ToolAllowed 不是执行凭证。新增状态字段和分支标签需要新的 graph_version/state_schema_version，旧 checkpoint 不猜补权限，按恢复兼容协议处理。

通用 Registry、schema、MCP 与处理器按 [13](13-tool-harness.md) 接入同一 ToolCycleGraph，不为十二个工具逐个增加节点。当前拓扑仅允许完整前台操作；后台资源存在时的新执行段/安全边界仍待扩展，不能直接把 process_started 当作现有完整工具成功结果。

### 6.3 ContextGraph 和压缩

`load_confirmed_sources -> verify_context_basis -> select_role_material -> compose_model_input -> validate_and_bound_input`。容量路由明确返回 ready / compact / stale / fault，不总是沿线性成功路径走。

ready 后冻结输入；compact 时先固定 CompactionCursor，再进入 CompactionGraph 的独立 ModelCallGraph(compactor)。候选 ready 后回原角色重新组装，固定新输入/step 关联，写图引用并等待图外 adopted 确认，最后返回 ContextReady。摘要 unavailable 时保留原证据、记录本轮已尝试压缩并做确定性降级；仍超硬上限则失败，不能循环再收费。stale 回输入同步。

构图器默认 `enable_model_compaction=False`：先支持确定性裁剪，不能因提供设计类型就提前启用收费摘要。后续启用时必须同时提供专用角色 schema、真实业务节点和 11 的持久发布/恢复实现。summary_input 直接选有界来源，不再递归进入会触发压缩的 ContextGraph。

<a id="reflection-mapping"></a>

### 6.4 Reflection 的目标映射与基线差异

Reflection 的触发、质量规则和失效语义由 [10 第 6 节](10-runtime-dag.md) 拥有。当前 StepAgentGraph 就是子任务 Executor；actor 在其内部进行 ReAct，EvaluationGraph 的 evaluator 承担步骤候选审查。复用这一角色和 ModelCallGraph，不新增同职责模型角色，也不让反思节点直接调用工具。

| 位置 | 当前基线 | 目标增量与版本要求 |
| --- | --- | --- |
| 步骤交付 | StepCandidate/progress_limit -> EvaluationInput -> EvaluationDecision | 关键里程碑附固定审查清单；沿用 accept_step/continue_step/replan/ask_question，返回父级复核后才验收 |
| 最终交付 | FinalizeGraph 校验 FinalReport 后直接 stage_completion；没有交付范围的 Reflection | validate_final_report -> delivery_reflection -> validate_review -> stage_completion，只有 pass 允许候选持久化 |
| 范围与结果 | EvaluationInput 和 AcceptStep 绑定当前步骤；不能解释成全局审查 | 新版 ReviewRequest 绑定 step/milestone/delivery 及对象；交付 ReviewDecision 区分 pass、revise(work/report)、replan、ask_question |
| 父级路由 | FinalizeResult 仅 completion_candidate/needs_sync | 增加显式交付问题及返修映射；工作缺陷先持久登记、使相关验收失效再返外层，避免全 accepted 的重复 finalize |
| 图状态 | 当前 frame、DecisionBasis、模型来源与循环账本 | ReviewRecord 保存目标/hash、basis、来源、发现、判定、审查与返修轮次；引用与归属均由运行时绑定 |
| 持久恢复 | 原模型 step、调用实例和边界原位恢复 | 同一固定审查对象复用已采纳结果；新对象或依据变化废止旧通过记录，不能靠恢复清零或重新收费 |

交付审查输入必须包含原始要求、实际候选与差异、全局验收事实和未解决发现，不能只看 reporter 的自述。报告问题回 reporter，工作问题回 Executor 或 Planner；重写报告、工具修改或新输入后，旧审查记录不得支持新交付。

reference/stategraph.py、reference/graph_state.py 和后端目前都没有独立的交付 Reflection 调用点。后端基础流程采用角色路由，现有设计类型不能据此声称全部独立子图已实现；机器/人工验收事实的完整消费也仍有接入限制。此增量只在设计中明确，未修改冻结 agent/context/role-output schema、状态类型、构图器或在开发的后端。

接入须发布新的范围化输出及内部端口契约、更新 graph_version/state_schema_version，并定义旧 checkpoint 的恢复兼容策略；现有 evaluator 输出 union 不能直接增加交付 pass。需要新增有意义的回归：必需审查无绕过路径、返修反馈回正确角色、修改后旧 pass 失效、同对象恢复不重复模型请求、审查失败/超限不自动通过，以及原完成/写者屏障继续成立。现有图编译测试通过仅证明旧构图，不能算这些新增场景已验证。

## 7. 怎样在节点间停下来

<a id="graph-boundaries"></a>

static interrupt 用来结束一次有界推进，dynamic interrupt 用来取得人工输入。两者都不是 Run 终态；GraphAdapter 必须识别停靠原因，不能把所有 `__interrupt__` 都显示成待回答。

| 位置 | 静态边界/动态行为 | 图外必须做什么 |
| --- | --- | --- |
| 模型准备完成 | interrupt_before request_once | 核实原 step 与输入引用已持久；下一段重新准入 |
| 一次模型 attempt 收尾 | interrupt_after request_once | usage/响应收尾，核实 checkpoint；暂停或新输入优先于后续决策 |
| 模型退避 | interrupt_before retry_gate | 等 retry_at 后才派发，不在节点 sleep；重试原 step |
| 工具准备执行 | interrupt_before reserve_tool_start | 允许推进后把预留、物理启动和收尾当作当前完整操作 |
| 完整工具调用结果已存 | interrupt_after persist_tool_observation | 本次段结束，下一 call 另行准入；不在补丁文件之间暂停 |
| 人工等待准备完成 | interrupt_after prepare_wait | 尚不是待回答；下一任务固定为 recheck_wait_entry，重读业务事实并仲裁后才决定进入 await_human |
| 真实人工 interrupt | await_human 内动态 interrupt | 核实原位置后发布 pending；唯一 ResumeIntent 才能恢复消费 |
| 输入已写图 | interrupt_after append_inputs_once | B CAS 确认原批次，再允许 require_confirmed_batch |
| 压缩采用引用已写图 | interrupt_after link_compaction_adoption | 核实候选/输入/图关联并确认 adopted，再推进 require_adopted |
| 完成候选 | interrupt_before completion_gate | 排空驱动器、写者、预留，仲裁终结和新输入；不先进入 root END |

静态边界可以多停一次，不承诺“一次派发一定调用模型”。重复命中同一 before 边界时继续原 task，不能重新调用父 wrapper 来创建新实例。编译通过不证明这些跨子图静态/动态 interrupt 与真实驱动器的组合已经实现，仍需锁定版本后验证运行。

等待进入的并发规则由 [08](08-human-in-the-loop.md#wait-protocol) 拥有。recheck_wait_entry 是读取业务事实并登记进入派发的受信节点，不是纯路由；它与 await_human 之间不再主动静态停靠。checkpoint 或崩溃仍可能分隔两节点，因此进入派发记录不能代替真实 interrupt 证据。await_human 的 entry_outcome 仅由原 interrupt 消费或受信未进入核实产生；已有 interrupt 的恢复路径保持原位调用，不能按最新问题状态短路。新增节点和通道必须更新 graph_version/state_schema_version，旧 checkpoint 不按节点名猜迁移。

`report_control` 是控制故障通道：实际实现先保存证据，再抛出 GraphAdapter 可识别的控制异常；不能返回正常成功输出。拓扑另加静态停靠自边作为错误实现意外返回时的防线，RunManager 不自动派发这条边。即使旧图无法继续，仍可按 02 安全取消/失败。

LangGraph 的 `get_graph()` 绘图器可能为循环补可视化 END 提示；是否注册了业务结束边应检查 builder.edges/条件映射，不能从绘图器推导的提示边推断 Run 已终结。

## 8. 校验和实现门槛

TypedDict 只检查 Python 静态结构；Literal 不在运行时拒绝非法值。真正实现前仍须补 JSON schema、归属/hash/大小校验、计划 DAG、互斥分支、必需证据门、来源有效性守卫、固定批次确认和节点写通道检查。图状态 schema、graph_version 与 API/事件版本独立演进；不能给旧 checkpoint 猜补身份或审批。

设计检查入口，不需要模型密钥，不运行工作区工具：

```powershell
.\.venv-contracts\Scripts\python.exe -m unittest docs.design.reference.test_graph_design -v
```

真实 SDK 编译检查需另建临时环境并安装 LangGraph，不修改 contracts 的依赖。此次验证组合为 Python 3.13、LangGraph 1.0.4、langgraph-checkpoint 3.0.1、langchain-core 1.9.1；类型与构图参考均通过 mypy 1.18.2 的 strict 检查。这个组合是设计检查记录，不是生产依赖锁定；上线前固定完整依赖集合并完成兼容性和安全评审。

检查证明类型引用、图 I/O 通道、边和条件映射合法，以及真实 SDK 能编译所有子图；不证明 CAS、SQLite/checkpointer 原子性、模型/工具执行或恢复已经实现。业务节点在编译测试中禁止执行。等待回归另用真实 SDK、内存 checkpointer 与受控节点桩验证：准备后停靠期间撤回/到期不进入 interrupt，正常回答和已进入后的撤回消费原位置，以及已核实未进入的恢复分支；这些桩不构成业务数据库并发验证。既有契约仍运行 `python -m contracts.check`，两种检查不能互相替代。

接入 GraphAdapter 前必须补原型：父子图原位恢复、一次派发最多一个外部操作、静态边界与真实人工 interrupt 区分、预留后暂停/取消、输入 G 已写 B 未确认、摘要 ready/linked/adopted 崩溃窗口、完成候选与新输入竞争、错误路径不返回正常结果，以及进度计数重放不重复。
