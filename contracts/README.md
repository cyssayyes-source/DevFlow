# 可执行契约基线

本目录定义 DevFlow 的数据边界和纯校验函数，当前契约发布为 2.15.0，保留冻结的 1.0.0/2.0.0/2.1.0/2.2.0/2.3.0/2.4.0/2.5.0/2.6.0/2.7.0/2.8.0/2.9.0/2.10.0/2.11.0/2.12.0/2.13.0/2.14.0。HTTP 使用 OpenAPI 3.1，数据使用 JSON Schema Draft 2020-12；这里的 schema 校验不依赖 FastAPI、LangGraph、Electron 或供应商 SDK。业务实现位于 `backend/src/devflow`，契约通过不表示执行获准。

`desktop-profiles.v4` 为显式自动压缩模式提供七个固定 POST：
`/desktop-profiles/v4/{register,resolve-register,revoke,resolve-revoke,get,list,history}`。
请求沿用原非秘密 proposal、CAS 和回执查询，不接受客户端指定 graph/profile/压缩策略。
新登记固定 `desktop-agent-compaction-v1`、profile3、state12 和原 attempt adapter；
原组合工具权限、每次审批和目录版本由受信组装决定。新记录增加原完整 profile 的
`compaction_policy` 与 `compaction_instruction`，指令版本和64位小写十六进制 SHA256
进入原 profile 哈希。默认策略为80%触发、保留最近4组，原摘要计入逻辑轮次。
v1/v2/v3 历史记录保留原字段，不补压缩字段；旧 key 重放返回原回执，只有新 key/CAS
登记才切换策略。旧 API 读 profile3 返回409 `DESKTOP_PROFILE_PROTOCOL_MISMATCH`。
请求16KiB、响应256KiB、最多50项且按完整信封字节分页，错误使用原两层固定 envelope。
`selection_mode=current_on_prepare` 只说明本实例持有动态 loader，不表示该记录可执行。
显式 `--desktop-compaction-agent` 或 `run_desktop(compaction_agent=True)` 才声明此能力；
其他 modes 不自动升级。生成继续使用独立 `desktop-generation.v2`，不新增秘密传输方式。
实际入口、测试失败及安装态边界见 [A120](../docs/implementation/session-a-compaction-profile-publication.md)。

`desktop-profiles.v3` 为显式组合工具 profile 提供独立能力和七个固定 POST：
`/desktop-profiles/v3/{register,resolve-register,revoke,resolve-revoke,get,list,history}`。
请求字段、16KiB/256KiB 限额、CAS 和原回执规则复用 v1；响应版本为 v3。
新登记固定 `desktop-agent-logical-v1`，原组合目录 `devflow_native_agent@1`
及 read9/patch7/process6；只读逻辑和旧预算历史保持原值。旧 key 重放不是升级，
只有显式新 key/CAS 版本才选择新策略。v2 读取组合历史返回409
`DESKTOP_PROFILE_PROTOCOL_MISMATCH`，旧 schema 和基线保持原样。
原 capabilities/policy/catalog 字段表达实际执行范围，不接受客户端指定工具权限。
v3 只在显式 `--desktop-logical-tools-agent` 或可信 Python `run_desktop(logical_tools_agent=True)` 组装后声明，
不隐含生成、控制或每次工具审批；生成仍走独立 `desktop-generation.v2`。
当前组合目录随显式发布版本演进，以上 read9/patch7/process6 为原 v3 首次发布事实，
不能作为今天安装目录的硬编码值。正常入口证据见 A2 产品整合；
[A-BUG-012](../docs/implementation/bug-list-a1-a2.md) 的原20秒启动可靠性仍单独跟踪。

`desktop-profiles.v2` 是独立的非秘密配置登记域，固定七个 POST：
`/desktop-profiles/v2/{register,resolve-register,revoke,resolve-revoke,get,list,history}`。
必须显式组装 `DesktopProfileRegistry(..., logical=True)` 和同版本
`DesktopProfilesApi(..., contract_version="desktop-profiles.v2")`，声明同名 capability。
默认 CLI 尚未启用；`desktop-generation.v2`、`run.observe`、旧 profiles 能力不隐含该域。
原 instance、proposal、CAS、key、receipt 和错误文档复用冻结 v1 定义，仍不接受秘密、
任意 graph/profile、max_loops 或预算字段。max_loops 只在创建 Run 时选择。
请求上限16KiB，响应256KiB；固定条目上限50，并按最终完整信封字节数分页。
尾页 null 游标也计入大小，未返回的记录从最后实际返回项的游标继续读取。

