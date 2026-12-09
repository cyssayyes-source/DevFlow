# 分层 Agent Loop 与运行时图设计

版本：设计草案 v3。日期：2026-12-07。状态：目标流程设计；现有构图参考和后端已包含基础编排，本文新增的交付 Reflection 尚未接入运行时。

采用 **Plan-and-Execute 外层循环 + Executor 内部 ReAct + 关键交付前 Reflection**。Planner 维护目标、依赖、验收条件和计划版本；每个子任务的 Executor 对应 StepAgentGraph，由 actor 围绕当前步骤反复组装上下文、选择动作、调用工具、观察结果。Reflection 检查候选产物与证据，决定通过、返修、重规划或提问；最终答复也必须经过交付 Reflection 才能成为完成候选。

| 层次 | 图中位置 | 负责的决定 |
| --- | --- | --- |
| Plan-and-Execute | RunGraph + PlanningGraph | 当前目标、就绪步骤、依赖推进、计划修订；不能通过删掉失败步骤降低验收要求 |
| Executor / ReAct | StepAgentGraph：CTX -> LLM actor -> ROUTE -> TOOL -> observation -> CTX | 当前子任务的实际动作；工具和权限仍经原 Gateway |
| Reflection | 步骤验收处的 EvaluationGraph，以及 FinalizeGraph 内的交付检查调用点 | 审查正确性、要求覆盖、变更影响、测试缺口和交付说明；不直接执行工具或提交终态 |

Reflection 是现有 evaluator 的质量审查职责，不新增同职责的 LLM 角色。步骤级调用保留 EvaluationGraph 名称；交付级复用其上下文与模型调用机制，但需要新的范围化审查契约和图连接，不能把现有 accept_step 输出直接当作交付通过。

生命周期与准入以 [02](02-runtime-state.md) 为准，工具以 [04](04-tool-file-protocol.md) 为准，模型以 [05](05-model-protocol.md) 为准，等待与输入以 [08](08-human-in-the-loop.md) 为准，已发布接口见 [09](09-module-contracts.md)。本文规定图的组织和待补契约，不修改冻结的契约 v1，也不另建业务状态机。

## 1. 三种图与节点类型

| 图 | 含义 | 是否有环 |
| --- | --- | --- |
| 计划依赖 DAG | 本次计划中哪些步骤依赖哪些已验收结果 | 无环，提交前做拓扑校验 |
| LangGraph 运行时图 | 规划、执行、观察、评估、重规划与人工等待 | 有受控回边，完整 Agent Loop 不是 DAG |
| 一次有界推进的展开图 | 从原持久位置推进至下一安全边界 | 不回放过去的实例；最多一个实际模型 attempt 或一个完整工具 call |

图中使用以下前缀。颜色不承担类型含义；菱形始终是确定性路由，双边框表示编译子图。

| 前缀 | 含义 | 职责与限制 |
| --- | --- | --- |
| `CTX` | 确定性上下文组装 | 读取受管快照、已确认输入和证据，选择消息；不隐式调用模型或工作区工具 |
| `LLM` | 模型请求节点 | 经 ModelGateway 请求并取得结构化输出；不直接执行工具或提交计划/终态 |
| `ROUTE` | 条件边函数 | 按已核实结果返回有限枚举；不调用模型、不写库、不重试外部操作 |
| `CHECK` | 确定性校验 | 检查 schema、引用、依赖、证据和策略；不从文字推断授权 |
| `TOOL` | 实际工具执行 | 经 ToolGateway 执行一个已准入 call；读文件和运行测试也属于工具 |
| `STATE` | 事实或图状态更新 | 经所属模块幂等提交计划、观察、候选或引用；不直接连接 SQLite |
| `WAIT` | 人工等待 | 固定位置调用 interrupt；本身不创建问题、不执行工具、不追加答案正文 |
| `CONTROL` | 运行控制边界 | 检查准入、报告持久边界、让出驱动；停靠不等于 Run 终态 |
| `SUBGRAPH` | 编译子图 | 独立输入、输出、内部状态和恢复位置；不是普通函数的装饰性分组 |
| `INPUT / OUTPUT` | 系统外部输入输出 | 平行四边形表示用户提交或可见结果；不是 LangGraph 执行节点 |

`B` 为业务事务，`G` 为图/checkpointer 持久写入，`A` 为不可变 artifact。`B -> G -> B` 是可恢复协议，不是跨库原子事务。checkpoint 保存执行位置；工具结果、计划、最终候选等业务持久化各有明确节点，不能把两者混为“结果持久化”。

## 2. 总图与编译层次

### 2.1 用户输入与输出总图

用户输入从客户端经 API 进入，输出经 HTTP 回执、SSE/快照和产物查询返回。下图明确系统边界；RunGraph 内部在下一图展开。这里的实线表示请求/数据流，虚线表示运行控制或持久事实通知，均不等于图内部的节点跳转。

```mermaid
flowchart TD
    TASK[/"INPUT 首次任务<br/>需求、约束、Session、运行配置"/] --> API["图外 API<br/>schema / 归属 / 幂等 / 版本校验"]
    GUIDE[/"INPUT 运行中引导<br/>补充要求或调整目标"/] --> API
    ANSWER[/"INPUT 交互响应<br/>问题答案 / 审批批准或拒绝"/] --> API
    CONTROL[/"INPUT 运行控制<br/>暂停 / 继续 / 取消"/] --> API
    API -->|校验通过| MANAGER["图外 RunManager<br/>持久化任务、输入或控制意图"]
    API -->|校验失败或状态冲突| ACK[/"OUTPUT HTTP 回执<br/>已接受及资源 ID / 明确错误"/]
    MANAGER -->|事务提交后| ACK
    MANAGER -.->|允许推进时| DRIVER["GraphAdapter<br/>初始化或继续原持久位置"]
    DRIVER -.-> GRAPH[["SUBGRAPH RunGraph<br/>Plan-and-Execute / Executor ReAct<br/>关键交付 Reflection → 完成候选"]]
    GRAPH -.->|持久进度或已核实的等待| EVENTS["图外 RunManager<br/>提交可见消息、事件和状态投影"]
    GRAPH -.->|完成候选或故障事实| FINISH["图外终结协调<br/>核实执行、预留和写者结束"]
    MANAGER -.->|取消或确定失败| FINISH
    FINISH -->|终结条件成立| TERMINAL["图外终态事务<br/>succeeded / failed / cancelled"]
    FINISH -->|未知执行或写者未核实| EVENTS
    TERMINAL --> READ["输出读取通道<br/>SSE / Run 快照 / artifacts 查询"]
    EVENTS --> READ
    READ --> PROGRESS[/"OUTPUT 运行中展示<br/>可见消息、工具结果、问题、审批、控制状态"/]
    READ -->|已提交终态| RESULT[/"OUTPUT 最终结果<br/>答复或失败取消原因、Diff、验证证据、产物引用"/]
    PROGRESS -->|用户回应问题或审批| ANSWER
    GRAPH -.->|TOOL 执行的真实副作用| FILES[/"OUTPUT 工作区变化<br/>实际文件修改及执行产物"/]
```

