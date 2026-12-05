# 运行时状态、审批与恢复设计

版本：v0.4。日期：2026-12-05。状态：待实现的架构约定。

本文不表示当前已具备持久执行、沙箱或故障恢复能力。运行环境以 Windows 原生为先；需要 Linux 时使用现有云服务器，并验证对应的进程管理适配器。上层边界见[系统架构](01-system-architecture.md)，存储与传输见[数据和 API 契约](03-data-api-contracts.md)。

本文是 Run 生命周期、统一执行准入、审批绑定、恢复和安全终结的规则归属文件；存储故障和人工处置见[故障与生命周期](07-reliability-lifecycle.md)，文件版本与补丁见[工具与文件协议](04-tool-file-protocol.md)，模型重试和预算见[模型调用](05-model-protocol.md)。首版执行模式为 Windows `controlled_local`，不构成沙箱；后续 Linux 容器策略和能力边界见[沙箱与安全](06-sandbox-security.md)。

暂停、Agent 主动询问、输入应用和等待值分配由[人机协作](08-human-in-the-loop.md)定义。本文只保留它们与生命周期、执行准入和恢复交叉的约束，不另行定义交互转移或输入处理步骤。

## 1. 身份与状态边界

| 对象 | 含义 | 生命周期与约束 |
| --- | --- | --- |
| Session | 一个业务对话 | 保存用户消息、任务引用和跨任务上下文；不对应 LangGraph thread |
| Run | 一次用户任务的执行 | 从 `queued` 到一个终态；审批、取消和恢复均属于当前 Run |
| `graph_thread_id` | LangGraph checkpoint 链的标识 | 与 `run_id` 一对一；同 Run 的审批继续和崩溃恢复复用该标识 |
| Checkpoint | 图状态与执行位置的持久快照 | 由 GraphAdapter 管理；不是文件系统快照，也不是业务状态的唯一依据 |
| Workspace | Agent 获准操作的工作区 | 持久执行权保护其任务级一致性；不等同于安全沙箱 |
| Execution attempt | 当前 Run 的一次执行器接管 | 使用递增 `execution_epoch` 标识；接管不创建新 Run |

已确认：每个 Run 使用独立 LangGraph thread/checkpoint 链。终态后的重试必须创建新 Run，并记录 `retry_of_run_id`；不得直接回放旧 checkpoint。

新 Run 的输入由 Session 消息、相关任务结果、工作区当前版本和上下文选择策略显式构建，并保存输入快照的引用或摘要。关联同一 Session 不代表自动继承上一 Run 的图状态。未完成 Run 的部分输出应标明来源和完成情况，不能当作已验证结果。

## 2. 模块职责与持久事实

- `RunManager`：业务状态的唯一写入者；处理创建、调度、审批/回答、暂停/继续、引导输入、取消、终结和恢复协调。
- `GraphAdapter`：封装 LangGraph、checkpointer、interrupt/resume 和 checkpoint 兼容性；区分等待点 resume 与普通边界 continuation，向 RunManager 返回事实，不直接更新业务状态。
- `ToolGateway`：runtime 内的工具执行用例，校验调用、处理审批、记录执行账本并调用具体工具适配器；通过 RunManager 提交与 Run 相关的状态变化。具体工具执行器只返回结果，不直接写业务表。
- `WorkspaceCoordinator`：向 RunManager 提供工作区执行权的事务操作；不自主决定释放。
- `ProcessSupervisor`：封装 Windows 进程树管理、退出确认和进程身份检查；不根据业务状态猜测进程已结束。

运行时还读取独立的 backend health 状态作为执行准入条件。业务库或 checkpoint 存储不可用时停止新调度、模型调用、图恢复派发及 `begin_tool`；health 不加入 Run 状态枚举，不因健康告警伪造 Run 转移。已持久化的 Run 状态可能暂时保持原值，界面需要同时显示服务健康状态。

运行所需的 Run、控制字段、初始输入、运行中输入与应用批次、claim/lease、工具账本、审批、问题、继续意图及事件，其字段和唯一性约束统一见[数据契约](03-data-api-contracts.md)。运行协议不能仅凭内存对象推断这些持久事实已经提交。

业务状态更新、版本递增及对应业务事件必须在同一个 SQLite 事务中提交。checkpoint 可能由独立连接或独立存储提交，不能假设它与业务表原子写入；由 `reconcile` 比对并协调。