新响应明确 `contract_version=desktop-profiles.v2`、`registration_mode=loop_only.v1`，
每条原 profile 带 `limits_mode=budget.v1|loop_only.v1`。新登记固定
`desktop-readonly-logical-v1`、`langchain_attempt_v1` 和逻辑图/state7，
只保留每调用 output/timeout/tool-call 技术边界，没有旧 LoopPolicy 或 Run deadline。
旧 key 在新域重放仍可返回旧预算模式原回执；必须检查条目 mode，不能将 HTTP 成功
当作升级。只有显式 CAS 下一版本才改变 policy，原 Run、profile、ToolRef 和回执不重写。
当前选择只载入原 registry 模式的 profile；全部 current 来源先校验再过滤，损坏不会被隐藏。
历史查询返回两种模式原值；旧 v1 API 遇逻辑条目返回409
`DESKTOP_PROFILE_PROTOCOL_MISMATCH`，不冒充旧格式，也不将合法跨模式读取当存储故障。
`selection_mode` 仍只是本实例是否装配原 loader，current 条目也不保证下一次 prepare 获准。
未知提交只能查原 key，resolve 不重发、不创建新版本；注册不读取凭据、启用工具或启动 Run。
实际工具版本及正常 CLI 激活仍须原 Owner 的后续显式组装。

`logical-observation.v1` 独立声明两个 GET：
`/logical-observation/v1/runs/{id}` 与 `/logical-observation/v1/runs/{id}/events`。
必须显式组装原 DesktopSession 的 `LogicalObservationApi` 并声明同名 capability；
`run.observe`、`desktop-generation.v2` 本身不启用此能力。默认 CLI 本轮仍未启用。
新 `RunSnapshot` 携带 `contract_version=logical-observation.v1`，使用原 Run、
问题、审批、输入、消息、工具及修改投影，独立 `accounting` 替代 `budget`。
所有事实来自同一只读 SQLite 快照；排序使用 `run.version/last_event_seq`，
输入与消息水位/来源规则不变。计量不采样时钟，不分配预算，不返回伪截止时间。
`logical_observation_v1.encode_snapshot/decode_snapshot` 严格校验，最大 4 MiB。

快照 query 沿冻结 getRun 的 limit=1..100（默认50）、tools_cursor、changes_cursor、
validation_cursor；游标绑定原 Run/版本/事件序号/集合及当前查询实例，失效409需刷新。
验证页当前仍不签发游标。输入、消息和产物的后续分页保留原独立 v2 路径及其能力门。
新 SSE 保持原 `<run_id>:<seq>`，同时校验 schema2 生命周期事件（排除 budget.updated）
和 schema3 accounting.updated，绝不转换版本或跳号；使用 encode_event/decode_event/
validate_sse_event。事件 JSON 最大 256 KiB-6，帧最大1MiB，每页最多32条，心跳无ID。
after_seq 与 Last-Event-ID 仍为相同原 Run 的排他下界，有冲突422、已过期410。
新旧观察域对错误模式均返回409 RUN_OBSERVATION_PROTOCOL_MISMATCH，即使事件页为空。
HTTP 错误统一复用冻结 v2 ErrorResponse；持久内容/配置/绑定损坏返回503并设置原健康门故障，
已发送 SSE headers 后仅关闭连接，不发送第二响应或推进未知事件游标。
未知事件应停止消费并刷新，客户端不能丢弃后继续。新读取不赋予控制、生成或工具权限。

`desktop-generation.v2` 独立接受 `logical-run.v1`，PrepareRequest 和
PreparedGeneration 都必须带 `contract_version=desktop-generation.v2`。
新域固定 `/desktop-generation/v2/{prepare,confirm,resolve,revoke}` 四个 POST，
只能由显式 ATTEMPT_V1 Owner 与匹配 capability 组装；旧 v1 路由和七预算文档
不切换。请求仍限 16 KiB，响应仍限 256 KiB，secret 仍为 1..4096 个可打印
非空格 ASCII 字符。原 intent/confirm/resolve/revoke/status 引用冻结 v1 定义，
其中 `run` 始终是原 queued 创建回执，不是当前 RunSnapshot。
新接口复用原主进程发送意图、一次凭据安装和原 Owner 启动，不要求每 Run
弹原生确认；confirmation_id/scope 是原发送身份，不能由此推导新权限。
未知提交后只 resolve，不重新上传；后端内存丢失不能凭历史回执重装秘密。
本轮尚未在正常 CLI 声明新能力，profile 选择和完整启动组装另行集成。

