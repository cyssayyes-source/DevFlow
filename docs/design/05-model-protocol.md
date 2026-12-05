# 模型调用、供应商适配与预算协议

版本：v0.4。日期：2026-12-05。状态：设计已补齐，待实现与验证。

本文拥有模型请求身份、响应采纳、重试、预算及供应商适配规则。公共准入与终结由[运行时](02-runtime-state.md)拥有，暂停及输入应用由[HITL](08-human-in-the-loop.md)拥有；这里仅描述模型特有行为。字段见[数据契约](03-data-api-contracts.md)，规范归属见[规范索引](00-design-governance.md)。

## 1. 职责与替换边界

| 组件 | 职责 | 边界 |
| --- | --- | --- |
| GraphAdapter | 请求 Context Builder 组装上下文、决定下一图步骤、接收模型结果 | 不实现 HTTP 重试、不持有供应商密钥、不自建第二份预算 |
| ModelGateway | 调用准入、尝试账本、预算预留/结算、取消和重试 | 不依赖 LangGraph 类型，不执行模型返回的工具 |
| ModelProvider | 将领域消息和工具 schema 映射到具体 SDK/API | 不改 Run 状态、不暗中重试、不直接向前端推送原始数据 |
| CredentialResolver | 按配置引用解析指定供应商凭据 | 密钥仅进入对应请求，不进入图、输入快照或工具环境 |

已确认支持 OpenAI 与 DeepSeek；每次 Run 创建时固定 `provider_id/model_id/api_profile`、参数和能力版本。model_id 由用户配置，启动前验证；不锁死型号、价格，也不在 Run 中自动或手动切换供应商。配置变更对新 Run 生效，旧 Run 不能恢复到另一个 profile。

领域请求包含 messages、tool schemas、输出上限、超时、关联 ID 和配置引用；结果包含可见文本、完整工具计划、usage、结束证据及不透明 `continuation_ref`。SDK 对象只存在于适配器；续接数据采用版本化可序列化格式，领域层保存引用、hash、provider/profile 和 schema_version，不解释其内部字段。

<a id="provider-profiles"></a>

### 1.1 两家供应商的接入方案

| 项目 | OpenAI | DeepSeek |
| --- | --- | --- |
| 首版 profile | openai.responses.v1，Responses API | deepseek.chat-completions.v1，Chat Completions API |
| 接入方式 | 官方 Python SDK 的异步 Responses 客户端 | 独立适配器，可复用官方示例的 OpenAI SDK 兼容客户端；独立 endpoint 与凭据 |
| 工具关联 | function call 的 call_id 与 function_call_output | assistant.tool_calls 与 tool.tool_call_id |
| 恢复状态 | 保留适用模型要求的完整 output items、不透明 reasoning/续接项及顺序 | 保留消息、tool_calls，以及 thinking 工具回路要求回传的 reasoning_content |
| 严格 schema | 按模型/API 能力启用，仍需本地参数验证 | strict 的 Beta profile 显式配置并验收；不能因 SDK 兼容默认启用 |
| 执行归属 | 只提交自定义工具定义，由 DevFlow 执行 | 同左，不接供应商托管执行工具 |

选择不同 profile 是本项目范围，不表示 DeepSeek 没有其他 API。复用 SDK 只减少 HTTP 接入代码，不能合并语义适配器。缺少必需能力返回 MODEL_CAPABILITY_UNAVAILABLE，不静默换模型、禁用 thinking 或切换 endpoint。

OpenAI 首版采用显式历史重放、默认 store=false，本地恢复不只依赖 previous_response_id。适配器保存所选模型/profile 要求的完整 output items 和不透明续接项；额外请求字段由已锁定版本决定。store=false 不等于对供应商全部日志或保留策略作出承诺。

DeepSeek 核验日文档要求带 tools 的 thinking 请求保留历史 reasoning_content；不能将无 tools 对话的裁剪规则直接用于工具回路。此类字段仅作为协议状态，默认不进入可见聊天、跨 Run 摘要或 Langfuse；不复制或推测模型未返回的内部内容。