`Workspace claim` 与 `worker lease` 分开持久化。lease 过期只表示执行器可能失联，不表示 Shell 已停止，也不授予其他 Run 执行权。

<a id="run-lifecycle"></a>

## 3. Run 状态机

固定状态集合为：`queued`、`running`、`waiting_approval`、`waiting_input`、`recovering`、`recovery_required`、`cancelling`、`succeeded`、`failed`、`cancelled`。手动暂停使用独立的 `pause_status=active/requested/paused`，不增加 paused_run 等交叉状态。

| 状态 | 含义 | 是否持有工作区执行权 |
| --- | --- | --- |
| `queued` | 等待取得执行权，尚未启动工具 | 否 |
| `running` | 处于执行阶段，可能有持久继续意图，或因手动暂停停靠 | 是 |
| `waiting_approval` | 图已到达可核实的审批等待点 | 是 |
| `waiting_input` | 图已到达可核实的问题等待点，等待有效回答 | 是 |
| `recovering` | 正在核对持久事实，尚未决定如何继续 | 是 |
| `recovery_required` | 自动恢复缺少证据，需要人工核实或处理 | 是 |
| `cancelling` | 已接受取消，正在停止执行并确认结果 | 是 |
| `succeeded` | 执行正常结束且结果已持久化 | 否 |
| `failed` | 已确定失败，且不存在未处置的活动执行 | 否 |
| `cancelled` | 已取消，且停止已被确认 | 否 |

MVP 约束：同一 Session 最多一个非终态 Run；同一 Workspace 最多一个占用执行权的 Run。`queued` 也占用 Session 的任务名额，但不占用工作区。暂停、审批、询问、恢复及人工核实期间均保留已有工作区占用；暂停 queued Run 不取得 claim。

`succeeded` 表示执行正常结束，不保证需求验收通过。测试和验收用独立的 `validation_status` 与证据展示，取值为 `passed/failed/not_run/inconclusive`。模型自述完成不能成为通过测试的依据。执行预算耗尽、不可恢复的工具或模型错误等，在确认所有执行停止后记为 `failed` 并提供明确错误码；未知执行先走恢复流程。

下图只展示主路径；允许的完整转移及条件以转移表为准。

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 取得工作区执行权
    queued --> cancelled: 取消尚未启动的任务
    running --> waiting_approval: 等待 checkpoint 已核实
    waiting_approval --> running: 决策或内部控制意图已持久化
    running --> waiting_input: 问题等待 checkpoint 已核实
    waiting_input --> running: 回答或撤回意图已持久化
    running --> recovering: 执行器异常
    waiting_approval --> recovering: 重启核对
    waiting_input --> recovering: 重启核对
    cancelling --> recovering: 取消中发生重启
    recovering --> running: 可安全继续
    recovering --> waiting_approval: 等待点及未决审批一致
    recovering --> waiting_input: 等待点及未答问题一致
    recovering --> recovery_required: 执行结果无法判定
    recovery_required --> recovering: 补充证据后重新核对
    running --> cancelling: 接受取消
    waiting_approval --> cancelling: 接受取消
    waiting_input --> cancelling: 接受取消
    cancelling --> recovery_required: 停止情况未知
    cancelling --> cancelled: 确认停止
    running --> succeeded: 完成并持久化
    running --> failed: 确定失败
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