`logical-run.v1` 新增独立 `CreateLogicalRunRequest`，通过
`logical_run_v1.encode_logical_request/decode_logical_request` 校验，文档上限
128 KiB。请求必须明确版本、原 text、controlled_local、带 configuration_ref
的冻结 ModelConfig 及 execution_limits={mode: loop_only.v1, max_loops: N}。
N 是 1..9007199254740991 的精确整数；原 source_message_ids 顺序保留，最多
100 个不同 ID。不接受 budget、deadline、任意 profile、凭据或工具权限字段。
旧 CreateRunRequest 与新请求双向拒混；上限表示逻辑 step 数，失败重试不另计。
实际创建固定原 profile/来源/执行策略和回执，未派发图或读取凭据。本次没有
新增 HTTP 路由或 handshake capability；旧 HTTP 16 KiB 及 v2 请求限制不变，
该文档上限不能推导既有 transport 接受新请求。完整接点与验证见
[loop-only-execution-status.md](../docs/implementation/loop-only-execution-status.md)。

`run-accounting.v1` 是显式 `loop_only.v1` 的独立计量文档，使用
`run_accounting_v1.encode_accounting/decode_accounting`，上限 16 KiB。
`limits_ref` 为原 Run 完整配置的 SHA256，唯一累计限制是 `limits.max_loops`。
`consumed.logical_steps` 计已提交的逻辑 step，取消或失效不退还；
`model_attempts` 计已登记的实际 attempt，含尚未发送的预留，不是 attempt 序号或
HTTP 发送次数。`tokens` 是原保守计费或可信用量修正后的累计值，允许修正减少；
`measurement_quality` 仅表示这些 token 用量的质量，零 attempt 为 measured。
`graph_steps` 计保留的 graph segment；`active_seconds` 是已落账活动时间，
读取不采样时钟。`reserved` 只列仍未退休 attempt 的 token 与技术 timeout 预留。
计数必须为精确安全整数，秒允许有限非负小数，逻辑轮次不得超过原上限。
该文档没有七预算、Run deadline、单独全局 revision 或执行授权；调用者须持有
同一数据库快照/UoW，跨快照排序由将来的外层观察游标定义。旧 `Budget`、v2
事件及 RunSnapshot 不接受新文档，本轮没有新增 HTTP 路由或启用生产新模式。

`accounting-events.v1` 独立描述 `type=accounting.updated/schema_version=3`，
payload 仅为上述原 `run-accounting.v1`，不能将旧预算改名后投递。
`accounting_events_v1` 提供单事件编码/解码及 `validate_accounting_append`，
单事件32KiB、批次256KiB、最多100个连续事件；校验精确整数、同Run/payload身份、
同一事务Run版本与连续seq。它不是完整v3事件目录，也不改变旧v1/v2验证器。
SQLite新追加入口保留原事务ID、当前Run版本、游标和失败后禁止提交约束，
schema3事件还必须绑定原loop-only配置hash及上限。原schema2生命周期事件
与新计量事件共用一个持久Run序列；支持新Run的观察协议必须显式处理两类，
不能静默跳过未知事件。当前公开v2观察接口仍不接受新事件，没有提前声明能力。

## 2.7 逻辑轮次的请求尝试

新增 `schemas/model-attempt-v1/attempt.schema.json` 与 `model_attempt_v1.py`。仅外层 `ModelAttemptRequest/ModelAttemptResult` 选择 `contract_version=model-attempt.v1`，`attempt_no` 为 1..9007199254740991 的精确整数。该上界是计数表示边界，不是产品重试次数设置。旧 `model.v2` 仍拒绝大于 100 的编号，不通过改号或混用版本绕过。

原 `ModelStepRequest`、模型输入/输出和 `ContinuationRef` 保留 `model.v2`。新请求继续携带原 `budget_reservation_id` 字段，它标识同一次实际请求的计量预留，不代表七项预算仍适用于新 Run。语义 codec 检查完整上下文、模型/profile、工具目录/暴露、原 step/attempt/epoch、用量及续接来源；schema 检查必须与语义 codec 一起使用。文档上限 8 MiB，拒绝重复键、浮点计数、未知字段及非法 UTF-8，错误不回显正文。