续接数据按[原始证据规则](06-sandbox-security.md#artifact-security)保存，不能脱敏改写后用于回传。缺失、损坏或不兼容时阻断依赖它的恢复，不从可见文本猜补；裁剪仅保留或移除完整可重放单元，无法安全压缩时明确返回上下文限制错误。

能力矩阵至少覆盖流式结束证据、工具/schema 子集、多个 call 的表示、usage、输出/上下文限额、续接字段、thinking 与不兼容参数、取消能力，由适配器版本和已测模型/profile 组合决定。配置缺失或不支持时明确拒绝；网络探针的成本可见，不强制每次 Run 额外调用模型。

供应商支持时请求关闭并行工具调用；即使返回多个 call，也由 runtime 逐个准入执行。凭据仅发往可信配置绑定的 provider HTTPS endpoint；凭据与目标的配置授权由 [06](06-sandbox-security.md#credential-binding) 定义，renderer 提案不构成授权。跨 host 重定向不得携带 Authorization，自定义代理必须显式配置；恢复不以当前默认模型覆盖原配置。

<a id="model-attempts"></a>

## 2. 调用身份与持久顺序

- `model_step_id` 表示图中的一次逻辑决策，写入图状态与业务记录；同一步恢复保持该 ID。
- `attempt_id` 表示一次实际供应商请求。重试创建新 attempt，关联同一步；网络请求可能被重复计费，不能用相同请求 ID 宣称供应商恰好执行一次。
- `model_steps` 保存不可变输入引用/hash、`based_input_seq/context_revision`、配置版本，以及 `version/current_attempt_id/accepted_attempt_id/response_ref`。状态为 prepared/requesting/retry_wait/completed/failed/cancelled/superseded。
- `model_attempts` 保存 Run、step、attempt_no、execution_epoch、请求身份、配置版本、开始/结束时间、local_finished_at、状态、响应完整性、usage 与预算。`(model_step_id, attempt_no)` 唯一。

model_step 的准备与模型请求属于不同图步骤，先确认稳定 step_id 和输入引用在业务记录及图 checkpoint 中均已保存，再调用供应商。attempt 的状态为 reserved/requesting/completed/failed/cancelled/unknown：reserved 也计入待处置请求；completed 表示完整响应已保存，费用是否精确另由 measurement_quality 描述。响应不确定时不伪造完成，终结 attempt 不重新打开，重试使用新 ID。

启动事务检查公共执行准入、输入依据及预算，并 CAS 校验 step.version：仅 prepared/retry_wait、无 accepted_attempt_id 且没有未处置本地 attempt 时，才可分配序号、登记 attempt 与预算预留，将 step 改 requesting 并设置 current_attempt_id。同 step 最多一个未处置本地 attempt，重复调度读取已有进度，不再次发出请求。事务成功后经本机启动协调点发送；提交不确定则先 reconcile，不猜测重发。

旧本地请求、流读取与回调写入必须结束或被证明隔离后才能重试；current_attempt_id 的释放与本地处置证据同事务保存。runtime 核实并登记 local_retirement_ref，Provider 返回的 local_finished_at 单独不足以授权释放。远端是否停算可保持未知并保守计费，但旧本地回调不再有权产生当前决策。停止路径必须处置已预留但未发送的请求，不能仅检查已有网络连接。

预留先于 pause/guidance 提交时，reserved attempt 已属于当前操作；只要原授权及环境前提仍有效，允许实际请求发出并收尾，暂停或输入本身不撤销预留。取消、健康故障或策略前提失效仍可阻止物理发送。暂停先提交则不能新建预留，不承诺实际网络发送时间绝对早于暂停点击。

模型流必须先完成解码，工具参数完整、符合 schema 且响应明确结束后，才可成为可执行计划。中断流中的半个 JSON、被截断响应或缺少结束证据的工具调用不能执行。可见 partial 文本与最终决策分别标记。

响应先完整持久保存，再申请采纳。采纳事务核对 epoch、Run 尚可接纳该执行结果、step/current_attempt_id、当前输入依据及尚无 accepted_attempt_id，通过条件更新登记唯一响应和稳定 call 计划。相同回调返回既有记录，不能生成第二组 call。已采纳但图未推进时复用原结果；暂停不阻止当前响应/费用收尾，但后续图推进须经过准入。

超时、取消、旧 epoch 或重试替代后的迟到响应只追加审计/费用证据，不覆盖 accepted_attempt_id、不新建计划、不重开终态。费用纠正按证据做幂等差额结算，不再累计整份 usage。新引导使输入依据过期时，旧 step 记 superseded 并保留响应；后续建立新 step，不修改旧计划版本冒充重规划。

已经采纳过的 step 后续变为 superseded 时保留原 accepted_attempt_id/response_ref，作为当时的历史事实；它们不再授权执行。尚未采纳的 superseded step 保持采纳引用为空，原始响应仍在 attempt 证据中，不因存过响应就补造一次采纳。

### 2.1 安全边界与人类输入

ModelGateway 不消费人类输入；它接收已按 HITL 协议固定的上下文。输入应用、暂停代次及恢复确认统一引用 08，前端可见消息和跨 Run 筛选引用[消息来源契约](03-data-api-contracts.md#message-provenance)。

安全边界是一次实际模型请求完成或失败并收尾，不是一个 token、一个流片段或带自动重试的整段图节点。收到暂停后不强制切断当前请求；仍可解码、保存完整或 partial 响应、结算 usage、保存 checkpoint 收尾，随后停止图语义推进。等待重试不属于当前实际请求，暂停或未应用输入阻止下一 attempt。请求超时仍按原协议停止并结算，不因暂停延长超时。

请求进行中收到 guidance 时，旧上下文响应可以保存与计费，但其中的计划和最终答复不能直接成为新工具执行或 Run 成功提交的依据。边界优先处理输入，再 replan 并创建新的 model_step/call；旧 step/attempt 保留真实历史。若同时请求暂停，先完成当前操作收尾并确认暂停，输入保留 received，继续后先应用输入再规划。

重新装配上下文时保持工具消息协议完整：保留带调用的 assistant 消息就必须为每个调用提供对应结果。已完成 call 使用真实结果，因引导取消且未执行的 call 使用带原因的结构化 not_executed 结果，不伪造成功输出。也可按明确裁剪策略省略整组调用及结果并保存审计引用，不能留下悬空 provider_call_id 或把新的人类输入插入尚未闭合的工具结果组。领域消息负责这些语义，供应商适配器只转换格式。

<a id="model-retry"></a>

## 3. 重试只有一个责任方

ModelGateway 统一决定重试。供应商 SDK 的透明重试关闭；LangGraph 的通用节点重试不能再次包装模型请求。具体适配器若无法关闭内部重试，必须暴露每次实际尝试并纳入预算，否则不通过接入验收。

响应完整性与计量完整性分别判断：完整答复没有 usage 仍可 completed；部分答复即使有 usage，也不能产生工具计划。

| 情况 | 处理 |
| --- | --- |
| 凭据错误、权限不足、无效模型或无效参数 | 明确失败，不做相同请求重试 |
| 限流、短暂服务错误、可恢复连接错误 | 在总预算内指数退避加抖动，尊重有限的 Retry-After；每次新 attempt 计费/计数 |
| 流中断或缺少结束证据 | 保存 partial 与计量证据，不执行工具；处置旧本地请求且准入通过后才重试 |
| 完整响应仅缺 usage | 保存 completed 响应并保守计量为 estimated/unknown；不因为计量缺失重新生成 |
| 上下文过长 | 不原样重试；由上下文策略产生带新输入 hash 的新逻辑步骤，仍消耗同一 Run 预算 |
| 已持久化完整响应但图未推进 | 先核对输入依据；有效才可复用语义结果，过期则保存历史并在 apply_inputs 后重规划 |
| 暂停请求或未应用的人类输入 | 当前请求正常收尾；停止新尝试，边界优先确认暂停或应用输入，不按旧 step 继续重试 |
| 用户取消、执行超时或存储故障 | 停止重试，关闭本地请求与流读取；不承诺远端计算和计费已经终止 |

退避等待可被取消、暂停或新输入唤醒，不持有数据库事务；唤醒后重新判断准入。每步及 Run 总尝试次数受限；具体错误映射由 provider profile 定义，不把所有 4xx/5xx 一律重试。供应商/model 变更只影响新 Run。

<a id="model-budget"></a>

## 4. 预算口径

| 配置 | 含义 | 建议开发默认值 |
| --- | --- | --- |
| `max_model_attempts` | Run 内实际请求总数，包含失败与重试 | 40 |
| `max_attempts_per_step` | 同一步最多请求次数，包含首次 | 3 |
| `max_total_tokens` | 累计输入与输出 token；缓存输入计入输入一次 | 200000 |
| `max_output_tokens_per_attempt` | 每次输出上限，受供应商能力约束 | 4096 |
| `max_active_seconds` | Run 执行及退避的累计时间，含 requested 收尾，不含排队及已静止的暂停/人工等待 | 1800 |
| `deadline_seconds` | 从创建起的绝对截止时间，包含排队、暂停、等待输入和审批 | 86400 |
| `max_graph_steps` | 图步数，包含重新规划和审批刷新，防止控制循环 | 200 |
| `max_concurrent_runs` | 单后端正在计算/执行的 Run 数，不含已静止的暂停、等待输入和审批 | 2 |

这些数值是开发默认值，非性能承诺。供应商上下文容量、单次输入上限和单工具超时另行配置。计算槽与 claim 引用运行时/HITL；就绪任务按工作区 FIFO 与全局有界队列调度。

预算由 runtime 的 `budget_accounts` 及模型尝试记录共同维护，单位和计量来源版本化。恢复使用已存消耗与预留，绝不重新发放完整额度；正在处理的预留不能因进程消失直接清零。

每次请求预留输入上界与最大输出量。供应商 usage 到达后结算，缓存明细仅作拆分，不能重复累计输入。缺失 usage 时保留保守估算/上界与 `estimated/unknown` 标签，不按零计费；无法给出可信上界时，不提供“严格 token 上限”的承诺，并限制尝试次数和时间。

本地 attempt 已处置但费用未知时，将预留按证据结算为保守消耗再释放预留，重试不能清零旧费用。缓存/reasoning token 若已包含于 input/output 总量，不再次累计；两家分别报告原生计量口径，评测不能假设相同 token 数代表相同工作量。

上下文单次容量、输出预留、必保内容及压缩触发由[上下文预算](11-memory-context-compaction.md#context-budget)定义，不等同于 Run 累计 token 额度。模型摘要也经过本 Gateway 的独立 step/attempt，使用同一 Run、供应商配置、准入和预算；摘要结果只作为候选，校验与条件采用见[压缩协议](11-memory-context-compaction.md#memory-compaction)。

实际费用另记录价格版本和货币，缓存/推理 token 按供应商账单口径映射；没有确切信息显示未知，不把估算当作实付。预算耗尽先停止继续调用、处置活动执行，再以稳定错误码结束 Run。

执行时间使用单次进程内单调时钟计量并定期保存；`pause_status=requested` 时活动计时继续，直到当前操作和持久收尾已完成并确认 quiescent 后才停止。跨重启保留已消耗值，并对未结算区间保守计入；`continue` 不重置预算。绝对截止时间持久保存，在暂停或任何人工等待期间始终继续，重启不刷新；到期仍按原协议处置活动执行并安全失败。远端模型停算不可证明时可以在本地任务停止后结束 Run，但保留未知费用；这不同于可能继续修改外部数据的 MCP 工具，后者仍走工具恢复规则。

## 5. 验收与官方依据

必须验证：SDK/图不重复叠加重试；收到限流时取消有效；中断 tool JSON 不执行；响应已存后崩溃不重新生成；恢复不重置预算；无 usage 保留预留；同一模型账单中的缓存与推理 token 不重复/遗漏计量；并发请求不能同时超领预算；等待审批不占用计算槽；已取消请求迟到结果不重新打开 Run。

新增验收：同 step 重复调度只发一次；旧请求处置前不重试；旧响应不能覆盖当前唯一结果；完整响应无 usage 不重试；partial 有 usage 不执行；重复费用证据只结算一次。模型特有暂停与引导用例验证当前请求收尾、退避停止和旧响应不采纳；通用 HITL 验收仅在 08 维护。

两家 profile 分别验证工具 ID/结果配对、流式结束、续接数据持久化往返、重启后工具回路、usage 空 choices chunk、thinking 不兼容参数、schema 拒绝和凭据不混发。供应商 SDK 不能执行工具；required continuation 不得因规范化或脱敏丢失。

官方资料核验于 2026-12-05，属于 profile 的设计依据，不代表全部模型和版本已测试：

- [OpenAI Quickstart](https://developers.openai.com/api/docs/quickstart)
- [OpenAI Function Calling](https://developers.openai.com/api/docs/guides/function-calling)
- [OpenAI Reasoning](https://developers.openai.com/api/docs/guides/reasoning)
- [DeepSeek Tool Calls](https://api-docs.deepseek.com/guides/tool_calls)
- [DeepSeek Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode)
- [DeepSeek Chat Completion API](https://api-docs.deepseek.com/api/create-chat-completion)

具体 model_id、SDK/API 版本和能力矩阵在接入原型中锁定。当前只核验文档，未调用收费模型，未运行集成测试。
