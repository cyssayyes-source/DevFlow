# 数据、API、事件与界面契约

版本：v0.4。日期：2026-12-05。状态：目标逻辑设计，不是已部署的接口。

本文依赖[系统架构](01-system-architecture.md)和[运行状态设计](02-runtime-state.md)。状态转换规则以运行状态文档为准；本文规定这些规则如何持久化、对外暴露和展示。

文件与验证记录的细节以[工具协议](04-tool-file-protocol.md)为准，模型计量以[模型协议](05-model-protocol.md)为准，执行环境与完整性分别见[沙箱](06-sandbox-security.md)及[生命周期](07-reliability-lifecycle.md)。本文维护公共数据契约，不复制这些协议的全部内部步骤。

暂停、主动提问、运行中引导及等待点控制以[人机协同协议](08-human-in-the-loop.md)为准；本文定义其可持久化和可验证的外部契约。

机器契约已落实到 [contracts/](../../contracts/README.md)：OpenAPI 3.1、JSON Schema 2020-12、模块交互与工具注册定义，以及离线校验、契约测试和版本迁移预检。字段类型、枚举、必填项与大小上限以该目录为准；事务和副作用行为仍由本组设计文档定义。后端服务、数据库迁移与执行器尚未实现。

本文 v0.4 的新增消息来源、模型配置/续接和输入确认字段通过独立的 v2 机器契约表达，保留冻结 v1 与旧读取入口。新字段不能发送给 v1 的闭合对象；具体覆盖和仍待实现的接口见[规范索引](00-design-governance.md#contract-alignment)及 [contracts](../../contracts/README.md)，不能从契约版本推断运行时已实现。

## 1. 身份与事实来源

```mermaid
erDiagram
    WORKSPACE ||--o{ SESSION : contains
    SESSION ||--o{ MESSAGE : keeps
    SESSION ||--o{ RUN : starts
    RUN ||--|| GRAPH_THREAD : identifies
    GRAPH_THREAD ||--o{ CHECKPOINT : persists
    RUN ||--o{ TOOL_CALL : plans
    TOOL_CALL ||--o{ APPROVAL : requests
    APPROVAL ||--o| RESUME_INTENT : decides
    RUN ||--o{ HUMAN_QUESTION : asks
    HUMAN_QUESTION ||--o| RESUME_INTENT : answers
    RUN ||--o{ RUN_INPUT_ENTRY : receives
    RUN ||--o{ INPUT_APPLICATION : confirms
    RUN ||--o{ RUN_EVENT : emits
    WORKSPACE ||--o| WORKSPACE_CLAIM : reserves
    RUN ||--o| WORKSPACE_CLAIM : holds
```

GRAPH_THREAD 和 CHECKPOINT 是框架逻辑概念，不要求业务库创建同名表。Run 刚创建时 checkpoint 数量可以为零。RESUME_INTENT 的审批和问题关系是互斥的可选归属，不能同时绑定两者。重新审批可以为同一 call 创建新的审批记录，但同时最多存在一个当前审批；工具计划变化时必须使用新 call。

| 数据 | 权威来源 | 其他组件的使用方式 |
| --- | --- | --- |
| 当前代码、未提交修改 | Workspace 文件系统 | 检索和 checkpoint 只保存引用或历史证据 |
| Run 状态、审批、执行事实 | 业务 SQLite | 通过 RunManager 读写，前端为投影 |
| 图消息、游标、interrupt | LangGraph checkpointer | 通过 GraphAdapter 访问，不向 UI 暴露框架对象 |
| 跨 Run 对话 | conversations 的消息和摘要 | 新 Run 显式构建输入，不继承旧图线程 |
| 向量和符号索引 | 可重建的派生索引 | 命中后重新验证当前文件 |
| 遥测 | 本地基础记录与可选 Langfuse | 不决定任务是否执行或成功 |

标识使用应用生成的稳定 ID，例如 UUID；不依赖模型供应商 ID 的全局唯一性。时间以 UTC 存储，API 使用带时区的 RFC 3339，界面按用户时区显示。Run、审批和工具定义均有独立版本，事件序号与资源版本不可混用。

## 2. 逻辑数据模型

下表定义职责和关键字段，编码阶段再落地完整迁移、类型、长度及 CHECK 约束。

| 表/记录 | 关键字段 | 所有者与约束 |
| --- | --- | --- |
| `workspaces` | `id`, `name`, `canonical_root`, `root_identity`, `created_at` | workspaces；按真实路径和文件系统身份去重，拒绝重叠根目录 |
| `sessions` | `id`, `workspace_id`, `title`, `archived_at`, `created_at` | conversations；MVP 创建后不切换工作区 |
| `messages` | `id`, `session_id`, `run_id`, `role`, `content`, `status`, `version`, `content_offset`, `created_at` | conversations；保存用户输入、可见答复草稿与最终答复，不把内部 tool 消息直接加入跨 Run 对话 |
| `messages` 来源字段 | `source_model_step_id`, `source_attempt_id`, `source_input_entry_id`, `based_input_seq`, `context_revision`, `usage_class`, `superseded_reason` | conversations；usage_class=process/run_result/superseded，独立于文本完整性 status；模型响应关联其原始来源，不把旧回答改标新上下文 |
| `runs` | `id`, `session_id`, `workspace_id`, `status`, `version`, `graph_thread_id`, `graph_version`, `state_schema_version`, `retry_of_run_id`, `execution_mode`, `execution_policy_digest`, `execution_workspace_ref` | runtime；状态唯一写入入口是 RunManager，执行模式创建后不静默切换 |
| `runs` 执行字段 | `execution_epoch`, `worker_identity`, `lease_until`, `cancel_requested_at`, `started_at`, `finished_at` | runtime；身份含可核实进程创建信息，lease 过期不释放 claim |
| `runs` 手动控制字段 | `pause_status`, `pause_generation`, `pause_requested_at`, `paused_at`, `pause_boundary_ref` | runtime；active/requested/paused，独立于生命周期；generation 防旧命令覆盖新意图 |
| `runs` 输入与等待字段 | `received_input_seq`, `applied_input_seq`, `context_revision`, `blocking_approval_id`, `blocking_question_id` | runtime；水位与 revision 初始 0；两个阻塞等待引用至多一个非空，引用归属本 Run |
| `runs` 结果字段 | `last_event_seq`, `result_message_id`, `validation_status`, `error_code`, `error_summary`, `recovery_reason` | runtime；验证结论与执行状态分离，错误信息脱敏 |
| `run_inputs` | `run_id`, `trigger_message_id`, `source_message_ids`, `context_snapshot_ref`, `config_snapshot`, `input_hash` | runtime；每 Run 一条初始快照，不被运行中输入覆盖；固定历史来源、模型/工具/策略版本及预算，不保存密钥 |
| `run_input_entries` | `id`, `run_id`, `input_seq`, `kind`, `message_id`, `question_id`, `question_revision`, `disposition`, `payload`, `payload_hash`, `received_at`, `status`, `not_applied_reason` | runtime；guidance/answer 的追加输入；正文和身份不可变，状态 received/applied/not_applied 由用例更新；answer 含 submitted/skipped 结果 |
| `input_applications` | `batch_id`, `run_id`, `execution_epoch`, `expected_applied_input_seq`, `from_seq`, `to_seq`, `input_ids_hash`, `previous_context_revision`, `context_revision`, `status`, `checkpoint_ref`, `confirmed_at`, `abandonment_reason` | runtime；prepared/confirmed/abandoned；先固定批次，再写图，最后以条件更新确认水位；不保存另一份可变输入正文 |
| `workspace_claims` | `workspace_id`, `run_id`, `acquired_at` | runtime；工作区唯一占用，已执行 Run 暂停、等待交互及人工恢复期间保留 |
| `tool_calls` | `id`, `run_id`, `plan_step`, `ordinal`, `provider_call_id`, `tool_name`, `tool_version`, `arguments`, `arguments_hash`, `cwd`, `preconditions`, `execution_policy_digest`, `recovery_class`, `status` | runtime；执行账本，以 id 为稳定 call_id；started 包含未物理启动的预留 |
| `tool_calls` 结果字段 | `execution_epoch`, `process_identity`, `started_at`, `finished_at`, `result_ref`, `result_hash`, `exit_code`, `uncertainty_reason` | runtime；结果与原参数共同用于恢复，不以 exit_code 单独证明任务完成 |
| 导入调用的目标字段 | `target_binding` | 仅 ImportResult 使用，绑定 source_run_id、冻结 artifact/hash、execution_workspace_ref、原始 target_workspace_id/root_identity、基线与逐文件前提；普通文件工具无任意 root 参数，详见 06 |
| 调用/问题/审批的上下文字段 | `context_revision`, `based_input_seq` | 分别保存于 model_steps、tool_calls、human_questions、approvals；旧响应、计划和交互不能用于新上下文的执行 |
| `approvals` | `id`, `run_id`, `call_id`, `approval_revision`, `version`, `status`, `decision`, `decided_at`, `invalidated_at`, `invalidation_reason`, `binding_hash`, `policy_version`, `execution_policy_digest`, `preconditions`, `expires_at`, `interrupt_ref`, `checkpoint_ref`, `decision_request_id` | runtime；revision 区分等待轮次，version 控制并发；历史 decision 不因失效删除 |
| `human_questions` | `id`, `run_id`, `question_key`, `question_revision`, `version`, `status`, `prompt`, `response_schema`, `allow_skip`, `expires_at`, `expiry_action`, `interrupt_ref`, `checkpoint_ref`, `answer_input_id`, `withdrawal_reason` | runtime；preparing/pending/answered/skipped/withdrawn/expired；expiry_action=replan/fail_run 由应用策略确定；同 question_key 的新 revision 使用新请求 ID，不重开旧问题 |
| `resume_intents` | `id`, `run_id`, `wait_kind`, `approval_id`, `question_id`, `wait_revision`, `kind`, `payload_ref`, `expected_interrupt_ref`, `expected_checkpoint_ref`, `status`, `dispatch_epoch` | runtime；绑定一个审批或问题；kind=decision/answer/refresh/withdraw，内部控制不等于授权；回答载荷引用稳定 entry |
| `run_events` | `run_id`, `seq`, `type`, `schema_version`, `run_version`, `occurred_at`, `payload` | runtime；主键为 `(run_id, seq)`，同 Run 严格有序 |
| `command_receipts` | `scope`, `idempotency_key`, `request_hash`, `response_status`, `response_body`, `created_at` | 应用层；命令重复投递去重，同键不同载荷冲突 |
| `artifacts` | `id`, `run_id`, `kind`, `path`, `content_hash`, `size`, `created_at`, `classification`, `source_artifact_id`, `projection_rule_version` | runtime；restricted_raw/redacted_projection 分离，原件和投影各有 ID/hash；path 仅为内部存储字段，外部只返回受管引用；安全规则由 06 拥有 |
| `workspace_snapshots` | `id`, `run_id`, `workspace_id`, `call_id`, `kind`, `manifest_ref`, `manifest_hash`, `coverage` | runtime；不可变的基线/命令前后观察，包含真实根身份；详见工具协议 |
| `change_sets` / `file_changes` | 变更集、call、顺序、路径、前后存在状态/hash/身份、before-image、状态与证据 | runtime；逐文件 journal，同 call 的补丁不得整份盲目重放；完整字段见工具协议 |
| `validation_records` | Run/call、作用域、前后输入清单、环境摘要、observed_result、结果引用与重跑关系 | runtime；历史不可变，当前适用性另行计算 |
| `model_steps` | `id`, `run_id`, `version`, `status`, `input_ref/hash`, `based_input_seq`, `context_revision`, `provider_id`, `model_id`, `api_profile`, `config_version`, `current_attempt_id`, `accepted_attempt_id`, `response_ref`, `continuation_ref` | runtime；逻辑决策与唯一采纳响应，续接引用按 provider/profile/schema_version 绑定 |
| `model_attempts` | `id`, `model_step_id`, `attempt_no`, `execution_epoch`, `status`, `request_id`, `local_finished_at`, `local_retirement_ref`, `response_complete`, `response_ref`, `usage`, `measurement_quality`, `finish_reason`, `error_class` | runtime；每次实际请求单独预留/结算，响应与计量完整性分离；处置证据由 runtime 核实，不能只凭 Provider 返回的结束时间释放请求所有权；状态和采纳协议由 05 拥有 |
| `budget_accounts` | `run_id`, `version`, `limits`, `consumed`, `reserved`, `active_seconds`, `deadline_at`, `measurement_quality` | runtime；预留和结算与 attempt 原子更新，恢复不重置额度 |
| `recovery_resolutions` | Run/call、预期版本、判断、证据来源、说明、evidence_ref、处置时间 | runtime；追加记录人工/机器核实与未消除的不确定性，不伪造成功结果 |

graph/checkpointer 表由其适配器管理。建议业务库和 checkpoint 库使用两个本机 SQLite 文件，分别迁移和备份，显式接受跨库没有原子提交的事实。恢复协议不能依赖跨文件数据库事务。

同一表的“字段组”仍属于同一实体，不表示拆出额外表。首版 worker lease 可直接保存在 runs 中，无需独立的分布式租约服务。

### 2.1 数据库约束

- 对 `runs.session_id` 建立非终态部分唯一索引，排除的终态仅为 `succeeded/failed/cancelled`；同 Session 至多一个未结束任务。
- `runs.graph_thread_id` 唯一且创建后不可变，逻辑映射固定为 `devflow:run:<run_id>`。`checkpoint_id` 是框架生成的不透明值，不解析其内部结构。
- `workspace_claims.workspace_id` 为主键、`run_id` 唯一；通过外键及事务校验确保 claim 与 Run 属于同一工作区。
- Run 的 Session 与 Workspace 必须匹配，可通过 `(session_id, workspace_id)` 组合外键保证，不能只校验两个 ID 分别存在。
- Tool call 的 `(run_id, plan_step, ordinal)` 唯一；审批与 call 的 Run 归属也必须一致。
- 同 call 至多一个 `preparing/pending` 审批；每条审批最多一个 resume intent。重新审批使用新审批 ID 和新绑定。
- `(call_id, approval_revision)` 唯一；revision 只增不减，新等待点与该 revision 绑定。旧 revision 的迟到决定不能授权新调用。
- `runs.pause_status` 与 `pause_generation` 有 CHECK 约束，generation 非负且只增不减；暂停确认必须匹配 requested、generation 与 epoch。终态仅保留控制历史，不再接受 continue。
- `0 <= applied_input_seq <= received_input_seq`；`(run_id, input_seq)` 唯一。分配序号与写 entry 同事务，不跳号；正文不可改，补充使用新 entry。每个问题至多一个 answer entry，answer 的 Run、revision 和 message 归属必须一致。
- `input_applications` 的 `(run_id, context_revision)` 与 batch_id 唯一；同 Run 至多一个 prepared 批次，批次起点必须为上一已确认水位加一。范围和输入 ID 摘要首次准备即固定；checkpoint 已含 batch_id 时幂等补确认，不再次应用。abandoned 仅用于安全终结，记录未完成核实的原因，不凭连续序号推断正文已经进入图。
- 应用确认使用条件更新：Run 非终态、epoch 匹配、批次仍 prepared、当前 applied_input_seq 等于 expected_applied_input_seq、上下文等于 previous_context_revision，并核实完整 checkpoint 绑定。接管仅在旧写者停止且按恢复协议处理原批次后更新 epoch；终态/abandoned 的迟到确认只进入审计。
- `human_questions` 的 `(run_id, question_key, question_revision)` 唯一。Run 的 blocking_approval_id/blocking_question_id 通过互斥 CHECK 和复合外键约束；登记 preparing 时原子取得等待名额，直到旧等待点已核实消费、证明从未进入且步骤已停靠，或安全终结才释放，不能因撤回就过早创建第二个 interrupt。
- resume intent 的 approval_id/question_id 恰有一个非空，wait_kind 与之匹配；分别建立 `(run_id, 目标ID, wait_revision)` 复合外键和目标 ID 的部分唯一索引。approval 允许 decision/refresh/withdraw，question 允许 answer/withdraw；不使用无法校验归属的任意字符串 wait_id。
- 文件变更、验证、模型步骤、预算和恢复证据必须与所属 Run/Workspace 一致，跨模块引用采用外键和用例校验；正文引用只指向受管 artifacts。
- 预算预留与实际尝试登记同事务；heartbeat 和流式正文更新各自版本，不无意义增加 Run 控制版本，避免正常取消被高频事件饿死。
- `(model_step_id, attempt_no)` 唯一；同 step 至多一个未处置本地 attempt，可用 local_finished_at IS NULL 的部分唯一索引结合 step CAS 保证。current_attempt_id/accepted_attempt_id 以组合外键确认属于本 step；accepted 响应只登记一次，旧响应不能覆盖。
- result_message_id 必须属于本 Run 且是完整的正式结果消息；来源 step/attempt/input entry 与 message 的 Run 归属匹配。流完整性不自动赋予 run_result 资格，来源细则见下一节。
- `command_receipts` 的 `(scope, idempotency_key)` 唯一；Run 终态不能再被通用 UPDATE 改成非终态。
- 状态、版本递增、外键、必填终结字段均由 schema 与应用用例共同验证；开启 SQLite 外键检查。

Windows 下不能只将根路径转小写作为身份去重：junction、符号链接、UNC 或别名可能指向同一目录。首版拒绝重叠工作区，并基于真实根路径/文件系统身份确认；需要权限才能解析时给出错误，不降级为未经检查的路径。

### 2.2 子状态与规则引用

审批的状态、绑定 hash 和刷新协议以[审批规则](02-runtime-state.md#approval-protocol)为准。问题的 preparing/pending/answered/skipped/withdrawn/expired 及时间校验由[问题协议](08-human-in-the-loop.md#question-protocol)定义。resume_intents 的 pending/dispatched/settled/superseded 与唯一恢复值由[等待点协议](08-human-in-the-loop.md#wait-protocol)定义。本文只定义其存储与接口映射，不另维护子状态转移副本。

<a id="message-provenance"></a>

### 2.3 消息来源与跨 Run 上下文

status=draft/final/partial 只描述可见正文是否完整，不能用于判断业务结果是否仍有效。usage_class=process/run_result/superseded 描述用途；来源字段首次持久保存即固定，变更用途有版本和事件。模型消息绑定 source_model_step_id/source_attempt_id 及其 based_input_seq/context_revision；用户引导/答案绑定 source_input_entry_id；初始用户消息通过 run_inputs.trigger_message_id 关联。

Run 终结事务发布新的规范结果消息并设置 result_message_id，usage_class=run_result；它可为成功答复或带已知限制的失败/取消摘要，明确来源，不把旧模型输出改标成新上下文。过程完整答复即使 status=final，也不自动成为正式结果；引导后失效的候选标为 superseded，历史文本保留。

新 Run 默认选择各来源 Run 的 result_message_id 与具有明确作用域的用户消息；后续 guidance/answer 核对 entry 的 applied/not_applied 状态及原问题。未应用内容需用户明确带入，不能伪装成此前已完成要求。过程消息仅按显式上下文策略带来源选择；摘要保留 source_message_ids 和选择版本，排除失效结论。供应商续接字段不进入跨 Run 摘要。

验收：旧上下文完整答复 A -> 引导 -> 有效答复 B -> 新 Run，默认上下文包含 B 而非 A；输入未应用时正确标注，重连后来源及用途可恢复，不由前端凭时间猜测。

上述来源资格是记忆与摘要选择的前提；作用域、失效、精确引文、装配清单及压缩发布见[记忆与上下文规则](11-memory-context-compaction.md)。压缩不改变消息用途、输入水位或 context_revision，新增元数据按该文第 9 节演进机器契约。

## 3. 事务边界与启动恢复

每项控制面变更在短事务内写业务事实、递增资源版本、分配 Run 事件序号并保存事件。外部操作始终在事务外执行。数据库通知只唤醒流读取器，SSE 数据仍从已提交事件读取。

| 事务 | 一起提交的事实 | 提交后动作 |
| --- | --- | --- |
| 创建 Run | 用户输入、Run、固定配置和来源引用、创建事件、命令回执 | 唤醒调度器；实际上下文在取得工作区后装配并持久化 |
| 启动 Run | 校验 queued 且 pause_status=active、取得 claim、分配 epoch、改 running、启动事件 | 构建持久输入快照，先处理已排队输入再执行模型/工具 |
| 登记工具计划 | 稳定 call ID、完整参数和计划版本、计划事件 | 将同一 ID 写入图状态；两侧可核实后才可执行 |
| `begin_tool` | 检查 Run/取消/暂停/输入水位/上下文/epoch/claim/批准及策略、条件更新 planned 为 started、事件 | 取得启动预留后经过本机启动协调点；取消必须处置尚无 PID 的预留 |
| 建立交互等待 | 核实框架等待点、当前上下文及服务端有效期；对应交互 pending、Run 等待态、事件 | 仅发布有效请求；过期问题按 08 的同事务条件仲裁 |
| 提交审批决定 | 校验 waiting_approval、决策、resume intent、Run running、版本及事件、命令回执 | 派发器检查取消、暂停、健康和执行权后 resume；仍须按当前输入路由 |
| 审批刷新 | 旧审批失效、绑定旧等待点的 refresh 意图和事件；waiting_approval 转 running，恢复态保持 | 允许继续时消费旧等待点，经控制路由重新准备或应用输入；不执行工具 |
| 暂停/继续 | 校验 pause_generation、变更手动意图、控制事件和回执；暂停立即关闭新预留 | 暂停等待边界，继续仅唤醒调度；确认暂停另核实持久边界 |
| 接收引导 | 有序 entry 与 Session 消息、received_input_seq、旧计划/交互失效与唯一等待控制意图、事件和回执 | 当前操作结束后优先应用；暂停中只登记 |
| 提交问题答案 | 校验 waiting_input/pending、版本及 expires_at 为空或大于 server_now；问题 answered/skipped、entry/消息、意图、Run running、事件和回执 | 受问题协议约束；到期定时器不承担授权判断 |
| 问题到期 | preparing/pending 按 server_now 条件更新为 expired，记录版本/事件、控制意图或失败原因；恢复态保持 | 分支遵循问题协议 |
| 准备输入应用 | 检查当前执行权与手动门，固定连续输入范围、batch_id 和 prepared 记录 | 幂等写含该批次身份的 checkpoint，崩溃后复用原批次 |
| 确认输入应用 | 按 2.1 条件核实 epoch/Run/批次/预期水位及 checkpoint，再写批次、entries、水位与事件 | 终态或 abandoned 后不补写当前投影，详见 08 |
| 模型请求准入/结算 | 公共准入及 step CAS、唯一当前 attempt、预算预留/结算、事件；采纳响应绑定 accepted_attempt_id | 请求身份与迟到结果以 05 为准，旧结果不得生成新计划 |
| 接受取消 | 取消意图、cancelling 或未启动任务的 cancelled、审批失效、事件、回执 | 停止新执行，终止并核实已有执行 |
| 终结 Run | 满足 02 安全终结屏障后，原子保存正式结果消息/引用、终态、finished_at、终结事件、释放 claim；失败/取消处置剩余输入和等待 | 必须先排空或核实图控制与 checkpoint 写者；不会因为模型/工具结束就提前释放 |

新运行的 `run_inputs` 先固定触发消息和配置；上下文快照装配完毕后写入引用和 hash，之后不因恢复悄悄改写。若崩溃时尚无完整快照且无法证明安全重建，则进入人工恢复；不把缺少记录理解为执行从未发生。

跨业务库与图存储不原子；具体崩溃窗口只在[恢复协议](02-runtime-state.md#recovery-protocol)和[输入应用协议](08-human-in-the-loop.md#input-protocol)维护。存储故障行为引用[生命周期](07-reliability-lifecycle.md)，本表仅规定事务内事实，不另定义恢复流程。

## 4. HTTP API

新客户端使用显式前缀 `/api/v2`，`/api/v1` 保留其冻结结构；协商失败不静默切换或丢弃新字段。桌面端只依赖该契约，经 Electron 主进程连接本地或后续远端后端。所有请求均经过后端鉴权，审批同样不能绕过。两版路径的资源结构相同，具体请求/响应按对应 OpenAPI 校验。

| 方法与路径 | 用途 | 主要响应 |
| --- | --- | --- |
| `GET /health` | 后端健康和准入状态，含 schema/协议版本及能力摘要 | healthy/storage_fault/reconciling、durable 标志；健康正常返回 200，否则 503；不泄露凭据 |
| `POST /workspaces` | 注册后端可访问的工作目录 | `201` Workspace；路径重复或重叠返回 `409` |
| `POST /sessions` | 在一个 Workspace 创建 Session | `201` Session |
| `GET /sessions` | 获取会话列表，使用不透明分页游标 | Session 摘要及当前 Run 状态 |
| `GET /sessions/{id}/messages` | 分页获取已保存对话 | 消息、来源 Run、完成状态 |
| `POST /sessions/{id}/runs` | 保存输入、模型与预算配置、明确 execution_mode 并创建 Run | `201` queued Run；Session 忙时 `409`；隔离能力不满足时拒绝，不能降级 |
| `GET /runs/{id}` | 获取一致业务快照 | Run、pause_status/generation、问题/审批 revision、输入水位与有界条目、工具/变更摘要、消息偏移、预算、历史验证证据、last_event_seq |
| `GET /runs/{id}/events` | 从游标接收 SSE | 持久事件流和无 ID 心跳 |
| `POST /runs/{id}/pause` | 请求安全边界暂停 | `202` requested 或 `200` 已核实 paused；不保证当前操作立即停止 |
| `POST /runs/{id}/continue` | 解除指定代次手动暂停 | `202` active 及其余阻断原因；无变化可 `200`，不承诺已经开始执行 |
| `POST /runs/{id}/inputs` | 向当前 Run 追加引导，kind 固定为 guidance | `201` input_id、input_seq、received 和最新控制状态；终态/取消中 `409` |
| `GET /runs/{id}/inputs` | 按 after_input_seq 分页查询输入与应用状态 | 条目及水位，单条正文超限不接受；不依赖短期 SSE 历史重建输入 |
| `POST /questions/{id}/answer` | 提交结构化答案或明确 skip | `202` 答案 entry/唯一意图与当前 Run；过期、撤回或已答 `409` |
| `POST /runs/{id}/cancel` | 请求取消 | `202` 当前取消状态；已终结可 `200` 返回既有终态 |
| `POST /approvals/{id}/decision` | 提交批准或拒绝 | `202` 持久决策及最新 Run；冲突 `409` |
| `POST /runs/{id}/recovery` | 对 recovery_required 请求核对及提交核实信息 | `202` recovering；已在 recovering 返回当前进度，其他状态 `409` |
| `POST /runs/{id}/retry` | 对 failed/cancelled Run 创建新任务 | `201` 新 Run 与 retry_of_run_id；非终态返回 `409` |
| `GET /runs/{id}/artifacts` | 获取结果、补丁和日志引用 | 受管产物元信息，实际内容读取单独鉴权 |
| `GET /runs/{id}/validation` | 核实当前代码与环境对历史验证记录的适用性 | current_validation_status、as_of、范围/环境摘要及原因；无法核实则 inconclusive |

表中路径省略统一前缀。列表均限制页大小；不返回无限量日志或 checkpoint 内容。首版不提供任意 PATCH status、直接写 checkpoint 或无条件解锁接口。能力不满足使用 422 EXECUTION_CAPABILITY_UNAVAILABLE；服务存储失效使用 503 STORAGE_UNAVAILABLE。健康读取采用本机启动令牌，只能取得脱敏诊断。

### 4.1 命令幂等与状态版本

创建 Run、审批、取消、恢复、重试、暂停、继续、引导和回答均携带 `Idempotency-Key`。服务端先查已有回执：同键同请求返回原响应，同键不同请求 hash 返回 `409 IDEMPOTENCY_CONFLICT`。首次请求的事实、事件和回执在同一事务写入；回执保留策略不能短于客户端承诺的重试窗口。回执只证明当时接受，不覆盖更高版本的当前状态。

操作已有 Run 的取消、审批、恢复与重试命令携带 `expected_run_version`；审批另带 `expected_approval_version`，重试的 Run 版本指源 Run。创建 Run 不要求不存在的版本号，使用幂等键及 Session 非终态唯一约束。新请求在状态已变化时返回 `409 VERSION_CONFLICT` 及当前资源信息，客户端重新读取再判断是否重发。已提交的相同幂等命令优先返回原回执，不因当前版本更高而重新执行。使用新幂等键操作已决审批返回冲突及现有决策，不因决定相同而再次派发。

HITL 命令按其实际冲突对象校验：pause/continue 带 expected_pause_generation；answer 带 question_revision 和 expected_question_version；guidance 不要求 expected_run_version。它们均在事务内核实当前 Run、所属用户与接收条件，不能借不同版本策略绕过取消或终态。Run.version 仍随已提交控制事实递增；高频正文/心跳不增加该版本。旧 continue 返回 `409 PAUSE_GENERATION_CONFLICT`，不可自动换新 generation 重试，否则会清除用户后来发出的暂停。

例：

```json
{
  "decision": "approve",
  "approval_revision": 2,
  "expected_run_version": 7,
  "expected_approval_version": 1
}
```

错误使用 error 对象（code、message、retryable、details）及 request_id。参数错误 422，鉴权错误 401/403，资源不存在 404，状态或版本冲突 409，历史事件游标失效 410。retryable 只描述该 HTTP 命令可否重投，不授权重复执行工具。错误输出不包含密钥、完整环境变量或未经裁剪的工具输出。

### 4.2 人机交互请求示例

暂停/继续均使用独立控制代次，首次暂停可提交：

```json
{"expected_pause_generation":0}
```

运行中引导提交到 inputs，服务端分配序号，不允许客户端覆盖 applied 水位：

```json
{"kind":"guidance","text":"先完成修复和测试，暂缓重构公共接口。"}
```

问题回答必须绑定明确等待轮次，values 按已发布 schema 校验：

```json
{
  "question_revision": 1,
  "expected_question_version": 2,
  "disposition": "submitted",
  "values": {"target_behavior": "preserve_compatibility"}
}
```

显式跳过使用 disposition=skipped 且不传 values；只有问题允许跳过时接受。问题原文、选项和 answer schema 随一致快照提供，renderer 不从模型流中的零散文本拼装可提交问题。`INPUT_TOO_LARGE` 返回 413，`INPUT_BACKLOG_FULL` 返回 429 并保留草稿；`QUESTION_NOT_PENDING`、`RUN_NOT_ACCEPTING_INPUT` 返回 409。网络失败且是否提交未知时复用原幂等键查询/重投，不能立即新建另一条消息。

### 4.3 恢复与重试的区别

公开的 `recovery` 命令只用于 `recovery_required` Run：重新检查进程与副作用，或提交对某个 unknown call 的核实说明及证据引用。已经处于 `recovering` 时返回当前进度而不启动另一个协调器；其他状态返回冲突。内部故障检测由 RunManager 按状态表启动恢复，不通过此用户接口中断健康执行。

恢复不接受“忽略全部检查”的参数。工具专用验证器可以确认文件前后 hash；任意 Shell 的人工说明作为带来源的人工判定记录，不能伪装成机器验证。无法确认执行已停止时，仍不能释放 claim。有持久取消意图时，协调器按取消路径处理，而不是重新开启任务。

恢复 body 的 action 为 recheck 或 resolve_call，后者携带 call_id、判断、证据引用和说明，记录到 recovery_resolutions。另可提交终结意图 `finish_failed`，仅在进程停止、启动预留和副作用完成显式处置后进入安全失败；仍遵守原状态转移及版本规则，不直接 PATCH 状态。停止和安全终结不要求旧图可执行；继续图则要求完整可重放结果。

`retry` 只接受 failed/cancelled Run：创建新 Run、新 graph thread，并重新读取当前工作区。沿用原任务说明和明确的配置快照，重新获取所需审批。前一次产生的文件修改仍然存在；接口和界面均不能暗示重试会自动还原文件。

## 5. SSE 与快照协议

单 Run 事件以 `(run_id, seq)` 唯一标识。SSE `id` 使用 `<run_id>:<seq>`，重连通过 `Last-Event-ID` 或 `after_seq` 传递；两者同时存在时须一致，不一致返回参数错误。跨 Run 总览暂通过会话列表刷新，不混用单 Run 游标做全局订阅。

```text
id: run_demo:18
event: run.status_changed
data: {"type":"run.status_changed","schema_version":2,"run_id":"run_demo","seq":18,"run_version":8,"occurred_at":"2026-12-04T08:00:00Z","payload":{"from":"running","to":"waiting_approval","approval_id":"approval_demo"}}

```

主要事件：`run.created`、`run.status_changed`、`message.delta`、`message.finalized`、`tool.planned`、`tool.started`、`tool.completed`、`approval.requested`、`approval.decided`、`run.finished`。业务状态事件由 RunManager 产生，不能直接转发某一版本 LangGraph 的原始流结构。

v0.2 增加 approval.invalidated、file_change.updated、change_set.updated、validation.recorded、model.attempt_completed 和 budget.updated；均与对应持久事实同事务提交。健康故障不能保证落库，因此通过独立 health 查询/连接状态反映，不给未落盘告警分配持久 Run 序号。

v0.3 增加 `run.pause_requested`、`run.paused`、`run.continued`、`input.received`、`input.applied`、`input.not_applied`、`question.requested`、`question.answered`、`question.withdrawn`、`question.expired`。控制事件包含 pause_generation；输入事件包含稳定 input_id/input_seq 或明确批次范围及 context_revision；问题事件包含 ID、revision、version 与状态。跳过由 question.answered 的 disposition 区分。事件均从已提交事实生成，prepared 但未核实的问题不能作为 question.requested 发布。

机器事件 v2 共 27 类，新增 `message.usage_changed` 表达消息用途及失效原因变化，保留原正文和来源；message.delta/finalized 同步携带来源。HTTP v2 使用 event schema v2，HITL/question/tool 版本仍独立。事件不得携带原始 continuation、reasoning_content 或供应商 SDK 对象。

### 5.1 一致快照与订阅

1. `GET /runs/{id}` 在同一读事务获得 Run、暂停/输入水位、阻塞问题/审批、相关投影、可见消息内容及偏移和 `last_event_seq=N`。输入条目返回有界页与下一游标，待办状态由水位及当前请求完整表达；正文过大时返回该快照版本的只读内容引用，不只返回最近几个增量。
2. 客户端订阅 `after_seq=N`，服务端从数据库读取 `seq>N` 的事件。
3. 客户端按 seq 去重并保持顺序；出现缺口重新获取缺失事件或快照。
4. 后端事件通知丢失时，读取器通过定期查询继续读取数据库，不能永久漏发。
5. 游标早于保留范围返回 `410 EVENT_CURSOR_EXPIRED`；客户端刷新快照后重新订阅。
6. SSE 连接结束不表示 Run 结束；只有权威快照或已提交终态事件可以确定结束。

事件保存与状态写入处于同一业务事务。流式文本使用有界批次落盘后发送，避免逐 token 独立事务。每批在同一事务更新 messages 的可见正文、content_offset 和 version，并追加对应 delta 事件。批次包含稳定 message_id 及起止偏移；最终消息保存规范完整内容并校验最终偏移，重连时不重复追加。未保存的流片段不能以持久 seq 发送。

偏移统一按 Unicode code point 数计量，使用左闭右开的 `[start_offset, end_offset)`；不是 UTF-8 字节数、JavaScript UTF-16 code unit 数或视觉字形数。传输前完成字符解码，不对已编号内容做 Unicode 归一化。前端拼接以明确的 code point 计数核对，不能直接用 JavaScript 字符串 length 代替。

可见答复的 status 区分 `draft/final/partial`。模型流中途失败时保留 partial 及原因，重新生成使用新的 message_id；不得把重新生成的全文追加到旧片段后。下一 Run 的消息选择按[来源契约](#message-provenance)执行，不能仅按 final 筛选。

模型/工具的大输出存 artifact，只把有界摘要和引用放入事件。慢客户端有有界发送缓冲；超过容量时断开并允许从持久游标重连，避免阻塞 Agent。工具输出也需要背压、大小限制和截断标记。

当前严格事件验证器拒绝未知类型或主版本；客户端刷新快照并核对能力，不能静默丢弃事件后继续控制任务。未来若允许忽略非控制事件，须在对应版本明确声明兼容策略。握手声明 HITL 协议能力，不能表达控制状态的客户端只读展示并要求升级。checkpoint 清理和事件清理使用不同策略；不得删除活跃、暂停、待交互或待恢复 Run 所需的数据。

## 6. 前端状态投影

前端分别维护连接/健康状态、Run 生命周期、手动暂停、交互与输入状态以及操作请求状态。按钮请求被接受、SSE 已连接、模型正在输出是不同事实。下面按生命周期列出动作，手动控制和服务健康还会进一步约束能否派发。

| Run 状态 | 展示 | 可用动作 |
| --- | --- | --- |
| `queued` | 排队中，显示占用工作区的任务引用 | 暂停/继续、引导、取消 |
| `running` | 执行中；如 resume 待派发或已停靠，展示具体阶段 | 暂停/继续、引导、取消、查看工具记录 |
| `waiting_approval` | 待确认，展示具体参数、目录、修改及权限范围 | 批准、拒绝、引导、暂停/继续、取消 |
| `waiting_input` | 待回答，展示版本明确的问题与字段 | 回答、允许时跳过、引导、暂停/继续、取消 |
| `recovering` | 正在恢复并核对执行记录 | 登记引导/暂停、解除手动暂停、取消、查看核对进度 |
| `recovery_required` | 需要核实，展示具体调用与不确定原因 | 提交核实信息、请求重新检查、引导、手动控制、取消 |
| `cancelling` | 正在停止 | 查看停止进度，禁止重复开启执行 |
| `succeeded` | 执行完成，另展示验证结果 | 查看 Diff、测试与最终答复；同 Session 发起新任务 |
| `failed` | 执行失败，展示稳定错误码与原因 | 查看已有修改、重试 |
| `cancelled` | 已取消，保留已发生修改的提示和记录 | 查看已有修改、重试 |

`runs.validation_status` 保存终结时的历史结论，单独采用 passed/failed/not_run/inconclusive，由验证记录支持。当前工作区适用性使用独立 current_validation_status 投影；代码、依赖或环境不匹配或无法核实时为 inconclusive，保留历史真实结果。文件系统检查不能与 SQLite 快照构成同一事务，返回独立 as_of 和指纹，不能暗示全局原子快照。succeeded 只表示执行正常结束，不等于需求验收通过。

审批按钮依赖服务器给出的有效审批状态和版本。点击后显示提交中，等待响应或事件；过期事件与延迟 HTTP 响应不得覆盖更高资源版本。按事件 seq 处理时间线，按资源 version 更新实体，不能只根据 Run version 丢弃合法文本增量。

pause_status=requested 显示“正在暂停”及当前操作；paused 显示“已暂停”，可叠加“待回答/待审批”。回答或批准已提交而仍 paused 时显示“已提交，等待继续”，不得自动发送 continue。暂停正在请求时也允许用户撤回暂停，但必须携带最新 generation；继续不清除其他阻断条件。

每条引导独立展示发送中、已收到、已应用或未应用及原因；发送中属于客户端状态，其余来自业务记录。已应用不表述成已完成。模型流在引导提交前后的上下文来源可见，不能把旧响应误标为对新引导的回应。后端确认终态后，迟到输入拒绝并保留客户端草稿，需显式创建新 Run 才能继续任务。

离线时保留最后确认状态并单独标注连接中断，不将 Run 改成 failed。重新连接先取快照再续订；暂停/继续和答案需重新核实目标版本，不静默重放过时控制。首版 Session 有非终态 Run 时禁用新 Run 创建，但当前 Run 的引导输入框保持可用；问题回答使用独立结构化入口。用户普通引导不转换为审批决定。Session 不额外保存一套 busy/running 状态，列表状态从当前 Run 投影。

界面同时展示实际 execution_mode、后端健康、预算计量可信度和文件变化归因。本机模式显示为受控本机，不显示“已沙箱隔离”；测试旧证据显示历史结论和当前不适用原因。数据库不可写时的应急停止不能显示为已取消。

## 7. 数据生命周期与演进

- schema 通过版本化迁移升级；LangGraph 图版本、图状态 schema 和工具定义版本单独记录。
- 未确认兼容的旧 checkpoint 不自动运行，进入 recovery_required 并保留原数据；终态历史仍可只读展示。
- 大文件 artifact 在临时路径完整写入并校验后再登记；结果引用丢失或 hash 不匹配不能用于重放成功结果。
- 备份单元包含两个 SQLite、全部引用的不可变 artifacts、非秘密配置和版本/hash manifest；按[备份屏障](07-reliability-lifecycle.md#backup-barrier)先关闭新准入并排空，再冻结全部写者与 GC，恢复校验引用完整性。项目文件默认另行备份，恢复业务库不回滚工作区。
- 清理历史必须保留必要的审计及来源引用。活跃运行（含暂停/等待输入）的 checkpoint、审批、问题、输入及应用记录、工具账本和恢复证据不得独立清除。
- 首版不后台常驻；活跃任务关闭窗口时选择取消并退出或返回工作台，等待停止证据后再结束后端。单实例锁、强退、升级和远端断连按生命周期协议处理。

## 8. 编码前验收清单

| 测试类别 | 必须验证的行为 |
| --- | --- |
| 状态机单元测试 | 允许转移、非法转移、终态不可逆和取消优先规则 |
| SQLite 集成测试 | Session 唯一非终态、工作区唯一占用、状态与事件原子提交 |
| 幂等与竞态测试 | 同键重发、同键不同参数、审批与取消竞争、旧版本覆盖拒绝 |
| 恢复故障注入 | 计划、启动、副作用、结果、checkpoint 和终态各提交窗口 |
| Windows 进程测试 | 多级子进程取消、PID 复用识别、监管失败、退出未知时保留占用 |
| 事件与前端契约 | 断线续传、重复事件、游标过期、慢客户端、过期 HTTP 响应 |
| 任务评测 | 固定环境中的真实补丁和独立验收，与执行完成状态分开计算 |
| 资源与故障 | 磁盘满、预算恢复、数据库故障期间取消、完整 artifacts 备份恢复 |
| 执行模式 | 实际能力与策略匹配、不静默降级、模型/工具凭据不混用 |
| HITL 控制与输入 | 暂停/启动/继续代次竞争、暂停中回答不执行、引导优先且不授权、每个等待点仅一个恢复值、应用跨库恢复、终态竞争与未应用消息可见；详见人机协同验收表 |

上述状态机、数据库、进程和故障注入仍是运行时实现阶段的验收要求。当前已可运行的 schema、输入输出、事件与兼容性契约测试见 [contracts](../../contracts/README.md)，不能据此声称事务、并发或实际执行器已通过验收。