`validate_attempt_request`、`validate_attempt_result(result, request=original)` 与 `encode_attempt_document/decode_attempt_document` 是明确的新入口。原 `model-retry.v1` 提示可继续携完整新请求的 canonical SHA256，但适配器必须显式选择新校验分支。不得将新请求改为旧版本或将编号改为 1 后校验模型输出；后续 Provider 消费须单独核旧输出/续接与原新请求的完整关联。

本次只冻结协议，不启用生产 loop-only、Provider 选择、SQLite 大编号或公开创建。实际发送、当前准入、原件完整性、计量与原请求退休仍由原运行时负责。接点与验证见 [loop-only-execution-status.md](../docs/implementation/loop-only-execution-status.md)。

## 2.6 桌面模型配置

新增 `schemas/desktop-profiles-v1/profiles.schema.json` 与 `desktop_profiles_v1.py`。独立 `desktop-profiles.v1` 能力下七个固定 POST 为 `register/revoke/resolve-register/resolve-revoke/get/list/history`。只接收非秘密模型提案和原操作键，不接受任意 profile、图、工具权限或凭据值。旧公开契约不变。

请求上限 16 KiB，响应上限 256 KiB；list/history 每次最多 50 条，按完整记录及最终游标的实际编码大小分页。使用最后实际返回项继续，只有 null 才结束；不同页是独立观察。MutationResult 区分原历史 receipt 与本次原版本的状态；resolve 返回 null 不证明请求未在途，也不许可重传秘密。

响应投影保留合法原策略和模型版本，不能把历史值改成当前默认。当前注册仍只产生 A62 固定只读策略，prepare 再核完整当前 profile；`selection_mode`、`current` 状态或注册成功都不是执行授权。显式 CLI 模式、确切错误与 C 接点见 [desktop-profile-api-status.md](../docs/implementation/desktop-profile-api-status.md)。

## 2.5 原生逐 Run 确认

新增 `schemas/desktop-generation-v1/generation.schema.json` 与 `desktop_generation_v1.py`，定义独立 `desktop-generation.v1` 能力及 `/desktop-generation/v1/prepare|confirm|resolve|revoke` 四个固定 POST 的文档。旧 HTTP/event/工具/桌面 schema 不变；本次冻结不启用 bootstrap 或 renderer 生成能力。

外层实例是当前鉴权桌面连接，intent 引用保留原 BackendOwner 实例。准备摘要来自同一不可变意图，包含原请求、来源版本/hash、工作区、profile、目录及七项预算；摘要不能替代完整意图 hash。确认只携原引用、confirmation ID 和受限秘密，不允许覆盖模型/目标/预算。实际 UTF-8 请求上限 16 KiB，秘密为 1..4096 个非空格可打印 ASCII 字符，响应上限 256 KiB。

main 在首次尝试确认后必须保留原请求标记；超时/断连只查询 resolve，不重新读取环境或重传秘密。状态是顺序观察，原 Run 回执是历史创建结果；`started` 不表示首个 SDK 请求或任务完成，`revoked` 不表示排空完成。完整语义、两种错误 envelope、内部服务与实际 socket 验证见 [generation-status.md](../docs/implementation/generation-status.md)。可信配置映射、原生对话框和实际 bootstrap 组装仍待交付。

## 2.4 工作区发现

新增 `schemas/workbench-v1/workbench.schema.json` 与 `workbench_v1.py`，只定义 `GET /workbench/v1/workspaces` 的有界查询和 WorkspacePage；Workspace 复用冻结 v2。已有 `POST /api/v2/workspaces`、`POST /api/v2/sessions`、`GET /api/v2/sessions` 沿用原契约。bootstrap 明确发布 `workbench.read` / `workbench.create`，未开放 Run 创建或控制。

列表最多 100 项，默认 50；游标绑定后端实例、集合及首次查询的成员上界，重启后需重新拉取。各页投影当时的当前 Run，不承诺跨页业务状态快照。两个 POST 无幂等键，未知写入不可自动重试；完整接入和重复登记边界见 [workbench-status.md](../docs/implementation/workbench-status.md)。

## 2.3 有界重试提示