HTTP 回执只证明请求已接受或被拒绝；模型正文、问题和审批属于运行中输出；完成候选通过终态事务后才是任务最终结果。文件修改在工具执行时已经发生，不等到最终报告才发生，失败或取消也不会自动撤销它们。SSE 断开不等于任务结束。

| 用户输入 | 已有 API（省略统一前缀） | 持久事实及实际进入位置 |
| --- | --- | --- |
| 首次任务与约束 | `POST /sessions/{id}/runs` | 保存初始消息、配置和 queued Run；首次调度进入 initialize_run，再到上下文/规划；不是注入已有 Run 的 guidance |
| 运行中引导 | `POST /runs/{id}/inputs` | 追加带 seq 的 guidance；原图到安全边界后经 InputSyncGraph 应用，使旧依据失效并重规划 |
| 问题答案或允许的跳过 | `POST /questions/{id}/answer` | 保存答案 entry 和唯一意图；恢复原 HumanInteractionGraph，随后由 InputSyncGraph 追加正文 |
| 批准或拒绝 | `POST /approvals/{id}/decision` | 保存绑定 revision 的决定；恢复原审批等待，回 ToolCycleGraph 重新准入；不当作用户正文或模型指令 |
| 暂停、继续、取消 | `POST /runs/{id}/pause`、`/continue`、`/cancel` | 写控制事实；暂停/继续影响派发，取消走安全终结；不进入 LLM prompt 充当授权 |

所有输入先经对应 schema 和业务约束校验，运行时不接收任意 checkpoint 写入。问题/审批必须基于实际 interrupt 发布；暂停期间可接收响应，但不自动继续执行。表中的进入位置表示原调用栈最终处理该输入的节点，不允许调度器跳过原等待点或从任意子图 START 重跑。

运行中输出来自已持久化的可见消息和业务事实；不直接透传供应商私有 reasoning、原始 LangGraph 状态或未校验的角色决策。新计划等尚无已发布专用事件的展示，须随第 10.2 节契约演进明确，不在本图暗增公共事件类型。未知执行显示 recovering/recovery_required，而不是伪报 failed/cancelled。

### 2.2 RunGraph 内部展开

下图展开外层循环和步骤内的核心 ReAct 节点。双边框子图在后文展开。初始化之后进入规划和步骤决策，没有直接通往成功结果的边。

```mermaid
flowchart TD
    START(["GRAPH INPUT<br/>已持久化任务与配置引用"]) --> INIT["STATE initialize_run<br/>固定初始上下文与原 thread"]
    INIT --> SYNC[["SUBGRAPH InputSyncGraph<br/>闭合消息组 / 应用输入"]]
    SYNC --> PLAN_ROUTE{"ROUTE plan_route"}
    PLAN_ROUTE -->|无计划或需重规划| PLAN[["SUBGRAPH PlanningGraph<br/>CTX → LLM planner → CHECK → STATE"]]
    PLAN -->|已接受新计划| SYNC
    PLAN -->|需澄清| HUMAN[["SUBGRAPH HumanInteractionGraph<br/>问题 / WAIT interrupt"]]
    PLAN -->|依据过期| SYNC
    HUMAN --> SYNC
    PLAN_ROUTE -->|存在就绪步骤| SELECT["STATE select_ready_step<br/>按依赖选择一个步骤"]

    subgraph STEP["SUBGRAPH StepAgentGraph · Executor 内部 ReAct"]
        STEP_SYNC[["SUBGRAPH InputSyncGraph<br/>每轮检查新输入"]] --> BASIS{"ROUTE step_basis"}
        BASIS -->|仍适用| ACT_CTX["CTX compose_actor_context<br/>当前步骤 / 观察 / 工具定义"]
        ACT_CTX --> ACTOR["LLM actor_once<br/>选择下一动作"]
        ACTOR --> ACTION{"ROUTE actor_decision"}
        ACTION -->|tool_calls| TOOLS[["SUBGRAPH ToolCycleGraph<br/>审批子图 + TOOL execute_one_tool"]]
        TOOLS --> OBSERVE["STATE record_observation<br/>记录结果、证据与进度"]
        OBSERVE --> PROGRESS{"ROUTE progress_route"}
        PROGRESS -->|正常推进| STEP_SYNC
        ACTION -->|ask_question| STEP_HUMAN[["SUBGRAPH HumanInteractionGraph<br/>问题 / WAIT interrupt"]]
        STEP_HUMAN --> STEP_SYNC
        ACTION -->|step_candidate| EVAL[["SUBGRAPH EvaluationGraph<br/>Reflection：CHECK 证据 + LLM evaluator"]]
        PROGRESS -->|达到评估触发条件| EVAL
        EVAL -->|返修或补证据| STEP_SYNC
        EVAL -->|需要事实或选择| STEP_HUMAN
    end

    SELECT --> STEP_SYNC
    BASIS -->|依据失效| REPLAN["STATE record_replan_reason"]
    ACTION -->|replan_request| REPLAN
    EVAL -->|需重规划| REPLAN
    REPLAN --> SYNC
    EVAL -->|步骤验收候选| ACCEPT["STATE accept_step<br/>复核版本与验收证据"]
    ACCEPT --> SYNC
    PLAN_ROUTE -->|全部必需步骤已验收| FINAL[["SUBGRAPH FinalizeGraph<br/>CTX → LLM reporter → 交付 Reflection<br/>通过后才保存完成候选"]]
    FINAL -->|返修、重规划或依据过期| SYNC
    FINAL -->|需要用户信息| HUMAN
    FINAL -->|Reflection 通过且候选有效| COMMIT["CONTROL completion_boundary<br/>保留可继续位置并停靠"]
    COMMIT -->|新输入使候选失效| SYNC
    COMMIT -.->|驱动与写者结束后| TERMINAL["图外 RunManager<br/>成功终结事务"]
    TERMINAL -.-> USER_RESULT[/"OUTPUT 返回用户<br/>最终答复、Diff、验证结果、产物引用"/]
```

实线是业务控制流，虚线是图外协议，不注册为 LangGraph 业务边。暂停、模型退避、确定失败和执行未知在原位置交第 9 节控制面处理，不沿正常边前进。图中的跨子图箭头表示子图返回后的父级路由，不允许子图越过父级输出契约直接写父状态。

