# 人机协同、暂停与运行中引导协议

版本：v0.4。日期：2026-12-05。状态：待实现设计；用户已确认安全边界暂停、引导优先处理及首版提问阻塞当前 Run。

本文是暂停、问题、运行中输入、等待值分配及图继续的规则归属文件；Run 业务状态转移仅由[生命周期](02-runtime-state.md#run-lifecycle)定义，执行守卫与停止收尾分别见[统一准入](02-runtime-state.md#execution-admission)和[安全终结屏障](02-runtime-state.md#termination-barrier)，字段、HTTP 和 SSE 见[数据契约](03-data-api-contracts.md)。问题、审批和暂停共用运行时控制入口，但各自保留独立语义，不构建另一套工作流引擎。

## 1. 用户行为与保证

| 行为 | 接受后的保证 | 不包含的含义 |
| --- | --- | --- |
| 暂停 | 持久关闭后续执行准入；当前已获准的操作到安全边界后确认暂停 | 不冻结操作系统进程，不承诺立即停下当前命令 |
| 继续 | 解除指定代次的手动暂停，由调度器检查其余条件 | 不批准工具、不回答问题、不跳过恢复、不重置预算 |
| 回答 | 将符合问题 schema 的答案持久保存，绑定原问题和 revision | 不成为新 Run，不隐式回答其他问题 |
| 引导 | 有序保存；当前操作结束后优先纳入上下文，重新评估未执行计划 | 不中途终止已运行命令，不撤销已有修改，不授予权限 |
| 取消 | 阻止后续执行并停止或处置当前执行，证据充分后终结 | 不保证文件恢复原样，也不能再继续同一 Run |

用户在 `queued/running/waiting_approval/waiting_input/recovering/recovery_required` 可提交引导或手动暂停；恢复中的输入只登记，不能借此绕过核实。`cancelling` 和终态拒绝新的暂停、继续、引导及回答。取消、健康故障和预算停止优先于手动控制。服务不可写时不能声称已接收命令。

回答按下文[问题协议](#question-protocol)接收，权限决定按[审批协议](02-runtime-state.md#approval-protocol)接收，手动暂停不替代这些守卫。recovering/recovery_required 中即使仍有旧 pending 记录，也拒绝新答案和权限决定，返回 RUN_NOT_READY；核实恢复原等待态后再提交。恢复中的引导、到期和撤回可登记事实/意图，但必须保留恢复状态，不能通过交互命令跳过核实。

## 2. 内聚职责与接口

| 组件 | 拥有的职责 | 约束 |
| --- | --- | --- |
| RunManager | 状态与准入规则、统一事务、版本和事件提交 | 不包含提示词、UI 逻辑或平台进程实现 |
| RunControl 用例 | pause/continue、代次校验和安全边界确认 | 复用调度和停止能力，不另建执行器 |
| HumanInteraction 用例 | 问题登记、答案校验、引导收件箱、应用确认 | 不决定工具权限，不直接调用供应商 |
| ApprovalService | 参数和策略绑定的权限决定 | 不把自然语言回答或引导推断成批准 |
| GraphAdapter | 问题等待点、边界 checkpoint、输入幂等应用和图继续 | 只报告事实；不绕过 RunManager 改状态 |
| ToolGateway / ModelGateway | 在每次启动预留时检查统一准入快照 | 各自负责操作结果、计量和恢复证据 |
| Desktop | 展示持久状态、提交类型化命令、保留未发送草稿 | 不自行恢复图，不把 HTTP 202 当成已暂停/已应用 |

这些是 runtime 内的用例边界，不要求独立进程或每项一个服务类。`conversations` 通过同一业务 Unit of Work 登记可见消息；框架 checkpoint 仍是独立存储。共享的是领域控制规则，不能让 HTTP、图节点和 Shell 分别实现不同的暂停判断。

<a id="pause-protocol"></a>

## 3. 暂停是独立控制维度

手动暂停使用独立 `pause_status=active/requested/paused`，初始为 active；不改变 Run 生命周期，因此 `waiting_input + paused` 和 `waiting_approval + paused` 都合法。

`pause_generation` 初始为 0，在 pause/continue 实际改变手动控制意图时递增。请求携带 `expected_pause_generation`；相同幂等键返回原回执，相同当前意图的新请求可返回无变化结果。`requested -> paused` 确认不增加 generation，但必须同时匹配原 generation、当前 epoch 和 requested；旧确认不能覆盖已经继续或再次暂停的状态。

| 当前手动状态 | 命令/事实 | 结果 |
| --- | --- | --- |
| active | pause | 递增 generation，关闭后续准入，进入 requested；已能证明静止时可同事务确认为 paused |
| requested | 安全边界已持久化 | 同 generation 确认为 paused，记录 boundary/checkpoint 引用 |
| requested / paused | continue | 校验 generation 后递增它并改 active；重新进入正常调度仲裁 |
| requested / paused | 再次 pause | 保持已有暂停意图，不创建另一暂停队列 |
| active | continue | 返回当前状态；不因点击继续重新派发一次执行 |

`queued` 可在没有 checkpoint 和 claim 时直接暂停，调度器跳过它；不抢占工作区。已有有效人工等待点且无活动预留时也可直接暂停。运行中则等当前有界操作结束、结果持久化并核实边界。恢复中只有完成安全性核实后才能宣告 paused，不能仅因没有协程就确认。

### 3.1 什么是安全边界

首版的操作粒度是一个完整工具调用、一次实际模型请求，或一次无外部副作用的图控制步骤。多文件补丁内部的逐文件 journal 是故障恢复机制，不是用户暂停点；该调用正常完成或按原失败协议退出后才停。工具批次中的每个 call 单独准入，模型自动重试的每次 attempt 也单独准入。

pause 与工具/模型启动预留按 SQLite 提交顺序仲裁：pause 先提交则不授予新预留；预留先提交则它属于当前操作，即使物理进程/请求尚未启动，也可在原授权及环境前提仍有效时完成。取消、健康故障、策略或文件前提失效仍可阻止其启动。暂停本身不将该 call 标成 cancelled，也不承诺物理启动时间绝对早于点击暂停。

确认 paused 必须满足：没有活动或未知执行、没有未处置预留、结果与计量已保存、图停靠位置可核实，当前图控制段及其 checkpoint 写者已完成。当前操作完成后的结果写入、边界 checkpoint、恢复核对和应急停止不被暂停门阻断。不可证明时显示 requested 或恢复问题，不能伪造已暂停。

长命令、网络请求仍受原有超时控制；paused 不是无限期冻结远端执行的能力。远端 MCP 状态未知时仍走恢复协议。界面显示当前操作及等待原因，用户可另行取消，但首版不增加“强停后从命令中间继续”。

### 3.2 调度与终结

暂停确认后释放计算槽位，保留已经取得的 Workspace claim 和 Session 未结束名额；排队暂停的 Run 仍不占 claim。人工等待同样释放计算槽位。暂停等待当前操作的时间仍计入活跃预算，确认静止后停止活跃计时，绝对截止时间继续计算。

继续只是清除手动门。仍等待回答/审批则保持等待；恢复尚未完成则只继续核实；有未应用输入则先处理输入；之后才可能开始模型或工具。调度唤醒可重复，实际执行必须由 epoch、预留和持久位置去重。

终结准入统一见[安全终结屏障](02-runtime-state.md#termination-barrier)。暂停先提交时暂存最终结果并停靠，继续后重新核对；成功先提交则暂停返回终态冲突。取消与安全失败可在保持手动暂停时完成，未应用输入按第 5.2 节保留状态和原因。

<a id="question-protocol"></a>

## 4. Agent 主动提问

Agent 可提出结构化 `QuestionRequest`：稳定 `question_id`、`question_revision`、提示、字段与选项、受支持的 `response_schema`、`allow_skip`、可选到期时间、`context_revision` 和 `based_input_seq`。首版支持有界文本、单选、多选、布尔和数值字段，由后端允许的 JSON Schema 子集校验，不执行模型提供的脚本或任意 UI 定义。一个问题可含多个字段。默认不设独立问题到期时间，仍受 Run 绝对截止时间限制；设置 expires_at 时由应用策略固定 expiry_action=replan/fail_run，不接受模型任意扩展停止策略。

登记新问题前必须证明支持方言中的字段有合法值，且至少一份满足全部必填字段的完整 AnswerCommand 能在 65536 字节内编码；发布时再次执行该准入守卫。整数区间必须包含整数，大小计算包含 UTF-8、转义、字段名、命令外壳及版本增长余量，不能只核对单字段上限。`allow_skip` 不豁免新问题的可回答性。不能证明时拒绝提案，保留有界错误供模型在原预算内重新规划；不先挂起再让用户处理无解表单。校验实现与历史兼容边界见 [contracts](../../contracts/README.md)。

首版同一 Run 最多一个阻塞等待点，审批和问题不能同时有效；准备中的等待点也占据这个名额。按用户确认，等待回答期间当前 Run 不执行其他模型或工具步骤，其他工作区的 Run 仍可调度。问题不是有权限的执行工具：模型提出问题，经运行时校验后由 GraphAdapter 挂起，不让 tools 直接访问 UI 或数据库。

问题状态为 `preparing/pending/answered/skipped/withdrawn/expired`：

1. 幂等登记 preparing 请求，将稳定 ID/revision 写入图，再在独立步骤进入 interrupt。
2. 核实 checkpoint、interrupt 与请求绑定；发布 pending 的短事务再次检查输入水位、上下文和有效期。事务中取得服务端 `server_now`，仅当 `expires_at` 为空或 `expires_at > server_now` 时才可发布。生成期间已有新引导则转入撤回处理；已经到期则将 preparing 记为 expired，进入既定到期处理，不先发布可回答问题。
3. 仅在 Run 为 waiting_input 且目标为 pending 时接受答案；同一事务校验 question version/revision、response_schema，并再次按事务时刻的服务端时间检查有效期。答案、输入序号、可见消息、唯一 answer 意图与回执同事务落库，Run 转移遵循[生命周期](02-runtime-state.md#run-lifecycle)。
4. skip 使用与 answer 相同的状态、版本和到期守卫，且仅 allow_skip 明确允许时接受；使用显式 disposition，不能把空字符串当跳过。跳过也进入输入日志，图收到结构化“未回答”。
5. 保存回答不等于图已经继续；手动暂停仍保留，恢复派发要等 continue。客户端离线不生成答案，不把超时当同意。

到期的判断不能依赖后台任务是否已经把 pending 改为 expired。发布、answer、skip 及到期处理都在短事务中使用同一有效期谓词；等于截止时刻已视为到期。若交互事务发现到期，原子记录 expired 和相应到期事实/控制意图，拒绝答案或跳过，不能保存 answer entry 后再补过期。定时器只唤醒该处理；其延迟或重复触发不延长有效期。并发答案与到期由数据库条件更新仲裁，已成功提交的 answered/skipped 不被随后到期覆盖。

回答已提交后不可原地修改或删除；补充用新引导表达。过期和引导可撤回未答问题，迟到回答返回冲突。已答问题保持历史答案，由后续引导重新评估。expiry_action=replan 时，到期产生结构化无回答结果，登记 withdraw；允许图继续后消费旧等待点并重新规划，必要时重新提问并消耗图预算。手动暂停期间保留意图，等待 continue。到期不默认选择选项，更不批准操作。

expiry_action=fail_run 时，登记 QUESTION_EXPIRED 确定失败原因，按[安全终结屏障](02-runtime-state.md#termination-barrier)收尾；此路径不需要消费 interrupt，不被手动暂停阻塞。恢复中的到期仍保留恢复状态，协调器完成证据核实后才终结。preparing 期间到期也占据原等待名额，直到按[等待协议](#wait-protocol)核实 interrupt 或证明该等待从未进入；不能制造虚构恢复值。Run 绝对截止时间另按预算协议处理，不能因为正在等人而无限延长。

<a id="input-protocol"></a>

## 5. 引导与回答的有序输入日志

原 `run_inputs` 仍保存任务初始输入快照，不能覆盖。新增 `run_input_entries` 追加运行中输入：`kind=guidance/answer`，稳定 ID、Run 内单调 `input_seq`、消息引用及结构化正文。答案另绑定 question/revision。暂停与审批是控制命令，不伪装成自然语言输入。

Run 保存 `received_input_seq` 和 `applied_input_seq`，初始均为 0。前者是最新接收序号，后者是已核实写入图上下文的连续前缀；`context_revision` 每应用一个持久批次递增一次。每个 model_step、工具计划、问题与审批记录所依据的 context_revision/based_input_seq。

接收引导的短事务必须一起完成：

1. 检查允许接收的 Run 状态和输入容量；按幂等键去重，分配 seq，保存 entry 与 Session 可见消息。
2. 更新 received_input_seq，记录回执与事件；从提交起，未消费输入阻止下一模型请求、下一工具预留和正常成功终结。
3. 将旧上下文下尚未取得预留的计划标为取消并保留 `superseded_by_input` 原因；失效相关未执行审批，撤回旧的未答问题。已执行和已预留操作保留原账本，当前操作按边界规则完成。
4. 存在旧图等待点时登记或复用其唯一继续意图，按下一节离开该等待点。无等待点时唤醒边界处理；手动暂停中只保存，不自动推动图。

接受引导不依赖高频变化的 expected_run_version，依赖幂等键和事务内状态检查；不能因一段模型输出使用户消息连续发送失败。接口配置单条字节数、待应用条数与总字节上限，明确返回 INPUT_TOO_LARGE 或 INPUT_BACKLOG_FULL，不静默截断或合并互相冲突的意见。

### 5.1 应用顺序与双存储恢复

到达边界且通过[图控制准入](02-runtime-state.md#execution-admission)时，先完成旧等待点的控制消费，再应用连续输入前缀，最后重新规划。按 seq 原样纳入上下文，可以连收多条但不颠倒顺序，不丢弃早先回答。批次使用以下三步协议：

1. 业务事务登记 prepared 的 `input_applications`，固定 `batch_id/from_seq/to_seq/previous_context_revision` 和输入 ID 摘要，并记录当前 `execution_epoch` 与 `expected_applied_input_seq`。要求当前水位等于该 expected 值，`from_seq=expected_applied_input_seq+1`；同 Run 至多一个 prepared 批次。重启复用批次身份与范围，不重新生成随机 ID 或扩大范围。
2. 单 Run 图驱动器将批次身份、执行代次、输入 ID、`applied_input_seq=to_seq` 和 `context_revision=previous_context_revision+1` 写入 checkpoint，并等待实际存储完成。只有 prepared 而尚未写图时，准入通过后继续原批次；不能脱离驱动器安排写入。
3. RunManager 核实 checkpoint 证据后，以条件事务确认：Run 仍非终态，提交者、Run 和批次的 execution_epoch 一致，批次仍为 prepared，当前 applied_input_seq 等于 expected_applied_input_seq，当前 context_revision 等于 previous_context_revision，输入 ID/范围及 checkpoint 的新水位和版本匹配。成功后才将批次改为 confirmed，推进水位及上下文版本并发出 applied 事件。已 confirmed 的同批次返回原结果，不再次推进；其他条件不匹配时停止确认并交协调器核实，不能覆盖新状态。

确认属于既有写入的收尾，可以在暂停或 cancelling 期间、终态提交前完成；它不授权新的图步骤。checkpoint 先成功、业务确认失败时，使用同一批次幂等补确认，不能重复追加输入。业务水位超前或 checkpoint 无法证明应用时进入恢复，不能凭模型文本补造证据。

接管前先核实旧图驱动器及其所有写者已停止，并在旧 epoch 仍匹配期间补确认已完成的批次。若批次确实尚未应用且仍需继续，新执行器在分配新 epoch 的接管事务中，比较旧 epoch、prepared 状态、预期水位及 revision 后只更新批次的执行代次，保持批次身份与范围；随后才可写图。旧执行器的迟到回调不能借新 epoch 提交，终态或 abandoned 批次不能接管。

新的输入可能在批次处理中到达。只确认固定 to_seq，不把后来的消息也标记已应用；准入仍检查两个水位相等。连续输入可能推迟下一操作，因此需有界队列与明显的待应用状态。应用阶段不调用模型做摘要；后续上下文裁剪必须保留这些尚未完成处理的指令及来源。

`applied` 只表示已进入持久上下文，不表示 Agent 理解正确或已完成要求。随后模型重新评估剩余计划，使用新 model_step 和新 call ID；可证明仍合适的动作也必须在新上下文下重新形成计划并通过策略/审批，不能沿用失效批准。当前已完成操作的结果保留，Agent 应基于真实结果调整。

模型请求执行期间收到引导，允许当前实际请求结束并结算费用；响应仍是历史事实，但基于旧上下文的工具计划和最终结论不可执行或用于正常终结。重试属于新请求，必须先处理待输入。已显示的文字不删除，可标明“引导前生成”，后续消息说明调整。

### 5.2 终态与未应用输入

引导事务与 succeeded 事务在业务库仲裁：引导先提交则旧结果不能成功终结；成功先提交则返回 RUN_NOT_ACCEPTING_INPUT，客户端保留草稿，由用户显式发起下一 Run。不得静默新建任务或将消息投进其他 Run。

取消或安全失败按[安全终结屏障](02-runtime-state.md#termination-barrier)停止调度，等待并核实在途图写者；不能在某个 checkpoint 仍可能提交时提前将批次 abandoned。若图已应用但业务水位尚未确认，能核实则在 Run 非终态时按第 5.1 节补确认；写者已停止但仍不能证明应用时，保留原因 `application_unconfirmed`，界面不得宣称已证明图从未看到。

终结事务将剩余 prepared 批次改为 abandoned，未应用 entries 标为 not_applied，保留原因和证据；applied_input_seq 不伪装推进。此后迟到 checkpoint 通知或确认请求只记录审计证据，不得将 abandoned 改为 confirmed、把 not_applied 改为 applied 或推进水位/revision，也不能重新打开 Run。新 Run 默认不把上一 Run 的未应用引导当成已处理要求；用户可显式带入，并保留来源和状态。

<a id="wait-protocol"></a>

## 6. 一个等待点只消费一个恢复值

继续意图扩展为绑定审批或问题的 `wait_kind + wait_revision + interrupt_ref + checkpoint_ref`，目标有确定外键。`kind=decision/answer/refresh/withdraw` 分别表达审批决定、问题回答、审批刷新和撤回等待；后两者只由内部用例创建。每个等待 revision 最多一条意图。

意图状态为 pending/dispatched/settled/superseded：pending 表示已持久保存但尚未派发；dispatched 表示按当前 dispatch_epoch 获准派发，不能证明图已消费；只有核实持久消费位置后才 settled。安全终结明确不再运行图时，未消费意图可 superseded 并记录原因；新引导本身不替换已有意图。派发结果不明时保留同一 ID/value 并进入核实，确认未消费且旧驱动器停止后才可按恢复协议重新派发，不创建第二个恢复值。

| 到达顺序 | 控制处理 |
| --- | --- |
| 引导先于答案 | 撤回 pending 问题，建立 withdraw；迟到答案冲突，不进入输入日志 |
| 答案先于引导 | 保留 answer 意图，答案 seq=N、引导 seq=N+1；消费一次后按序应用 |
| 已批准，工具尚未预留时收到引导 | 失效批准、取消旧 planned call，保留唯一 decision 意图，只用于离开旧 interrupt |
| 已有 refresh，又收到引导 | 保留原意图，消费后依据新输入水位转到 apply_inputs/replan，不再准备旧调用审批 |
| 引导发生于 preparing 与 checkpoint 之间 | 不发布过时问题/审批；核实真实等待点后绑定唯一 withdraw，不能猜 interrupt 引用 |
| 已越过原等待点 | 从当前持久位置处理输入，不再次 resume 旧 interrupt |

preparing 尚无可核实 interrupt 时，先持久保存撤回或到期事实和原等待名额，不创建带猜测引用的 resume intent。协调器确认图确实进入该等待点后，按原处理策略补唯一意图；若证明原步骤已停靠且从未进入等待，则直接释放名额并转入输入处理或重规划，不制造一个只为撤回而存在的 interrupt。确定失败走安全终结，不为退出等待而继续图。未核实前不准备第二个等待点。

等待进入与撤回使用同一 Run 控制用例仲裁，不能把 preparing 时保存的路由当作继续时仍有效的事实：

1. `prepare_wait` 后先持久停靠；继续原图时，`recheck_wait_entry` 重新读取业务库中的原等待 ID/revision、撤回/到期、输入水位及执行代次。到期使用当前服务端时间。撤回或到期先提交且已证实未进入时，返回 `withdrawn_unentered`，幂等结清原名额，不调用 interrupt。
2. 仍需等待时，在短事务中登记绑定原等待、原图位置、continuation 与 dispatch_epoch 的进入派发事实，再沿固定节点进入 interrupt。此事实只表示可能在途，不表示已有 interrupt，也不能发布 pending；不持有数据库事务等待图。其与撤回事务的提交顺序决定谁先获准处理。
3. 进入派发先提交后，撤回仍立即持久登记，但不能仅凭尚无 interrupt 引用释放名额。协调器核实该次驱动及写者结果：已持久进入则补原位置的唯一 withdraw；已停止且证实从未进入则持久登记未进入证据，撤销旧进入派发，允许原 `await_human` 节点返回 `withdrawn_unentered`。位置不明保持恢复阻断，不猜测或创建第二个等待。
4. `await_human` 只有在权威核实结果证明原等待从未进入、旧驱动及写者已停止且无已派发 resume 时，才可走未进入撤回分支；它不能凭当前 status=withdrawn/expired 跳过 interrupt。已有真实 interrupt 或正在消费原 intent 时，重入必须调用同一个 interrupt，消费同一个值。未进入分支与正常消费分支分别写各自的结清证据，均不追加答案正文。

上述进入派发及未进入证据属于待实现的 GraphAdapter/runtime 协议，不是新增 Run 生命周期或授权。其记录与 graph_version/state_schema_version 需在接入时版本化；没有这些证据的旧图不能猜补后继续。撤回可落库与安全释放名额是不同事实，暂停仍按既有控制门阻止图推进。

所有等待点消费后都经过控制路由：停止/恢复要求优先，其次手动暂停，其次待输入，再评估是否可执行。等待节点只返回控制结果和输入引用，答案正文由 apply_inputs 统一追加，不能在 resume 与输入应用时各追加一次。恢复载荷本身不含永久授权。已提交 answer/decision 的历史内容不因引导覆盖；图根据最新业务事实决定后继路径。

消费后、下一 checkpoint 前崩溃，复用相同意图和稳定批次/请求 ID。只有证实旧等待点已消费，或明确安全终结不再运行图，才能 settled/superseded。不能把旧意图删除再向同一等待点投第二个值，也不能在同一节点重入时动态重排 interrupt 顺序。

<a id="graph-continuation"></a>

## 7. GraphAdapter 的实现约束

适配器必须提供可验证的边界停靠、输入应用和继续能力，核心领域只使用不透明引用和领域结果。pause 是持久调度门，不假设 Python 协程、任意调用栈或子进程可序列化。

首版图在模型/工具前后设置显式控制节点，外部操作各自有界执行；每次推进只能取得一个受控执行段，完成后归还调度器。单 Run 图驱动器及其写者遵循[统一准入](02-runtime-state.md#execution-admission)和[安全终结屏障](02-runtime-state.md#termination-barrier)。节点前已有暂停则不进入下一执行段；在途段允许完成结果收尾及停靠 checkpoint。Adapter 内部使用何种 LangGraph 边界机制需原型验证，不能用取消 `ainvoke` 代替持久暂停或写入完成证明。

最终答复先成为持久完成候选，业务 succeeded 提交前保留可继续的提交边界。区分三个继续位置：已有 interrupt 时消费匹配意图；普通边界有待执行节点时从持久游标继续；当前图调用已返回完成候选但业务尚未终结且有新引导时，以显式 continuation 入口、稳定 continuation ID 和当前图状态，在同一 Run/thread 内开启下一规划段。后者不是新 Run，也不能调用没有目标 interrupt 的 `Command(resume=...)`、从旧入口重跑工具，或假设不可继续的 END 自动接收输入。

实现前锁定 LangGraph/checkpointer 版本，验证上述三条路径及崩溃窗口；如果适配器无法保证，先调整图分段方式，不让 UI/API 声称具备暂停恢复。这项验证是首个闭环的前置任务。

<a id="hitl-acceptance"></a>

## 8. 前端与验收

界面同时展示生命周期、pause_status、待处理交互、输入水位与连接健康。典型文案包括“正在暂停，当前测试仍在运行”“已暂停，等待回答”“已回答，等待继续”“引导已收到/已应用”。引导回执绑定 input_id，不用模型是否开始输出来猜应用状态。

非终态 Session 禁止再创建并行 Run，但保留面向当前 Run 的引导输入框和明确的问题回答区。问题回答、权限批准与普通引导分别提交。回答/批准在 paused 时可保存并提示等待继续；恢复中显示核实入口，不能用普通继续按钮冒充恢复批准。

| 验收场景 | 必须观察到的结果 |
| --- | --- |
| pause 与 begin_tool/模型预留竞争 | 以提交先后决定当前操作；暂停先提交不产生新预留 |
| 多文件补丁中暂停 | 整个当前调用收尾后停；不以暂停打断 journal |
| requested 后 continue，旧暂停确认迟到 | generation/状态不匹配，旧确认不能重新暂停 |
| 暂停期间回答或批准 | 持久化成功但无图派发/工具执行，继续后再检查有效性 |
| 引导与审批/回答/到期竞争 | 每个等待点最多一个恢复值，旧批准失效，答案顺序确定 |
| prepare_wait 静态停靠后撤回或到期 | 继续时重读等待事实，未进入则结清，不产生仅为撤回的 interrupt |
| 等待进入派发后撤回或崩溃 | 已进入消费原 intent；已停止且证实未进入才走未进入分支；未知保留名额且不新建等待 |
| 问题生成期间收到引导 | 不发布旧上下文的可回答问题 |
| 问题已到期但定时器尚未运行，随后发布/answer/skip | 事务按服务端时间判定到期，不发布 pending、不保存答案；重复到期处理不覆盖已答结果 |
| 旧模型响应迟到、正在退避 | 保存结果/计费，但旧计划不执行，新请求先检查输入与暂停 |
| 输入 checkpoint 已存、业务确认前崩溃 | 按输入 ID 与 batch_id 补确认一次，不重复拼接 |
| 输入 checkpoint 写入期间取消，或旧 epoch 确认迟到 | 等待并核实写者后再终结；不匹配 epoch/prepared/预期水位和 revision 的确认不能推进业务状态 |
| Run 已终结或批次 abandoned 后收到确认 | 只留下审计证据，不推进水位，不改写 not_applied 或 abandoned |
| 暂停或输入待应用时取消/预算耗尽 | 可安全终结，未应用消息可见，不能为应用消息重新执行 |
| 图结束与引导竞争 | 成功事务先后可判定；必要时从显式 continuation 入口处理 |
| 暂停后重启、UI 断线 | reconcile 保留暂停意图；快照恢复输入状态和交互版本 |
| 恢复中回答/批准，或等待项过期 | 新答案/决定拒绝；内部失效可落库但不跳出恢复状态 |
| 暂停中问题到期 | replan 保留意图等待继续；fail_run 核实后安全失败，不依赖消费 interrupt |
| 暂停期间用户修改代码 | 继续前核实文件前提，旧批准和旧验证证据不能盲目复用 |
| 队列超限、重复提交、旧版本继续 | 明确拒绝或返回原回执，消息不丢失、不重复执行 |

上述为运行时验收要求。当前仅有问题发布纯守卫及等待拓扑的真实 SDK/内存桩回归，具体证据见 [整改记录](00-design-governance.md)，不代表数据库竞争、持久写者核实或完整 HITL 已实现。首版范围是单用户、每 Run 单阻塞交互；多人审批、并行分支多问题和在进程中间冻结/继续不纳入当前协议。