新增 `schemas/model-retry-v1/retry.schema.json`，由 B 的 `retry_advice` codec 产生和验证，A ModelGateway 消费。429/5xx 的合法 Retry-After 以最多 4 KiB 的 canonical 原件绑定完整原请求摘要、Run/step/attempt/epoch/profile；提示限定 0..60 秒，接收时刻来自受信本机时钟。必须同时使用语义 codec、同 Run 原件登记和 hash/size 核验，schema 通过不能单独授权退避或重试。

生产者 `7807b71` 与消费者 `bd9db41` 已通过真实双 Provider SDK 离线验证。A 只在原退休/来源/预算门允许时持久化退避时间，重建不重算。未修改旧模型 DTO、成功/partial 结果、HTTP/event/桌面契约；没有开放公共执行能力。

## 2.2 独立增量

本版新增六个领域文件，不改写旧 schema 或 HTTP/event/HITL 版本。

| 域 | 正式 schema | 消费边界 |
| --- | --- | --- |
| 通用模型 | `schemas/model-v2/model.schema.json` | 显式 model.v2、完整 ToolRef/目录/暴露、原 Provider 调用与续接；A 发送配置与计量绑定 |
| 通用上下文 | `schemas/context-v2/context.schema.json` | 通用装配/manifest、原文摘要与历史表示分离、正式历史 Run 终态 |
| 通用角色 | `schemas/agent-v2/role-output.schema.json` | 保留完整 model.v2 工具候选；角色与来源由 A 固定 |
| 等待恢复 | `schemas/graph-recovery-v1/recovery.schema.json` | marked 图原 task 的严格直接后继未进入证明；不是通用无 interrupt 推断 |
| 桌面所有者 | `schemas/desktop-v2/desktop.schema.json` | 固定继承 fd3 管道，独立 HMAC，EOF/异常触发停止；进程退出不等于安全终态 |
| 审批展示 | `schemas/approval-display-v1/display.schema.json` | 完整 typed 字段及容器，原参数摘要/策略绑定；语义 codec 校验结构与数值，展示不反解执行 |

通用模型与上下文有真实双 Provider SDK 离线消费；桌面 owner 与审批展示有实际 Windows/Electron 消费证据。审批展示必须同时运行语义 codec，不能仅校验 schema。发布仅冻结这些边界；生产角色映射、计划/验证证据、模型工具续接来源、A6/A7 及完整闭环仍按进度交付。

## 2.1 独立领域

新增领域不改写旧聚合 v1/v2；HTTP/event 仍为 v2，HITL/question 仍为 v1。

| 域 | 正式 schema | codec / 责任 |
| --- | --- | --- |
| 图 | `schemas/graph-v1/graph.schema.json` | `devflow.agent.graph_documents`；身份、位置、输入、等待与独立停止证据，B 维护，A 消费 |
| 模型 | `schemas/model-v1/model.schema.json` | `devflow.infrastructure.models.documents`；显式复用 frozen-v2 单 attempt，不支持通用 ToolRef 请求 |
| 上下文 | `schemas/context-v1/context.schema.json` | `devflow.context.documents`；manifest、来源守卫、容量与固定输出 |
| 决策 | `schemas/agent-v1/agent.schema.json`、`role-output.schema.json` | `devflow.agent.agent_documents/role_output`；来源由 A 固定，模型仅生成候选正文 |
| 工具/执行 | `schemas/tools-v2/tools.schema.json`、`execution.schema.json` | `tools_v2.py/execution_v2.py`；通用不可变 ToolRef、目录、工作区/进程/文件事实，C 维护 |
| 桌面 | `schemas/desktop-v1/desktop.schema.json` | `desktop_v1.py`；受信管道握手、ready/退出、同 Run 展示投影正文与 HTTP 错误映射，A 维护 |

整数域拒绝 bool/float 型混用；Windows uint64 身份使用十进制字符串，bytes 使用 canonical base64。桌面数值域的 JSON `1.0`/`1e0` 不作为整数接受。旧协议读取、离线引用与混版反例随领域测试保留。新增通用模型请求属于下一版独立域，不将通用目录塞入旧六工具枚举。

领域与发布责任清单见 `docs/implementation/g0-manifest.json`。冻结只确认上述机器边界；G0 其他运行时门槛、全流程执行和生命周期验收仍按实施进度推进。

## v2 的范围与入口