`plan_route` 不调用模型，只返回 `plan / execute / finalize`。无 ready step 必须区分全部验收、有效等待、依赖受阻和结构异常；后两者有界重规划或明确失败，不能误走 finalize，也不能永久空转。`actor_decision` 分派已采纳的结构化响应，不再调用一个“路由模型”。

### 2.3 目标子图编译层次

```text
RunGraph
├─ initialize_run                         STATE
├─ InputSyncGraph                        SUBGRAPH
├─ plan_route / select_ready_step         ROUTE / STATE
├─ PlanningGraph                         SUBGRAPH
│  ├─ ContextGraph(role=planner)          SUBGRAPH / CTX
│  └─ planner_once                       LLM
├─ HumanInteractionGraph(question)       SUBGRAPH / WAIT
├─ StepAgentGraph                        SUBGRAPH
│  ├─ InputSyncGraph                     SUBGRAPH
│  ├─ ContextGraph(role=actor)            SUBGRAPH / CTX
│  ├─ actor_once                         LLM
│  ├─ ToolCycleGraph                     SUBGRAPH
│  │  ├─ HumanInteractionGraph(approval)  SUBGRAPH / WAIT
│  │  └─ execute_one_tool                TOOL
│  ├─ HumanInteractionGraph(question)    SUBGRAPH / WAIT
│  └─ EvaluationGraph                    SUBGRAPH / 步骤 Reflection
│     ├─ ContextGraph(role=evaluator)    SUBGRAPH / CTX
│     └─ evaluator_once                 LLM
├─ accept_step                           STATE
├─ FinalizeGraph                         SUBGRAPH
│  ├─ ContextGraph(role=reporter)         SUBGRAPH / CTX
│  ├─ reporter_once                      LLM
│  └─ delivery_reflection                SUBGRAPH / 待接入
│     ├─ ContextGraph(role=evaluator)    SUBGRAPH / CTX
│     └─ reflection_once                LLM / evaluator 角色
└─ completion_boundary                   CONTROL
```

总图的 compose_actor_context 是 ContextGraph 的展开摘要；各角色复用同一组装协议。子图 END 只向父图返回结果，不代表 Run succeeded；人工 interrupt、普通边界停靠、模型退避和完成候选停靠均不是子图 END。

| 子图 | 输入 | 正常输出 | 本次调用内部状态 |
| --- | --- | --- | --- |
| InputSyncGraph | 原位置、消息组、输入水位 | 已确认水位/revision、失效原因 | 固定批次与确认引用 |
| ContextGraph | role、Run/plan/step、可用证据 | 不可变 ModelInputBundle 引用/hash | 选择、裁剪记录、token 估算 |
| PlanningGraph | 目标、旧计划、重规划原因 | 新计划、问题提案或需同步输入 | planner step、提案、校验错误 |
| StepAgentGraph | 已接受 plan_version、step_id | 验收候选或重规划原因 | 观察、进度计数、actor 决策 |
| ToolCycleGraph | 固定调用组、计划/步骤依据 | 闭合工具消息组与证据 | ordinal、当前 call、审批位置 |
| HumanInteractionGraph | kind、提案/调用、上下文 | 唯一消费结果或证实未进入的撤回结果 | wait_id/revision、intent、interrupt |
| EvaluationGraph | 步骤候选或进度异常、验收条件、真实证据 | accept_step / continue_step / replan / ask_question | 步骤 Reflection 检查、缺陷与评估提案 |
| delivery_reflection（目标增量） | 全局目标、报告草稿、差异、验证证据及固定审查依据 | pass / revise / replan / ask_question | 审查对象 hash、发现、来源和轮次 |
| FinalizeGraph | 全部必需步骤结果、实际验证状态 | 审查通过的 completion_ref、需同步或问题提案 | 报告、交付审查结果、候选引用 |

这些输出名是待实现的内部设计类型。挂起不伪装成业务输出；确定失败和未知执行走故障通道，不能变成 actor 可忽略的成功观察。

## 3. Plan-and-Execute 外层循环

### 3.1 PlanningGraph

```mermaid
flowchart TD
    P0([子图 START]) --> P1[["SUBGRAPH ContextGraph<br/>role=planner"]]
    P1 --> P2["STATE prepare_model_step<br/>固定输入、角色与 step"]
    P2 --> P3["LLM planner_once<br/>首次规划或修订计划"]
    P3 --> P4{"ROUTE planning_decision"}
    P4 -->|ask_question| P5["CHECK validate_question_proposal"]
    P5 --> P6([返回问题提案])
    P4 -->|plan_proposal| P7["CHECK validate_plan<br/>schema / DAG / 目标覆盖 / 验收条件"]
    P7 --> P8{"ROUTE validation_result"}
    P8 -->|有效且依据当前| P9["STATE accept_plan_revision<br/>保存不可变计划版本"]
    P9 --> P10([返回计划引用])
    P8 -->|可修复且预算允许| P11["STATE record_plan_feedback"]
    P11 --> P1
    P8 -->|依据过期| P12([返回同步输入])
    P8 -->|不可修复或超限| P13["CONTROL report_failure"]
```

Planner 决定“做什么、依赖什么、怎样验收”，不提前生成整次 Run 的可执行 shell 或补丁。actor 根据当前观察产生 ToolPlan；计划通过不授予工具权限。缺少仓库事实时，planner 安排有明确产出的调查步骤，由 ReAct 通过工具获得证据。

计划包含 plan_id/version、目标来源、based_input_seq/context_revision、旧版本及重规划原因；步骤至少包含 step_id、目标、depends_on、产物要求、acceptance_criteria 和适用约束。运行时分配稳定身份，模型只提出内容和本地引用。目标增量另固定关键交付点和审查清单：由用户要求与受信策略核定，Planner 可以建议增加，不能删除必需交付检查；最终交付始终是必经检查点。

提交前校验：步骤非空且有界，ID 唯一，依赖存在，无自依赖与环，覆盖用户必需目标，能力可满足，不能删除或降低用户/策略要求。简单任务允许一个步骤。校验失败不能靠模型的“计划合理”声明豁免。

### 3.2 计划 DAG 与步骤推进

```mermaid
flowchart LR
    S1["调查故障<br/>定位证据"] --> S2["修改实现<br/>文件变更"]
    S2 --> S3["单元检查<br/>进程与断言证据"]
    S2 --> S4["目标回归<br/>场景证据"]
    S3 --> READY["全部必需步骤验收通过"]
    S4 --> READY
```