| 来源 | 目标 | 必须满足的条件 |
| --- | --- | --- |
| `queued` | `running` | `pause_status=active`，同事务取得工作区 claim、分配执行代次并更新状态；先应用已接收输入，再允许模型或工具执行 |
| `queued` | `cancelled` | 取消事务确认任务尚未被调度；若已被调度，按当前状态重新处理 |
| `queued` | `failed` | 启动前发现确定且不可恢复的输入/配置错误或绝对截止时间已到；没有已启动的执行 |
| `running` | `waiting_approval` | 当前审批 revision、调用绑定、上下文版本与持久等待点匹配；该 revision 尚无继续决策 |
| `running` | `waiting_input` | 满足[问题发布协议](08-human-in-the-loop.md#question-protocol)，当前问题与持久等待点匹配且在事务时刻未到期 |
| `waiting_approval` | `running` | 用户 approve/deny 决策，或内部 refresh/withdraw 意图已提交；内部控制不授权工具，手动暂停保持不变 |
| `waiting_input` | `running` | 有效回答与 answer 意图，或撤回/按 replan 到期的内部控制意图已提交；手动暂停保持不变，不默认填入答案 |
| `waiting_approval` / `waiting_input` | `failed` | Run 绝对截止时间或总预算耗尽；waiting_input 还可因固定 fail_run 策略的问题到期确定失败。满足安全终结屏障后处置等待和输入；不依赖图继续 |
| `running` / `waiting_approval` / `waiting_input` / `cancelling` | `recovering` | 启动恢复协调；保留取消意图、暂停控制、输入水位和 claim |
| `recovering` | `running` / `waiting_approval` / `waiting_input` | 旧执行已停止，checkpoint 兼容，结果与等待/输入记录可协调，且无取消意图；状态修复不解除暂停或派发执行 |
| `recovering` | `cancelling` | 已存在取消意图，或恢复期间接受取消 |
| `recovering` | `succeeded` | 正常终结事实与完整结果可核实，无活动或未处置调用；仍满足下述成功提交准入条件 |
| `recovering` | `failed` | 无取消意图；不可恢复错误已核实，活动执行已停止，调用已按恢复协议处置；不要求旧图仍可运行 |
| `running` | `succeeded` | 完整结果已持久化，活动/预留执行已处置，满足成功提交准入条件 |
| `running` | `failed` | 确定错误已持久化，活动/预留执行已处置；不要求先应用所有输入或解除暂停 |
| `running` / `waiting_approval` / `waiting_input` / `recovering` / `recovery_required` | `cancelling` | 取消意图已提交；阻止新的模型调用及工具启动预留，并停止或处置已预留执行；暂停不阻断取消 |
| `recovering` | `recovery_required` | 停止或副作用证据不足；或确需继续图而 checkpoint 不兼容，尚未选择安全终结 |
| `cancelling` | `recovery_required` | 活动执行、启动预留或副作用仍未核实或处置；旧图不可运行本身不阻断取消 |
| `recovery_required` | `recovering` | 人工处理或后续证据使重新核对有意义；不能仅因点击继续而忽略未知状态 |
| `cancelling` | `cancelled` | 满足安全终结屏障，取消结果已持久化；不要求加载旧图 |

未列出的转移拒绝并记录原因。三个终态不可逆；迟到的审批、工具结果或取消请求不得重新打开 Run。终结状态更新、终结事件和 claim 释放在同一业务事务内完成。

暂停的代次、边界确认和继续语义仅见[暂停协议](08-human-in-the-loop.md#pause-protocol)；问题与输入的接收、应用及等待值分配分别见[问题协议](08-human-in-the-loop.md#question-protocol)、[输入协议](08-human-in-the-loop.md#input-protocol)和[等待协议](08-human-in-the-loop.md#wait-protocol)。它们不得绕过上表的生命周期转移。

<a id="termination-barrier"></a>

### 3.1 安全终结屏障

终结前必须停止领取新的图执行段，核实模型任务、受管子进程、工具调用及其启动预留均已停止或完成处置，并核实当前图驱动器及其全部 checkpoint 写入已经结束。取消和确定失败先持久化停止意图或原因，关闭后续准入；成功候选由当前驱动器停在提交边界，不能一边终结一边启动下一段。

MVP 每个 Run 只有一个图驱动器，串行持有图推进及其 checkpointer 写入；适配器必须跟踪并等待其后台写入的真实完成，禁止脱离驱动器的写入任务。取消协程、收到停止请求或 lease 过期都不证明数据库写入已结束。无法确认写者停止、仍可能出现新的存储提交时，保留 claim 并进入恢复核实，不提交终态；写者已结束但应用结果缺乏证据时，按输入协议保留未确认原因。该屏障复用执行器身份、epoch、现有批次和 checkpoint 证据，不新增第二套调度器。

屏障内只允许收尾与证据核实，不为消费输入重新执行图。已写入 checkpoint 的输入批次按[输入确认协议](08-human-in-the-loop.md#input-protocol)在非终态期间补确认；未能证明应用的批次和 entries 按该协议保留原因。终结事务比较当前 epoch 和业务版本，确认没有新的活动执行或图写者后，将终态、终结事件、输入/等待收尾和 claim 释放一起提交。批次已 abandoned 或 Run 已终结后，迟到确认只能记录审计证据，不得推进输入水位、上下文版本或改变批次终态。

正常成功还须在同一事务检查：没有取消或确定失败的停止意图，`pause_status=active`，`received_input_seq=applied_input_seq`，最终结果的 `context_revision` 与当前版本一致。暂停或输入先提交时成功条件不满足，保留完成候选，由[图继续协议](08-human-in-the-loop.md#graph-continuation)处理。安全失败和取消不受暂停门或输入应用屏障阻塞，但同样必须满足上述执行及写入停止条件。

## 4. 工具执行与审批协议

MVP 中一个 Run 内串行执行所有工具，跨工作区可并发；不启用模型响应中的工具并行执行。工作区执行权覆盖完整 Run，避免其他任务在“修改文件”和“运行测试”之间插入写入。

`call_id` 在调用计划首次持久化时生成，重放或恢复时复用。它不能仅取工具名，也不能只取参数哈希，因为两次有意重复调用可能具有相同参数。模型供应商调用 ID 可作为关联字段，不直接承担全局唯一性。

图应将“持久化模型决策与调用计划”和“执行工具”分成明确阶段：执行前，包含稳定 `call_id` 的图状态及对应账本必须均可核实。审批节点重入时读取既有计划，不能重新生成标识。恢复时无法把图中的调用与账本唯一关联，应停止自动恢复，而非重新让模型生成一个看似相同的调用。

工具账本至少区分 `planned`、`started`、`succeeded`、`failed`、`denied`、`cancelled`、`unknown`。`started` 表示已经取得启动预留，包含进程尚未创建的窗口；不表示副作用已发生。崩溃后没有结果或未启动证据的 `started` 按未知处理，不因缺少 PID 推断未执行。

<a id="execution-admission"></a>

### 4.1 统一执行准入与工具预留

模型请求、工具启动和图控制段共用 RunManager 的准入规则：存储健康、当前执行代次与 claim 有效、Run 可执行且无停止意图、手动暂停门开放。图控制段由单 Run 图驱动器串行取得；停止事务先提交则不能开始新段，先取得的段必须纳入[安全终结屏障](#termination-barrier)，其异步写入不能脱离监管。框架回调也不能自行安排下一段。

新模型请求及工具预留还要求输入水位一致、来源上下文为当前版本。处理旧等待值及应用输入的无外部副作用控制段允许水位不一致，否则无法消除输入屏障；它们仍受暂停、停止、健康和执行代次约束。已取得执行的结果收尾、checkpoint 落盘和被动恢复核实不因暂停或新输入中断，提交时仍必须校验对应执行身份及记录状态。各类输入和停靠规则见[人机协作](08-human-in-the-loop.md)。

`ToolGateway` 通过 RunManager 的 `begin_tool` 用例申请预留。它与暂停、输入接收、取消、审批失效和 Run 终结使用同一业务事务边界，原子完成：

1. 确认 Run 为 `running`、没有取消意图，`pause_status=active`，`received_input_seq=applied_input_seq`，执行代次与当前执行器一致，且当前 Run 持有该 Workspace claim。
2. 校验调用仍为 `planned`、图中计划与账本版本一致、计划来源 `context_revision` 为当前版本；所需批准绑定当前 call、revision、参数、目录、前提版本和未到期决定。无需人工审批的调用也必须通过权限策略，并核实该 call 的策略授权证据；自动授权不能伪造人工批准。
3. 校验 `execution_policy_digest` 与当前准入策略一致，包括执行模式及相关沙箱配置；策略变化必须重新评估，不能沿用旧批准。物理环境、文件版本与策略能力仍需各自适配器核实，数据库事务不把外部状态变成原子资源。
4. 将调用条件更新为 `started`，绑定当前 epoch 并保存事件。重复调用不能获得第二个启动预留；已有结果通过恢复路径读取，不重新执行。

backend health 为准入门，不能以读过一次健康标记代替上述事务。事务失败或提交结果不确定时不启动工具；交由恢复协调核实预留是否存在。事务成功后，执行器在真正调用适配器前再检查本机停止信号及相关环境前提；确认未启动时持久记录 `cancelled` 和未启动证据，已经启动则停止并核实，证据不足记为 `unknown`。

取消事务与 `begin_tool` 的提交顺序确定逻辑先后：取消先提交则新预留失败；预留先提交则取消必须将它作为活动执行处理，不能因为尚无进程记录就释放 claim。不承诺数据库事务外的物理启动与取消请求具有绝对时间先后。

暂停或引导先提交时，后续预留失败；预留先提交时，该完整调用可以到安全边界，不能将它改写为未执行。引导不能撤销已经发生的副作用。ModelGateway 的实际请求准入采用相同的暂停与输入水位检查；新输入到达前已发出的请求可完成并结算，但旧上下文响应不能产生新的可执行计划，后续重试也须重新通过准入。

预算/截止时间触发的停止不是用户取消：关闭该 Run 后续执行准入并处置已有预留，证据齐全时记 failed；无法确认执行情况则转 recovering/recovery_required。不得仅为复用停止代码就写入用户 cancel_requested_at。停止机制可共享，终结原因必须保留。

<a id="approval-protocol"></a>

### 4.2 审批与等待点

仅权限判定为 `require_approval` 的调用进入本节；三档预设、硬限制及版本兼容由 [06 权限规则](06-sandbox-security.md#permission-presets) 定义。`allow` 仍经过 4.1 的逐调用准入，不创建虚假等待或通配人工批准。冻结工具的强制审批要求保持有效，支持自动写入/执行须先发布新工具和配置契约。

审批状态为 `preparing/pending/approved/denied/invalidated/expired`。正常路径为 preparing -> pending -> approved/denied；尚未执行时，preparing/pending/approved 可因绑定变化转 invalidated，preparing/pending/approved 可因到期转 expired。已拒绝或失效的记录不重开；重新审批创建新 ID/revision。approved 后失效仍保留原 decision/decided_at，并追加失效原因，不删除用户的历史决定。调用已经取得启动预留后，后续变化按在途调用处置，不追溯改写其当时授权。

binding_hash 由版本化规范序列化计算，覆盖 Run/call/revision、工具名与版本、参数摘要、真实工作目录与目标身份、文件前提、based_input_seq/context_revision、策略版本与 execution_policy_digest、expires_at。展示、接受决定和 begin_tool 必须核对同一绑定；不将模型说明文字当作授权依据。发布、接受和启动均在各自事务中检查服务端时间，expires_at 为空或严格晚于 server_now 才有效；计时器只触发失效处理，不能延长批准有效期。

审批流程：

1. `prepare_approval` 图步骤持久化调用计划及审批请求，绑定 `run_id`、`call_id`、新的 `approval_revision`、工具与参数、`cwd`、输入前提及 `execution_policy_digest`。revision 区分同一调用的不同等待轮次，不代替审批资源的并发控制 version。
2. 将该 revision 写入图状态后，在独立等待步骤进入 interrupt，等待 checkpoint 落盘。interrupt 前不得执行工具副作用；控制面登记必须幂等。
3. RunManager 核实 `(call_id, approval_revision, interrupt_ref, checkpoint_ref)` 以及来源上下文/输入水位一致后，将审批从 `preparing` 转为 `pending` 并将 Run 转为 `waiting_approval`，此后才发布可决策审批。准备期间收到引导，不发布已经过时的审批。
4. MVP 用户决策只有 `approve` 与 `deny`。接受时要求 Run 仍为 waiting_approval，重新验证 Run/审批版本及绑定，在同一事务写决策、继续意图、事件和回执，并将 Run 转为 `running`；不改变暂停控制。恢复态不能因接受审批而跳过核实。
5. 等待值的唯一分配、派发及消费遵循[等待协议](08-human-in-the-loop.md#wait-protocol)，使用原 Run 的 `graph_thread_id`，不直接作为工具授权。批准路径仍通过 `begin_tool`；仅前提失效时可重新准备审批，新引导使旧计划失效时须重新规划，不能只换审批后执行旧方案。

`pending` 过期或前提失效时，运行时提交内部 `refresh` 控制命令：在同一事务失效旧审批、登记绑定旧等待点的控制意图，并仅将 `waiting_approval` 转为 `running`；recovering/recovery_required 中只登记，保留恢复状态。它不是用户批准，不调用工具；消费后经控制路由进入重新准备，若有新输入则先应用并重规划。取消或手动暂停阻断意图派发；暂停期间仍可持久登记失效事实。

每次新的审批 revision 使用明确的新图步骤实例；旧 revision 的决策不能批准新 revision。旧批准失效、已存在继续意图或图已越过等待点时，按[等待协议](08-human-in-the-loop.md#wait-protocol)处理；该协议也规定 preparing 撤回和 interrupt 重入的限制。

审批拒绝不自动等于 Run 失败；可以将结构化拒绝结果返回给图，由 Agent 调整方案或结束任务。MVP 不提供可绕过单次绑定的无限期通配批准。

重复批准使用客户端幂等键和审批版本实现去重。同一幂等键、同一请求重复提交返回首次回执，不再派发执行。不同幂等键属于新命令，仍须检查当前状态与版本；审批已经决定、已失效或版本变化时返回冲突及当前决策，即使新请求表达相同批准意见也不重复派发。

`resume` 调用成功返回也不能单独作为工具已完成的证据。模型决定继续、工具真正执行以及图 checkpoint 推进是不同的持久事实。

## 5. 取消与存储故障

RunManager 使用状态版本比较更新和数据库事务决定请求先后；不能只依赖进程内锁。取消与批准都需要检查当前版本，并在冲突后读取新状态重新判断。

状态检查与外部副作用无法构成一个数据库事务。因此取消表示“禁止新启动预留并停止或处置已预留执行”，不保证撤销已经发生的修改。取消与执行的仲裁见[统一准入](#execution-admission)，终结条件见[安全终结屏障](#termination-barrier)。取消先提交时，迟到结果可作为收尾证据，但不能把 Run 改为成功。重复取消遵循命令幂等与版本契约；终态不被改写。暂停、回答和引导之间的竞态由[人机协作验收](08-human-in-the-loop.md#hitl-acceptance)覆盖。

存储失效时，应急停止不得等待取消意图成功持久化：先关闭健康准入门并触发本机停止信号，ProcessSupervisor 停止现有执行并保留可用证据。此时不能响应持久取消已接受、宣告 `cancelled` 或释放 claim；存储恢复也不自动解除停止门或恢复图，须由 RunManager 核实和提交业务事实。详细失败语义见[故障与生命周期](07-reliability-lifecycle.md)。

<a id="recovery-protocol"></a>

## 6. 崩溃恢复与 reconcile

启动时扫描持有 claim 的非终态 Run，并保留取消意图、`pause_status/pause_generation` 和输入水位：`running/waiting_approval/waiting_input/cancelling` 转入 `recovering`；已经 `recovering` 的 Run 幂等继续协调；`recovery_required` 保留原状，只有新证据或明确核对请求才再次进入协调。queued 没有 claim，保留其暂停状态，只有 active 才可调度。`reconcile` 只能通过 RunManager 更新业务状态，按以下顺序判定：

1. 确认存储健康，读取账本、claim、取消/暂停意图、输入应用和应急停止证据；核对执行器和进程身份。lease 过期不能证明执行已结束，也不能解除暂停。
2. 先处理停止与启动预留：有取消意图则进入 `cancelling`，确认旧执行、图驱动器及其 checkpoint 写者已停止并处置预留或未知调用。满足[安全终结屏障](#termination-barrier)时直接提交 `cancelled`，不加载或运行旧图；证据不足时进入 `recovery_required`。
3. 没有取消意图时，也须确认旧执行已停止才可接管。可补记已证实的正常终态或安全失败终态；正常成功仍核对暂停、输入水位与结果上下文版本，安全失败不要求先消费输入。这些终结路径不要求旧图可运行，规则见[故障与生命周期](07-reliability-lifecycle.md)。
4. 仅在需要继续图时校验 checkpoint 所属 Run、图版本、状态结构版本及执行策略兼容性。不能兼容时保留原始数据并进入 `recovery_required`；用户仍可选择安全停止和终结。
5. 联合 checkpoint、等待点 revision、唯一继续意图、`input_applications` 和调用账本确定位置；按[输入协议](08-human-in-the-loop.md#input-protocol)补齐已写图的确认或接管原 prepared 批次。旧代次的完成证据先核实再换代；换代不能授权旧回调提交。已有结果复用，不确定调用不自动重试；等待点消费遵循[等待协议](08-human-in-the-loop.md#wait-protocol)。
6. 先修复等待/停靠事实。requested 且已证明到达安全边界时按原 generation 确认 paused；已有 paused 保持。仅 pause_status=active 且其余准入满足时，才分配执行代次并派发必要控制继续，优先应用输入后重规划；新模型与工具仍单独通过准入。

首次启动可能尚无 checkpoint。只有确认持久输入快照完整、调用账本中没有已启动操作、旧执行器已停止时，才能在原 Run 和原 graph thread 下从入口启动；缺失输入或执行证据时进入 `recovery_required`。

新执行代次用于拒绝旧执行器迟到的业务更新，但不能阻止旧 Shell 写磁盘或旧 checkpointer 完成存储写入。接管前必须同时验证旧执行器、图驱动器及其写者已停止，不能只更新 fencing 字段。无法证明时保持恢复阻断；已证实结束的旧代次输入确认与 prepared 批次接管按[输入协议](08-human-in-the-loop.md#input-protocol)执行。

checkpoint 恢复不回滚磁盘、Git 或外部系统。恢复前应核对相关文件版本；人为修改或外部工具产生的冲突必须显式处理。旧 checkpoint 不兼容、工具结果未知与业务输入不可恢复，应分别记录原因。

暂停期间允许读取和核对 checkpoint、补齐已经完成的持久事实；不因此执行新图步骤。若 paused 声明所需的停靠证据损坏，保留暂停控制并进入 `recovery_required`，展示“暂停保持、恢复受阻”，不得伪称可继续或自动清除 hold。

### 时序 A：等待 checkpoint 已保存，业务状态尚未更新

```text
调用计划和审批请求已保存 -> interrupt checkpoint 已保存 -> 进程崩溃
业务状态仍为 running -> reconcile 发现匹配的未决审批与等待点
确认旧执行已停止 -> 修复为 waiting_approval -> 保留原审批 ID
```

若审批请求已保存但等待 checkpoint 尚不存在，不能直接展示可执行审批。应从最后兼容 checkpoint 继续到等待点，并幂等复用请求；无法关联原调用时进入 `recovery_required`。

### 时序 B：已批准并恢复，但 checkpoint 仍停留在等待点

```text
批准及 resume intent 已保存 -> resume 已派发 -> 工具可能已执行
新的 checkpoint 尚未保存 -> 崩溃 -> 最新 checkpoint 仍显示 interrupt
```

此时不能仅因 checkpoint 仍在等待就重建待审批状态，也不能无条件重复执行 resume。必须检查原审批决策、resume intent 和稳定 `call_id` 的执行账本：

- 已有可信完成结果：恢复时复用结果，禁止再次执行该调用。
- 已记 `started` 但结果缺失：转 `recovery_required`，核实是否产生副作用。
- 能确认尚未取得启动预留且旧执行器已停止：按原等待点协议继续；旧批准失效则转入重新准备，工具仍须取得合法启动预留。
- 已有预留被核实为未执行并完成处置：恢复该处置结果，不把终结的调用改回 `planned`；需要重新执行时建立新调用并重新校验策略与审批。
- checkpoint 已经越过等待点：从最新位置继续，不再次向旧 interrupt 投递决策。

### 时序 C：副作用完成，结果未持久化

```text
工具 started 已提交 -> 文件已修改或 Shell 已返回 -> 结果保存前崩溃
reconcile 只能看到 started -> 标记 unknown -> 保留工作区 claim
```

对可验证文件操作，可以比对预期前后内容及版本辅助核实；不能仅凭“文件存在”推断成功。对任意 Shell、Git 或外部 MCP 调用，不承诺恰好执行一次，也不自动重试未知执行。

### 时序 D：取消期间崩溃，子进程状态不明

```text
取消意图已提交 -> 发出进程终止请求 -> 确认退出前崩溃
重启后保持取消意图 -> reconcile 无法确认子进程身份或退出
进入 recovery_required -> 保留工作区 claim -> 等待有效核实或处置
```

人工核实不是无条件解除隔离按钮。只有确认活动执行已停止、工具状态已处置，才能重新进入取消流程并终结。

### 时序 E：启动预留后取消，进程尚未创建

```text
begin_tool 提交 started -> 取消事务提交 -> 尚无 PID
取消器保留 claim 并等待预留持有者 -> 持有者确认未启动并保存证据
所有预留处置完成 -> cancelled 与 claim 释放同事务提交
```

若预留持有者失联，不能将“无 PID”当作未启动；走未知调用核实。若物理启动与停止信号竞态，则按活动进程停止并核实，不承诺命令从未启动。

### 时序 F：旧审批过期，控制恢复进入新等待点

```text
A1/revision 1 pending -> 过期事务写 refresh 意图并改 running
旧等待点消费 refresh -> 新 prepare_approval 步骤登记 A2/revision 2
新等待 checkpoint 已核实 -> A2 pending + waiting_approval -> 发布 A2
```

任一提交窗口崩溃时，根据旧意图、图位置和 revision 恢复；不能将 A2 批准值投递给 A1，也不能在 refresh 路径取得工具启动预留。批准后失效走相同的新步骤，但先消费已有的原继续意图；如出现引导则先经输入应用和重规划，暂停未解除则不派发该图继续。

## 7. Windows 进程管理与资源释放

首版 `controlled_local` 下，ProcessSupervisor 应使用 Windows Job Object 或经过验证的等效机制约束受管进程树，并检查创建、加入与退出是否成功。进程身份至少包含 PID 与创建时间，避免 PID 复用导致误杀；不能只记录一个 PID。未来 Linux 容器执行器复用 Run、账本、审批和准入协议，替换执行适配器；禁止容器能力不可用时静默回退到本机执行。

进程退出、超时及取消的具体实现必须覆盖 shell 启动的后代进程。启动阶段无法建立监管时，应拒绝启动受监管工具或在副作用前确定失败；已启动后无法确认监管或退出则进入 `recovery_required`。Job Object 不是文件、网络或凭据隔离沙箱。

关闭 SSE 连接、关闭会话页面和关闭窗口事件本身不能直接解释为取消。首版由桌面生命周期用例引导用户选择取消并退出或返回工作台，再显式提交取消并等待停止；非正常退出走恢复流程。

模型调用、Shell 和其他工具均需超时与取消适配。异步任务被取消不等于外部调用已停止，远端 MCP 操作尤其需要根据实际接口能力判定；未知结果保持隔离并说明原因。

## 8. 实现验收场景

| 场景 | 应观察到的结果 |
| --- | --- |
| 同 Session 连续提交两个任务 | 第一个非终态期间拒绝第二个创建请求，并返回已有 Run 引用 |
| 不同 Session 操作同 Workspace | 仅一个 Run 取得 claim，其他 Run 保持 `queued` |
| 两个不同 Workspace 的任务 | 可以并发，各自 Run 内工具仍串行执行 |
| 审批等待时新任务访问同 Workspace | 新任务不取得 claim，等待任务仍保有执行权 |
| 批准请求重复发送或客户端重连 | 只产生一个有效决策，不重复执行工具 |
| 批准与取消同时到达 | 按事务顺序决定；取消提交后不取得新启动预留，已有预留必须处置 |
| begin_tool 与取消交错，进程尚未创建 | 先取消则预留失败；先预留则保持 claim 直到确认未启动或已停止 |
| 审批过期或批准后前提变化 | 旧等待点仅消费匹配 revision，进入新步骤与 checkpoint 后才发布新审批 |
| 连续两轮审批失效，第二轮恢复后崩溃 | 不重复生成 revision，不将旧恢复值作为当前批准，不重复工具副作用 |
| 当前执行模式或策略摘要与批准不一致 | begin_tool 拒绝启动，重新评估策略及审批；不静默降级 |
| 取消写入前业务存储失效 | 关闭准入并尝试应急停止，报告未持久确认，不伪造终态或释放 claim |
| 等待 checkpoint 落盘后立即崩溃 | 自动修复为原审批等待状态，不生成重复审批 |
| resume 后、新 checkpoint 前崩溃 | 结合调用账本判定；未知副作用不会自动重放 |
| worker lease 过期但旧子进程仍活跃 | 不释放 claim，不启动第二个执行器 |
| 取消时有多级 Shell 子进程 | 全部确认停止后才记为 `cancelled` 并释放 claim |
| 取消时无模型或工具但存在在途图/checkpoint 写者 | 停止领取新段并核实全部写者结束后才终结；协程取消或旧 epoch 本身不足以释放 claim |
| 无法确认子进程停止或工具结果 | 保持 `recovery_required` 和工作区隔离 |
| 图已完成但业务终态尚未提交时崩溃 | 核实完整结果后补记终态，不重新执行已完成工具 |
| 终态 Run 收到迟到结果或审批 | 只记录可接受的审计事实，不改变终态 |
| 对失败或取消任务发起重试 | 新建 Run 和 graph thread，保留 `retry_of_run_id` |
| Session 中发起下一次任务 | 显式构建新上下文，不加载上一 Run 的 checkpoint |
| checkpoint 版本不兼容且需要继续图 | 进入 `recovery_required`，不静默丢弃或猜测迁移 |
| 取消中崩溃后旧图不可加载，进程已停止且账本可核实 | 独立完成安全取消和 claim 释放，不要求升级或运行旧图 |

暂停、问题到期、引导顺序、输入确认和等待值竞争的场景统一见[HITL 验收](08-human-in-the-loop.md#hitl-acceptance)。实现前需要通过故障注入验证关键提交窗口；只测试正常路径不足以证明审批和恢复正确。第一阶段允许对未知执行要求人工核实，但不能把未验证的恢复描述为自动保证。