| 版本化文件 | 本轮新增约束 |
| --- | --- |
| [openapi.v2.json](openapi.v2.json)、[common](schemas/v2/common.schema.json)、[api](schemas/v2/api.schema.json) | `/api/v2` 的 19 个操作；固定供应商/model_id/profile、消息来源与用途、全部终态的正式结果引用、受限 artifact 展示投影 |
| [events v2](schemas/v2/events.schema.json) | 27 类事件；消息来源、`message.usage_changed` 和终态结果引用，拒绝泄露原始续接字段 |
| [modules.v2.json](modules.v2.json)、[modules v2](schemas/v2/modules.schema.json) | 保留 20 个模块边界；升级模型、输入应用和事件追加载荷；未变化方法显式复用 v1 |
| [runtime v2](schemas/v2/runtime.schema.json)、[runtime_v2.py](runtime_v2.py) | 输入批次准备/确认、attempt 启动/处置/采纳、问题发布时刻、原件/投影关联的纯快照守卫 |
| [modules_v2.py](modules_v2.py) | profile、模型输入/输出来源、原始 continuation 引用、完整工具消息组和请求结果绑定 |

公共 API/event 校验通过显式 `version=2` 选择；默认仍是 v1，不根据载荷自动猜版本。模块 v2 使用独立入口：

```python
from contracts.api import validate_http_request, validate_http_response
from contracts.events import validate_event
from contracts.modules_v2 import validate_module_request, validate_module_response

validate_http_request(operation_id, body, headers=headers, path_params=path_params, version=2)
validate_http_response(operation_id, status_code, response, version=2)
validate_event(event, version=2)
validate_module_request(method_id, request)
validate_module_response(method_id, result, request=request)
```

HTTP v2 和 event schema v2 不要求 HITL/question/tool 同步升级：当前 `X-DevFlow-HITL-Version: 1`、问题 schema v1、工具 v1 继续有效。健康响应和 OpenAPI 明确各自版本；不支持版本时拒绝消费或只读展示，不静默降级。

内部 `ModelProfile` 在 modules v2 唯一定义完整配置绑定。供应商续接元数据含来源 Run/step/attempt、profile 和受限原件引用；它自己的 `schema_version=1` 是续接格式版本，与 API v2 无关。原始字节读取、hash 核实和协议重放仍由受信适配器实现，不能以 ID 格式正确替代完整性证据。

`runtime_v2.preflight_v1_run` 只给出旧 Run 的只读/恢复阻断预检，不转换旧记录、不猜来源和执行证据，也不自动恢复图。v2 新字段不能发送给 v1 的闭合对象。没有真实业务数据库，因此本轮没有 SQL 迁移，也没有声称验证数据库升级。

尚未纳入本次发布：类型化 AgentDecision 主动提问分支、图位置核实/写者排空接口、完整图状态、容器 ImportResult 的执行接口、记忆/上下文构建/压缩生命周期。它们按 [10](../docs/design/10-runtime-dag.md)、[11](../docs/design/11-memory-context-compaction.md) 及所属协议继续演进，不能把任意 JSON 塞进引用字符串视为已覆盖。

## 保留的 v1 文件与权威来源

| 文件 | 约束范围 |
| --- | --- |
| [openapi.json](openapi.json) | `/api/v1` 的 19 个 HTTP 操作，参数、请求、响应、鉴权、幂等与能力声明 |
| [common.schema.json](schemas/common.schema.json) | 稳定 ID、版本、时间、生命周期、暂停、计量和 Run 公共投影 |
| [api.schema.json](schemas/api.schema.json) | 命令、分页、快照、审批、预算与脱敏错误 |
| [events.schema.json](schemas/events.schema.json) | 26 类持久事件、版本化 envelope 和逐类 payload |
| [question.schema.json](schemas/question.schema.json) | 问题、受限回答 schema、提交与跳过 |
| [tools.json](tools.json) / [tools.schema.json](schemas/tools.schema.json) | 工具注册定义、参数、结果、能力、权限、限额及恢复类别 |
| [modules.json](modules.json) / [modules.schema.json](schemas/modules.schema.json) | 模块间请求、响应、调用方、接收方、事务与副作用所有权 |
| [baselines](baselines) | 已冻结契约的规范 JSON SHA-256 指纹；字段顺序及排版不影响指纹 |

字段类型、必填项、枚举、大小上限和未知字段规则以这些 schema 为准。状态与副作用规则仍由 [02](../docs/design/02-runtime-state.md)、[04](../docs/design/04-tool-file-protocol.md)、[05](../docs/design/05-model-protocol.md)、[06](../docs/design/06-sandbox-security.md)、[07](../docs/design/07-reliability-lifecycle.md)、[08](../docs/design/08-human-in-the-loop.md) 拥有；文字与机器契约不一致时先修复并通过检查，再接入实现。