分叉表达依赖，首版不因此并行启动步骤或工具。select_ready_step 按拓扑依赖和固定 ordinal 选一个步骤，前置步骤必须已验收且证据仍适用。

步骤状态设计为 pending / in_progress / accepted / blocked / superseded。accepted 绑定指定计划版本和前提；测试后再次修改被测文件，必须使相关测试证据失效。全局完成还要覆盖原始目标、回归要求及计划外影响，不能只统计步骤数。

重规划生成新版本并保留旧计划、观察和已发生副作用。旧 accepted 步骤只有在目标、验收条件和证据前提仍适用时才能显式复用；执行过的 call 不得退回未执行。新引导、关键假设证伪、依赖受阻或持续无进展触发重规划，普通可修复错误优先留在当前步骤处理。

## 4. 上下文组装与模型节点

### 4.1 ContextGraph

```mermaid
flowchart TD
    C0([子图 START]) --> C1["CTX load_confirmed_sources<br/>初始快照 / 已应用输入 / 当前计划"]
    C1 --> C2["CHECK verify_context_basis<br/>水位 / 计划版本 / 消息组"]
    C2 --> C3["CTX select_role_material<br/>当前步骤 / 观察 / 验收证据"]
    C3 --> C4["CTX compose_model_input<br/>角色指令 / 消息 / schema / 续接引用"]
    C4 --> C5["CHECK validate_and_bound_input<br/>schema / token 上限 / 必需信息"]
    C5 --> C6["STATE freeze_model_input<br/>不可变 input_ref 与 input_hash"]
    C6 --> C7([返回输入引用])
```

| 内容 | 来源与规则 |
| --- | --- |
| 目标和约束 | 固定初始 Session 快照 + 已确认的有序输入，不临时重选历史 |
| 计划和位置 | 当前已接受版本、步骤依赖与验收条件，不能使用旧授权缓存 |
| 消息和观察 | 完整 assistant/tool 消息组；大结果保留有界摘录和原始 artifact 引用 |
| 工作区证据 | 已由工具观察的文件、hash、测试和差异；新事实由 actor 选择工具获取 |
| 角色材料 | planner 看目标/计划变化；actor 看当前步骤和返修要求；evaluator 看候选产物、原始要求、差异、证据与未解决发现；reporter 看全局结果 |
| 定义与能力 | 固定版本的工具及角色输出 schema、允许能力；不让模型填批准标记 |
| 供应商续接 | profile 所需受限引用，由 ProviderAdapter 解析，不暴露密钥或原始 reasoning 到公共日志 |

组装是确定性的，优先保留当前要求、约束、步骤和关键证据，再裁剪旧观察；工具消息组不可截成悬空调用。无法容纳必需内容时返回明确错误，不静默丢要求。首版不增加隐藏的摘要 LLM；[12 的构图参考](12-graph-state-typeddict.md) 显式设计独立、有预算的 CompactionGraph 分支，默认关闭模型摘要，启用条件与持久协议见 [11](11-memory-context-compaction.md)。

context_revision 是已应用人类输入版本，不因每次工具观察或角色切换递增；每次组装另有 input_hash，反映计划、步骤和证据变化。组装完成后仍可能到达新输入，实际模型启动事务必须再次检查水位。

### 4.2 四类 LLM 节点

| 节点 | 调用时机 | 结构化输出 | 限制 |
| --- | --- | --- | --- |
| planner_once | 首次规划、重规划、有界修正 | plan_proposal / ask_question | 不执行工具 |
| actor_once | 当前步骤的一轮 ReAct | tool_calls / ask_question / step_candidate / replan_request | 只提动作，不宣称 Run 成功 |
| evaluator_once / reflection_once | 步骤候选、明确进度异常、关键交付前 | 步骤沿用 accept_step / continue_step / replan / ask_question；交付目标为 pass / revise / replan / ask_question | 复用 evaluator 角色；范围和输出 schema 由调用点固定，不能互换 |
| reporter_once | 全部必需步骤已验收，或仅需修正报告 | final_report 草稿 | 不追加执行动作、不改验收结论；草稿须经交付 Reflection |

这是调用角色，不要求四套模型或供应商。所有角色、格式纠正和重规划共享 Run 总预算。ReAct 的 Reason 表现为结构化动作选择和简短决策说明，不要求输出或存储模型私有思维链。

所有 LLM 节点统一使用下列调用协议。总图省略重复的 prepare_model_step，但每个角色都必须经过该持久步骤：

```mermaid
flowchart TD
    M0["STATE prepare_model_step<br/>固定 input_ref / hash / role"] --> M1["CONTROL model_boundary<br/>持久化后下一段才请求"]
    M1 --> M2["LLM request_model_once<br/>Gateway 准入、预留、单 attempt"]
    M2 --> M3{"ROUTE model_outcome"}
    M3 -->|完整、合法、唯一采纳| M4([返回角色决策])
    M3 -->|旧依据已失效| M5([返回同步输入与重新组装])
    M3 -->|可重试且本地请求已处置| M6["CONTROL retry_boundary<br/>保存 retry_wait 与唤醒时间"]
    M6 -->|到时且重新准入| M2
    M3 -->|确定失败或超限| M7["CONTROL report_failure"]
```

Gateway 负责保存响应/usage、校验、计量与 CAS 唯一采纳；完整但无 usage 的结果按 05 保守计量，partial 不能产生决策。图不直连 SDK，不叠加 SDK、LangGraph、Gateway 三层重试。重试时旧请求和回调必须已处置，新输入/计划失效使旧 step superseded，不继续按旧输入重试。schema 错误走有界反馈或确定失败，不能从文字猜动作。

旧 epoch、已替代 attempt 或终态后的迟到回调只能追加审计和幂等费用证据，不能采纳新决策或写新图 checkpoint。供应商必需的 reasoning/continuation 数据按 05 保留受限引用，不混进角色业务输出。

## 5. ReAct 与工具子图

### 5.1 StepAgentGraph 的循环语义

每轮依次为：同步输入、核对当前步骤、组装上下文、actor 决策、工具/提问/评估、保存观察、下一轮。step_candidate 是评估提案，不是验收结论。工具错误、权限拒绝和测试失败以真实观察返回；未知副作用直接交恢复协调。

### 5.2 ToolCycleGraph