## 模块交互

| 边界 | 请求和结果的责任 |
| --- | --- |
| Desktop → HTTP → workspaces / conversations / runtime | OpenAPI 命令携带用户意图；服务端分配身份、序号与版本，客户端不能写入执行事实 |
| ToolGateway → RunManager | `runtime.begin_tool` 在同一业务事务内检查准入并取得启动预留 |
| ToolGateway → ToolExecutor | `tools.execute` 绑定原调用、epoch、上下文、参数摘要、策略和预留；返回事实而非 Run 终态 |
| RunManager → GraphAdapter | `graph.advance`、`graph.resume`、`graph.apply_inputs` 分别表达边界继续、等待点消费、固定输入批次应用 |
| GraphAdapter → ModelGateway → ModelProvider | `model.generate`、`model.request` 分离逻辑步骤和单次实际请求；重试与预算由 Gateway 负责 |
| RunManager / ToolExecutor → ExecutionBackend | capabilities、prepare、start、stop、inspect、collect、dispose；能力与停止证据不能替代授权 |
| ToolGateway → WorkspaceAdapter | 单文件观察和写入的身份、字节前提、after-image 与结果证据；journal 属于 runtime |
| RunManager → BusinessUnitOfWork | `storage.append_events` 只在已有业务事务中登记连续事件；提交确认后才可发布 SSE |

`modules.json` 是逐方法映射，测试会校验其 request/response 引用。内部方法不是新增 HTTP 路由。问题校验与审批判定是 runtime 用例；它们共用 RunManager 的事务入口，不建立第二套执行权。检索索引、遥测等尚未进入首版执行闭环的适配接口，后续出现真实实现时再注册，不能通过未声明载荷进入当前边界。

20 个模块方法的完整映射、六个工具的参数与恢复说明见[模块交互与工具机器契约](../docs/design/09-module-contracts.md)。模型消息体使用所选版本的 `ModelInputBundle/ModelOutput`，引用读取后也必须校验正文，不能仅检查 artifact ID。v2 的来源、续接与输入确认不回写 v1。

## 校验层次

1. 解码：`validation.loads` 拒绝重复键、非有限数、未配对 surrogate 和超深结构；传输层还须在读取正文前限制字节数。
2. 结构：`validate("api.schema.json", body, "PauseRequest")` 使用离线注册表解析 `$ref`，校验格式、类型、枚举、必填、上限及未知字段。不联网下载 schema，不转换类型，不填默认值，不修改输入。
3. 语义：使用 `api.py`、`events.py`、`questions.py`、`tools.py` 及所选版本的 `modules.py/modules_v2.py/runtime_v2.py` 检查跨字段关系、请求响应绑定、问题的动态答案、Unicode code point 偏移等。
4. 运行时：在业务事务内重新检查当前身份、版本、幂等回执、claim、epoch、暂停、取消、等待点、输入水位、预算与权限。实际路径、进程、hash 和 artifact 内容由适配器核实。

结构通过不代表已获准执行。纯校验函数只检查传入快照，不能证明数据库中的当前状态，也不能证明文件系统中的真实路径或进程已停止。未来所有适配器必须对请求和返回值分别校验，不能只校验模型输入。

### HTTP 与事件

命令的 `Idempotency-Key`、`X-DevFlow-HITL-Version: 1` 和资源版本按 OpenAPI 提交；`Authorization` 的真实有效性由后端鉴权。收到 202 只证明接受，不代表已暂停、已执行或已应用。

持久事件 `data` 同时包含 `type` 和 `schema_version`，SSE 的 `event` 必须与 `type` 一致，`id` 必须等于 `<run_id>:<seq>`。心跳使用无 ID 的 SSE comment。事件类型或主版本未知时，当前严格验证器拒绝消费；客户端应刷新快照并协商能力，不能丢弃未知控制事件后继续执行。API v2 流使用 event schema v2，存储追加使用匹配的模块 v2 入口，不能向 v1 追加接口投递 v2 envelope。历史游标保留期限和慢连接背压由未来 SSE 服务实现。

字符串长度按 Unicode code point 计算；字节上限另行检查。版本与序号不超过 JavaScript 安全整数上限。时间必须包含时区。对象默认闭合，只有问题值映射等明确声明的动态键可扩展。

### 问题与工具

问题 `response_schema` 是受限的 JSON Schema 子集：最多 16 个字段，支持文本、单选、多选、布尔、整数或数值；不接受任意 `$ref`、递归、脚本、正则或 UI 代码。先校验 schema 本身，再按持久化 schema 校验 `values`。`skipped` 不得携带 `values`，并要求 `allow_skip=true`。

新问题登记/发布还须调用 `questions.validate_question_publishability`；v2 的 `validate_question_publication` 已包含此检查。它拒绝无合法整数的区间，并构造满足必填字段的真实答案见证，按紧凑 UTF-8 JSON 核对完整 AnswerCommand 不超过 65536 字节，计入字段名、转义、外壳和版本增长余量。文本/选项采用最短编码，数值使用保守合法见证，不承诺求得所有小数表示的最小值。失败返回 QUESTION_UNANSWERABLE 或 QUESTION_ANSWER_TOO_LARGE，不能创建可回答等待，重新提案仍受预算约束。原 `validate_question`/`validate_answer` 保留历史读取与回答语义，冻结 v1/v2 JSON 和发布基线不变；该修正是发布准入实现，未新增线协议字段。

工具第一版包括 `list_files`、`read_file`、`search_text`、`apply_patch`、`execute_process`、`git_observe`。注册表规定参数与结果 schema、版本、限额、能力、权限与恢复类别。模型不能覆写这些属性。工具校验必须使用名称和版本选择定义，并把结果与原 call_id、原参数绑定。

路径采用工作区相对路径；词法检查后仍须核实真实根目录、链接、父目录与目标身份。进程工具明确区分 argv 与解释器模式。Git 观察仅在受信 profile 通过实际能力验收时可按只读处理。补丁按逐文件前提执行，由 runtime 持久登记 journal；schema 不负责执行或解析补丁。

## 运行检查

在仓库根目录，Python 3.12 或更新版本：

```powershell
python -m venv .venv-contracts
.\.venv-contracts\Scripts\python.exe -m pip install -r contracts/requirements-dev.txt
.\.venv-contracts\Scripts\python.exe -m contracts.check
```

Linux 激活相应虚拟环境后运行 `python -m contracts.check`。检查会验证全部 schema 与离线引用、OpenAPI、冻结基线及契约测试；失败返回非零退出码。[CI](../.github/workflows/contracts.yml) 在 Windows / Linux 执行同一入口。测试包含合法样例和非法反例，不启动模型、Shell 工具、后端或数据库。

## 版本和迁移

API、事件、问题 schema、工具定义、模块接口、业务库、图版本、图状态 schema 各有独立版本，不能用一个版本号推断所有兼容性。

- 已冻结文件不可原地改变语义，包括增加闭合对象字段或枚举。新增版本使用新的文件和 `$id`，保留旧版本读取能力；显式评审客户端、事件消费者与历史记录影响。
- `python -m contracts.freeze <新发布号>` 只创建新基线，拒绝覆盖或绕过已有基线。2.0.0 的清单同时覆盖保留的 v1 和新增 v2；正常检查绝不自动更新指纹。新版本必须先补旧数据读取及迁移反例测试，再冻结。
- 在 Git 仓库中使用 `python -m contracts.check --base-ref <基准提交>`，额外禁止修改或删除基准提交中已有的 release baseline。CI 自动选取 PR 基准或 push 前提交；首次引入本目录不要求不存在的旧基线。
- `migrations.plan_storage_upgrade` 检查独立数据库迁移的连续性、唯一性及校验和描述，拒绝版本降级与缺失步骤。它不执行 SQL，也不证明迁移脚本正确。
- `migrations.checkpoint_disposition` 分别比对 graph_version、state_schema_version 和完整 tool_versions。未知组合返回 `recovery_required`；终态返回 `read_only`。`compatible` 只表示版本匹配，仍须恢复协调和执行准入。

当前没有业务数据库或 LangGraph 运行时，因此没有虚构初始 SQL 迁移或声称通过数据库升级测试。接入数据库时必须补：空库建库、受支持旧库逐级升级、外键与 CHECK 检查、迁移中断恢复、备份恢复、旧 checkpoint 不自动执行，以及暂停、输入、审批、预算和未确认副作用的完整保留测试。业务 SQLite 与 checkpoint SQLite 分别迁移，不能假设跨库原子提交。