```mermaid
flowchart TD
    T0([子图 START]) --> T1["STATE select_call<br/>固定调用组的下一个 ordinal"]
    T1 --> T2["CHECK validate_call<br/>版本 / 参数 / 路径 / 前提 / 策略"]
    T2 --> T3{"ROUTE policy_result.kind"}
    T3 -->|需审批| T4[["SUBGRAPH HumanInteractionGraph<br/>kind=approval"]]
    T4 --> T5["CONTROL recheck_after_wait<br/>停止 / 暂停 / 输入 / 批准绑定"]
    T5 -->|仍可处理原 call| T2
    T5 -->|新输入使余项失效| T12["STATE close_unexecuted_calls<br/>未执行余项记 not_executed"]
    T3 -->|拒绝或前提不符| T6["STATE record_not_executed"]
    T3 -->|允许且无需新审批| T7["CONTROL reserve_tool_start<br/>原子准入与启动预留"]
    T7 -->|预留成功| T8["TOOL execute_one_tool<br/>经 ToolGateway 执行一个完整 call"]
    T7 -->|新输入阻止预留| T12
    T8 --> T9["CHECK validate_tool_result<br/>call / version / 证据 / 确定性"]
    T9 -->|结果确定| T10["STATE persist_tool_observation<br/>账本 / artifact / 验证记录"]
    T9 -->|副作用未知或结果不可信| T16["CONTROL report_recovery_required"]
    T6 --> T10
    T10 --> T11{"ROUTE next_call"}
    T11 -->|有新输入| T12
    T11 -->|有可处理余项| T1
    T11 -->|组已完整| T13["CHECK verify_message_group"]
    T12 --> T13
    T13 --> T14([返回闭合消息组与观察])
```

ToolGateway/ApprovalService 提供策略事实，路由只选择分支。无效参数在执行前拒绝；批准后重查环境与准入。拒绝不会再次申请同一 revision；没有新事实或替代方案时，不得把同一拒绝包装成新 call 反复讨要审批。

六个工具为 list_files、read_file、search_text、apply_patch、execute_process、git_observe。ask_question 是控制决策，不是有执行权限的工具。测试、lint、类型检查都经 execute_process，评估子图不能自行运行命令。

每个 call 独立准入并构成安全边界，调用组串行。多文件补丁的 journal 在一个 call 内，普通暂停不插进文件间。重入复用原 call 的已保存结果；结果未知不能因 retryable=true 自动重做。

预留成功后、实际执行前还须复核取消、健康故障和环境前提；不能执行时依据真实证据登记未启动或未知并收尾。暂停与引导严格引用 [08 的提交顺序仲裁](08-human-in-the-loop.md#pause-protocol)：它们先提交则阻止新预留，预留先提交则当前完整调用可正常启动并收尾，不能仅因暂停将它取消。新输入使尚未预留余项失效时，闭合调用组后返回输入同步。

未执行调用在模型消息里用 not_executed，账本保留真实 denied/cancelled 等状态；已执行结果不改写。新用户消息只能在旧工具组闭合后追加。调用结果 schema 不合法且执行可能已发生时，保留原始证据并恢复核实，不能按普通参数错误让模型重试。

### 5.3 进度与循环上限

观察记录包括稳定观察 ID、来源 call/attempt、实际结果、文件/产物 hash、环境前提、验证结论和不确定性。模型自述“有进展”、换措辞、重复读取或新建计划版本本身不算进展。

record_observation 同时按已知读写范围和环境前提使受影响的验收证据失效；影响范围无法证明时保守标记待复核。plan_route 和 step_basis 都读取该结果，避免测试后修改文件仍沿用原 accepted 状态。

无进展判断同时比较步骤、相关文件/产物前提、规范化动作和证据变化。文件变化后相同参数的读取可能必要，不能仅凭参数相同判死循环；重复副作用仍服从原 call 的恢复语义。

| 触发 | 后续行为 |
| --- | --- |
| 可修复工具失败或测试失败 | actor 获得证据，继续当前步骤；受局部次数与全局预算限制 |
| 连续无进展、相同错误持续出现 | 进入评估，改变动作、重规划或提出有针对性的问题 |
| 关键前提失效或新人类输入已应用 | 退出当前步骤，回外层核对目标和计划 |
| 步骤轮次、修订或重复问题达到上限 | 有必要且策略允许时等待明确人工信息，否则安全失败 |
| 总 token、费用、模型次数或截止时间耗尽 | 关闭新执行、安全失败，不再调用模型生成“最后一次”总结 |

新增的步骤轮次、无进展、计划修订、重复问题上限必须成为版本化 Run 策略，模型不可修改，恢复和重规划不能清零；默认数值由原型测量确定。LangGraph recursion_limit 仅作最后保护，不替代业务预算。审批刷新和报告格式纠正也不能无限循环。

## 6. Reflection 与交付

### 6.1 步骤 Reflection：EvaluationGraph

```mermaid
flowchart TD
    E0([子图 START]) --> E1["CHECK inspect_acceptance_evidence<br/>必需条件 / 前提 / 测试与产物"]
    E1 --> E2[["SUBGRAPH ContextGraph<br/>role=evaluator"]]
    E2 --> E3["LLM evaluator_once / Reflection<br/>对照要求审查候选、变更影响与证据"]
    E3 --> E4["CHECK validate_evaluation<br/>schema / 引用 / 必需证据门"]
    E4 --> E5{"ROUTE evaluation_decision"}
    E5 -->|证据支持 accept_step| E6([返回步骤验收候选])
    E5 -->|continue_step| E7([返回具体缺口与约束])
    E5 -->|replan| E8([返回重规划原因])
    E5 -->|ask_question| E9([返回问题提案])
    E5 -->|接受提案缺证据| E7
```

机器检查核对进程退出、指定检查结果、产物存在/hash 等事实；LLM 判断语义覆盖并建议下一步。LLM 不能把失败测试解释为通过，也不能用文字替代人工确认。验收条件区分机器检查、人工确认和语义判断，记录来源与适用前提。

缺必需证据时回 actor 选择工具；unknown 执行阻断评估并交恢复。语义判断保留为模型评估，不标成独立测量事实。每个工具后不强制调用 evaluator，只在候选或明确进度触发条件出现时调用。

进度控制触发时以当前步骤、观察和未满足条件构造评估输入，无需伪造 actor 的 step_candidate。评估引起的新动作仍由下一轮 actor 提出，Evaluator 不直接生成可执行调用。

父图 accept_step 事务复核计划版本、context_revision、步骤及证据；新输入或前提变化使旧候选失效。步骤通过不自动等于任务通过。

当前步骤验收已有 evaluator 调用，关键里程碑直接在此调用点挂载相应审查清单，不串联第二个同职责 LLM。普通步骤按其验收条件检查，关键交付点还检查跨步骤集成、回归影响和未解决缺陷。Reflection 使用固定审查指令和独立调用上下文，不把 Executor 的“已完成”自述当作通过依据；同一模型可以承担两种角色，但模型审查不等同于独立测试证明。

### 6.2 最终交付：FinalizeGraph

以下为目标连接，新增 delivery_reflection 位于报告草稿校验后、stage_completion 前。现有构图与后端尚未包含该调用点，不能把下图视为已实现。

```mermaid
flowchart TD
    F0([子图 START]) --> F1["CHECK verify_run_completion<br/>原始目标 / 必需步骤 / 全局证据 / 水位"]
    F1 -->|符合| F2[["SUBGRAPH ContextGraph<br/>role=reporter"]]
    F1 -->|缺口或新输入| F8([返回外层同步并重规划])
    F2 --> F3["LLM reporter_once<br/>按真实结果生成 final_report"]
    F3 --> F4["CHECK validate_final_report<br/>结构 / 证据绑定 / 验证状态"]
    F4 -->|有效且依据当前| FR[["SUBGRAPH delivery_reflection<br/>CTX → LLM Reflection → CHECK"]]
    FR --> FV{"ROUTE reflection_verdict"}
    FV -->|pass 且绑定仍有效| F5["STATE stage_completion<br/>保存已审查报告与完成候选"]
    FV -->|revise_report| F9["STATE record_report_feedback"]
    FV -->|revise_work 或 replan| FW["STATE record_delivery_findings<br/>登记缺口 / 失效相关验收 / 触发返修"]
    FW --> F8([返回外层同步并重规划])
    FV -->|ask_question| FQ([返回问题提案给父图])
    FV -->|依据失效| F8
    FV -->|失败、无法核实或超限| F10["CONTROL report_failure / recovery"]
    F4 -->|可修复且预算允许| F9
    F9 --> F2
    F4 -->|依据失效| F8
    F4 -->|不可修复或超限| F10
    F5 --> F6([返回 completion_ref])
```

报告包含完成事项、实际变更、验证结果、未解决问题和证据。schema 能核对结构与声明的事实字段，不能证明任意自由文本，因此验证状态和关键结果由受信事实填充，模型生成说明。succeeded 和 validation_status 分别表示执行终结与验证结论；必需验收不满足时不能因报告已生成而完成。

Reflection 审查的对象包括实际交付和报告。仅文字、引用或说明不一致时返还 reporter；代码、测试、集成结果存在缺口时登记具体发现，由父图重新安排相应步骤，Executor 再按 ReAct 修复。不能只重写一段“问题已解决”的报告，也不能在旧步骤全 accepted 时空转 finalize。返修后重新形成报告并重新审查。

父图收到候选后停在 completion_boundary，保留可继续位置。驱动器和全部写者结束后，RunManager 才提交终态；不能先进入不可继续的根图 END，再期待它自动接收新引导。

### 6.3 Reflection 的输入、输出与失效

| 要素 | 目标约束 |
| --- | --- |
| 挂载位置 | 步骤候选/关键里程碑验收前、最终报告发布前；普通工具观察继续内层循环，不每次插入 Reflection |
| 审查输入 | 原始目标与已应用引导、当前计划/步骤、候选产物或报告、实际 Diff、验证结果与前提、未关闭发现、审查清单 |
| 固定依据 | 运行时绑定 Run/epoch、输入版本、计划版本、审查范围、目标引用/hash、证据和 source_validity_digest；模型不自报可信身份 |
| 结构化输出 | pass / revise / replan / ask_question；revise 指明 work 或 report，发现附检查项、位置/证据引用、问题及返修要求，不依赖模糊总分 |
| 确定性检查 | 输出 schema 与引用合法、候选和依据匹配、必需机器/人工验收成立、阻塞发现已处置；LLM 的 pass 不能覆盖失败或缺失证据 |
| 审查记录 | 持久保存原候选、模型来源、结构化发现与最终判定；返修反馈进入下一轮上下文，不自动升级为跨任务长期记忆 |
| 结果应用 | pass 只是质量建议；受信节点复核后才能接受步骤或登记候选，最终仍由 RunManager 提交终态 |

新输入、代码/产物变更、报告改写、计划或证据前提变化都会使对应审查通过记录失效；不能只比较 context_revision。固定对象、依据和来源均仍适用时，恢复复用原审查结果，不重复收费；它们发生变化才创建新的审查实例。stage_completion 及终态准入须验证质量记录仍绑定当前交付，审查后不能未经复核修改报告。

Reflection 与返修共享全局预算，并有持久的审查/返修上限；重规划不清零。检查未完成、模型调用失败或预算不足时不默认通过，也不拿角色自评替代必需审查。已知失败按既有安全失败路径处理；执行、证据或写者未知则恢复核实。Reflection 不获得工具权限，所需补证由 Executor 走 Gateway；权限审批与质量通过互不替代。

## 7. HumanInteractionGraph

同一子图按 kind 处理问题或审批，各调用实例有独立位置；同 Run 最多一个阻塞等待，preparing 也占名额。

```mermaid
flowchart TD
    H0([子图 START]) --> H1["CHECK validate_wait_basis"]
    H1 --> H2["STATE prepare_wait<br/>幂等 preparing 与稳定 revision"]
    H2 --> HB["CONTROL prepared_wait_boundary<br/>持久静态停靠"]
    HB --> HC["CHECK recheck_wait_entry<br/>重读业务事实 / 仲裁进入派发"]
    HC --> H3{"ROUTE before_wait"}
    H3 -->|已撤回且证实从未进入| H4["STATE settle_unentered_wait"]
    H4 --> H10([返回控制结果])
    H3 -->|仍需等待| H5["WAIT await_human<br/>单一固定 interrupt 调用"]
    H5 -->|仅匹配 resume 后| H6["STATE record_wait_consumption"]
    H5 -->|旧驱动已停且证实从未进入的撤回| H4
    H6 --> H7["CONTROL post_wait_boundary<br/>持久收尾后重新检查准入"]
    H7 --> H10
    H5 -.->|持久 interrupt 已核实| H8["图外 RunManager<br/>事务发布 pending"]
    H8 -.-> H9["图外 API<br/>回答 / 批准 / 拒绝 / 撤回事务"]
    H9 -.->|调度器派发唯一意图| H5
```

prepare_wait 与 await_human 是独立步骤；静态停靠后必须先执行 recheck_wait_entry，重新读取当前等待事实并按 [08 等待进入协议](08-human-in-the-loop.md#wait-protocol) 仲裁，before_wait 只读取此次核实产出的标签。不能把条件路由放在 prepare_wait 的 interrupt_after 之前，因为 LangGraph 会先保存已选下一任务。首次 interrupt 挂起，pending 由驱动回调在图外发布，不能画成 interrupt 后自动执行的图节点；发布事务再次核对上下文、水位、expires_at，定时器延迟不延长有效期。

恢复从 await_human 开头重入，节点内不得创建 ID、执行工具或因“已回答/已撤回”绕过原 interrupt。已进入的 answer/decision/refresh/withdraw 必须消费原位置的唯一 intent；只有 08 所定义的受信未进入证据才允许直接返回未进入撤回，经 settle_unentered_wait 结清。进入派发后到达的撤回不自动释放名额，位置不明先核实；节点本身不能从空 interrupt 引用推断未进入。

消费后只返回控制结果。审批回工具子图重新准入，问题回输入同步；答案正文由输入应用追加一次。暂停中可接收回答/审批但不派发消费或新步骤，continue 只解除暂停。确定失败/取消可从图外安全终结，不要求先消费等待。

## 8. InputSyncGraph

在 Run 外层和 ReAct 每轮入口复用。真实旧等待必须先消费或证实未进入并撤回，不能越过它追加输入。

```mermaid
flowchart TD
    I0([子图 START]) --> I1["STATE reconcile_observations<br/>复用结果 / 闭合失效余项"]
    I1 --> I2{"ROUTE pending_inputs"}
    I2 -->|无| I8([返回已确认依据])
    I2 -->|有| I3["STATE prepare_input_batch<br/>B 固定连续前缀与 epoch"]
    I3 --> I4["STATE append_inputs_once<br/>G 保存批次、输入和新水位"]
    I4 --> I5["CONTROL input_confirmation_boundary"]
    I5 -.->|核实持久 checkpoint| I6["图外 RunManager<br/>B CAS 确认水位与 revision"]
    I6 -.->|确认后才允许继续| I5
    I5 --> I7["CHECK require_confirmed_batch"]
    I7 -->|匹配| I9["STATE invalidate_old_basis<br/>废止旧计划、模型步骤和候选"]
    I9 --> I2
    I7 -->|无法证明或冲突| I10["CONTROL report_recovery_required"]
```

遵守 B prepared -> G checkpoint -> B confirm。批次固定 ID、连续范围、输入摘要、epoch、预期旧水位/revision；期间到达的输入留到下批。图外确认允许暂停/取消期间补确认已发生写入，无需启动新的图步骤。

重入核实 checkpoint 与回执并复用，不重复追加。图水位不代表业务确认，确认前不组装下一模型输入；后续批次重新准入。旧计划依据失效后回外层重规划，历史执行事实保留。答案和 guidance 按 seq 排序；终态或 abandoned 后的迟到确认仅审计，不推进水位。

## 9. 控制面与持久执行

### 9.1 调度和停止

RunManager 拥有生命周期、暂停、预算、claim 和执行代次；GraphAdapter 管理原 thread 的位置与子图调用栈。调度器只能继续已记录的位置，不能每次唤醒任意选择 planner、actor 或工具执行。

```mermaid
flowchart TD
    R0["API / 定时器 / 恢复唤醒"] --> R1{"CONTROL RunManager 仲裁"}
    R1 -->|可推进| R2["GraphAdapter<br/>单 Run 驱动 / 原持久位置"]
    R2 --> R3["RunGraph 与当前子图<br/>推进一个有界段"]
    R3 --> R4["持久边界<br/>核实 checkpoint 与全部写者完成"]
    R4 --> R5["RunManager<br/>发布等待 / 确认输入 / 后续唤醒"]
    R1 -->|暂停、退避或未决等待| R6["保留位置 / 不派发"]
    R1 -->|取消、确定失败或恢复| R7["关闭新准入 / 停止与核实"]
    R7 --> R8{"执行、预留与写者已处置"}
    R8 -->|否| R9["recovery_required / 保留 claim"]
    R8 -->|已处置且目标为终结| R10["安全取消或失败事务"]
    R8 -->|已处置且需恢复| R13{"ROUTE compatibility_result<br/>已核实的图与状态版本"}
    R13 -->|否| R9
    R13 -->|是| R14["核实原位置 / 补齐事实<br/>保留原暂停状态"]
    R14 --> R5
    R4 -->|完成候选| R11{"成功条件仍成立"}
    R11 -->|是| R12["成功终结事务"]
    R11 -->|暂停或新输入先提交| R6
```

优先级：终态只读；存储故障应急停止；取消/确定失败；未知执行/写者核实；暂停；旧等待处置；输入应用；已完成结果补齐；下一业务节点。没有“初始化 -> 结果持久化 -> 成功”的捷径。

恢复通常继续已排队节点，不重新走父图 START。每个模型 attempt、工具 call 和新控制批次都须复核准入，模型/工具还须事务登记启动预留；入口检查不能替代它。已获准操作允许收尾，但不能顺带开始下一操作。

一次推进最多一个实际模型 attempt、一个完整工具 call 或一个有界控制操作。多工具、LLM 反馈回边、多批输入都跨多次推进。普通停靠采用可恢复边界，人工等待采用动态 interrupt；不能靠取消协程假装写入完成。具体 LangGraph 边界机制须由锁定版本的原型验证。

queued Run 只有 active 且可调度才取得 claim/epoch；暂停、等待、退避和恢复保留已有 claim，释放计算槽位。停止不依赖旧图可加载；epoch 无法阻止旧 Shell 或 checkpointer 写入，必须核实真实停止。

### 9.2 子图持久化与继续入口

- 根图配置持久 checkpointer；子图默认每次调用隔离并继承父 checkpointer。长期计划、观察、计数留在父状态/业务账本，不依赖同名子图隐式累积。
- 共享通道的编译子图直接加入父图，不同 schema 使用纯输入/输出映射 wrapper。interrupt 恢复可能重入父 wrapper，因此它不能生成业务 ID、执行工具或覆盖批次。
- 原父 thread、checkpoint namespace、task/调用实例共同标识恢复位置；恢复原调用栈，不 new 子图从 START 重跑，不只凭 question_id/step_id 猜位置。
- 字段有明确单写者，消息/观察按稳定 ID 幂等更新或保存引用；重放不能使用重复追加的裸列表拼接。首版同 Run 串行。
- checkpointer=False 的子图不能承担人工等待和持久恢复；启用每线程子图历史需要独立理由，防止混入上个步骤的私有状态。

| 位置 | 继续方式 | 约束 |
| --- | --- | --- |
| 真实人工 interrupt | graph.resume + 原位置/唯一 intent | 消费并持久收尾后再检查准入 |
| 普通边界 | graph.advance(mode=boundary) | 继续原待执行节点，不伪造 resume |
| 完成候选边界 | graph.advance(mode=completion_continuation) | 同 Run/thread、稳定 continuation_id；新输入先应用，再规划 |

成功事务核对无停止意图、pause_status=active、输入水位相等、候选版本当前，且执行/预留、驱动器及写者全部结束或按协议处置；终态、事件、输入/等待收尾、claim 释放同事务提交。引导先提交则候选失效，成功先提交则拒绝输入并保留客户端草稿。终态不再运行图来补 END checkpoint。

框架参考：[子图](https://docs.langchain.com/oss/python/langgraph/use-subgraphs)、[interrupt](https://docs.langchain.com/oss/python/langgraph/interrupts)。框架能力不自动保证业务 CAS、预留和写者排空协议。

## 10. 状态、契约和验收

具体根/子图 TypedDict、节点间数据流、局部 update 合并和完整 StateGraph 构图参考集中在 [12](12-graph-state-typeddict.md)。本文拥有流程，12 维护其类型与连接映射；图状态不是第二份 Run 业务状态。

### 10.1 图状态与权威来源

| 状态组 | 内容 | 权威来源 |
| --- | --- | --- |
| 身份 | Run/thread、epoch、graph/state_schema_version | RunManager + GraphAdapter |
| 输入 | revision、水位、快照、批次引用 | 已确认日志；checkpoint 不替代确认 |
| 计划 | plan/version、step、验收/重规划引用 | 不可变计划和步骤账本 |
| 模型 | role、step_id、input_hash、采纳响应 | ModelGateway 及费用账本 |
| 观察 | call、ordinal、闭合消息、证据前提 | 工具账本、artifact、validation_record |
| 等待 | kind、ID/revision、intent、子图位置 | 业务等待与原 interrupt 证据 |
| 限制 | 轮次、无进展、修订/问题次数 | 受信策略和持久计数 |
| Reflection（目标增量） | 审查范围、固定对象/hash、发现、判定、返修与审查轮次 | 受信审查记录与真实验收证据；模型 pass 不直接成为授权 |
| 完成 | report、completion_ref、来源版本 | 完成候选；终态只由 RunManager 写 |

### 10.2 必须补齐的版本化契约

以下须发布新版本 schema、正反例、契约测试及迁移检查。现有 v1 校验通过不代表这张图可执行。

| 缺口 | 待定义内容 |
| --- | --- |
| 计划与步骤 | PlanProposal/AcceptedPlan/StepAcceptance；DAG、目标覆盖、前提、修订及复用 |
| 角色决策 | PlannerDecision/ActorDecision/EvaluationDecision/FinalReport；互斥分支、来源绑定、角色权限 |
| Reflection（目标增量） | 范围化 ReviewRequest/ReviewDecision/ReviewRecord、交付点与清单、目标/hash 绑定、发现和返修类别、循环上限；保留现有步骤 evaluator 协议，交付输出须另行版本化 |
| 主动提问 | 当前 ModelOutput 仅 stop/tool_calls；类型化 ask_question 复用 QuestionProposal，不猜工具名或文字 |
| 上下文和观察 | 角色投影、工具/输出 schema 版本、Observation、消息组与 hash |
| 有界模型调用 | 单 attempt、retry_wait/superseded、有界反馈；重试提示不是执行许可 |
| 图状态与子图 | 根/子状态 schema、namespace/task、可继续位置、迁移和原位恢复 |
| 输入/终结协调 | prepare/confirm/接管 CAS、位置核实、驱动停止和真实写者排空证据 |
| Loop 策略 | 全局预算、局部轮次、无进展、修订/问题上限及确定终结规则 |

### 10.3 原型验收

| 场景 | 必须验证的路径与证据 |
| --- | --- |
| 普通修复 | planner -> actor 读取 -> 观察 -> 修改审批/工具 -> 验证步骤 -> 步骤 Reflection -> reporter -> 交付 Reflection -> 完成屏障 |
| 直接分析 | 一步计划 -> actor 候选 -> 步骤 Reflection -> reporter -> 交付 Reflection，不强制无必要工具 |
| 关键步骤交付 | Executor 候选 -> 步骤 Reflection -> 证据门 -> accept_step；不通过则回 ReAct 返修或外层重规划 |
| 最终交付 Reflection | reporter 草稿 -> delivery_reflection -> 当前审查记录 -> 完成候选；不存在跳过审查的正常成功边 |
| 审查指出真实工作缺陷 | 登记发现并重开受影响验收/重规划 -> Executor 修复 -> 重测 -> 新报告 -> 重新审查，不只改文案 |
| 审查后发生修改 | 新输入、代码/报告变化使旧 pass 失效，阻止旧候选提交；原固定对象恢复则复用结果 |
| 审查失败或预算耗尽 | 不默认通过、不清零轮次，按已知失败或未知事实走安全终结/恢复 |
| 计划成环/漏目标 | 校验拒绝、有界反馈，不能选择执行步骤 |
| 工具返回 | 下一 actor 输入包含真实观察，不直接结束 |
| 验证失败/旧测试失效 | 不接受无证据成功，补做检查或重规划 |
| 持续无进展/审批拒绝 | 限制重复动作、修订及问题，无无限回边 |
| 人工等待 | preparing -> 真 interrupt -> 图外 pending -> 唯一消费；批准后重新准入 |
| 暂停中回答/退避 | 可存事实但不派发新段，恢复核对原位置与最新依据 |
| 工具期间新引导 | 当前 call 收尾 -> 余项 not_executed -> 闭合消息 -> 输入应用 -> 新计划 |
| checkpoint 已存、确认失败 | 核实原批次后补确认一次，无重复答案/计数 |
| call/模型采纳已存、图写失败 | 复用稳定结果，不重复副作用或请求 |
| 子图 interrupt/wrapper 崩溃 | 原 namespace/task 恢复，无重复准备、批次或启动 |
| 完成候选与新输入竞争 | 事务顺序决定候选失效或输入拒绝，无输入丢失 |
| 取消与图写竞争 | 等真实写者再终结，迟到更新仅审计 |
| 旧图不可加载 | 拒绝继续；有停止证据仍可安全取消/失败 |

原型固定 LangGraph 版本，先用可控 fake model/tool/checkpointer 验证子图调用栈、有界推进、三个继续入口及故障窗口，再接实际供应商和执行器。所有完成路径必须经过已接受计划、步骤验收与候选屏障；所有回边必须受准入和计数限制。以上是待实现的验收要求，尚未运行这些运行时测试。

本次 Reflection 修订只确定目标连接与约束，不代表现有实现已支持该增量。现有后端以同一 RunGraph 的角色路由组合基础流程，未全部采用本文独立子图形态；交付级审查及机器/人工验收的完整消费仍须单独接入和验证。类型/构图参考与实现差异见 [12 的 Reflection 映射](12-graph-state-typeddict.md#reflection-mapping)。
