# 规范归属、整改记录与验证门槛

版本：v0.4。日期：2026-12-05。状态：设计决策已确认；契约验证与运行时验证分别记录。

本文件是设计导航和整改记录，不定义第二套执行规则。修改规则时先修改所属文档，再同步数据表示、机器契约和测试；其他文档通过链接引用。高内聚以明确的事实所有者和事务入口落实，低耦合以稳定的领域接口及适配器落实，不为尚未出现的需求拆微服务或引入通用框架。

## 1. 单一规则归属

| 范围 | 权威文档 | 下游如何使用 |
| --- | --- | --- |
| 模块职责、依赖方向、客户端与技术选型 | [01 系统架构](01-system-architecture.md) | 模块目录和实现依赖按此组织 |
| Run 生命周期与终态 | [02 生命周期](02-runtime-state.md#run-lifecycle) | 数据、API 和前端只表达这些事实 |
| 执行准入、审批、恢复与写者终结屏障 | [02 准入](02-runtime-state.md#execution-admission)、[审批](02-runtime-state.md#approval-protocol)、[恢复](02-runtime-state.md#recovery-protocol)、[终结](02-runtime-state.md#termination-barrier) | 工具和模型准入复用同一 RunManager 事务入口 |
| 数据关系、API、SSE、消息来源与界面投影 | [03 数据契约](03-data-api-contracts.md)、[消息来源](03-data-api-contracts.md#message-provenance) | 不另定义执行状态或授权条件 |
| 工具完整操作、文件 journal 和验证证据 | [04 工具协议](04-tool-file-protocol.md#tool-boundary) | 平台适配器提供事实，runtime 持久登记 |
| 供应商 profile、attempt 互斥、采纳和计量 | [05 模型协议](05-model-protocol.md#provider-profiles)、[attempt](05-model-protocol.md#model-attempts)、[预算](05-model-protocol.md#model-budget) | SDK 差异封装在 Provider；图不管理 HTTP 重试 |
| Git 观察、执行隔离、原始证据与导入权限 | [06 Git](06-sandbox-security.md#git-observation)、[证据](06-sandbox-security.md#artifact-security)、[导入](06-sandbox-security.md#container-import) | 能力描述不替代授权，本机执行不宣称沙箱隔离 |
| 存储故障、退出、升级及备份协调 | [07 生命周期](07-reliability-lifecycle.md#backup-barrier) | 共用停止与排空机制，保留各自停止原因 |
| 暂停、问题、引导、输入批次和等待值 | [08 HITL](08-human-in-the-loop.md#pause-protocol)、[问题](08-human-in-the-loop.md#question-protocol)、[输入](08-human-in-the-loop.md#input-protocol)、[等待](08-human-in-the-loop.md#wait-protocol) | 02 只引用其控制维度，03 定义表示，前端不推测状态 |
| 模块和工具 schema 的使用映射 | [09 模块契约](09-module-contracts.md) | 方法、版本与字段以对应机器 schema 为准 |
| 执行段和节点组织 | [10 运行时 DAG](10-runtime-dag.md) | 编排引用上述行为，不创建另一套生命周期或授权 |
| 记忆作用域、上下文组装、容量与压缩 | [11 记忆与上下文](11-memory-context-compaction.md) | 沿用 03 的消息来源和 05 的协议状态，新增构建与压缩契约独立演进 |
| 记忆作用域与失效、上下文选择、容量与压缩发布 | [11 记忆与上下文](11-memory-context-compaction.md) | 消费固定来源与有效性版本，复用模型预算、输入水位和恢复边界 |
| 图状态类型、节点数据流与 StateGraph 构图映射 | [12 图状态与类型](12-graph-state-typeddict.md) | 行为由 02/05/08/10/11 拥有；设计类型不冒充已发布机器契约 |

文档中的表格可用于阅读和场景解释，不能独立成为另一份规范。发现冲突时暂停依赖该冲突的接入，修正权威来源和引用后再验证。源文档应保留稳定锚点，避免用易变章节号复制规则。

## 2. 本轮整改

以下八项的设计已补齐。契约测试仅证明输入、输出与传入快照符合约束；尚未实现数据库事务、实际图驱动器及执行器，因此运行时验收仍待完成。

| 编号 | 问题与修订结果 | 规则归属 | 必须保留的验收 |
| --- | --- | --- | --- |
| R1 | Git 查询可能隐式执行程序或写索引；专用观察 profile 限制配置、环境、命令参数和能力 | [06 Git](06-sandbox-security.md#git-observation) | 注入 fsmonitor、external diff、textconv 等配置；证明不执行、不写入，能力不足拒绝或进入审批路径 |
| R2 | 恢复原件与脱敏冲突；原始字节和展示投影独立 ID/hash，原件受限访问 | [06 证据](06-sandbox-security.md#artifact-security) | 二进制和含秘密前像往返 hash 一致；展示/遥测不泄露原件，缺失原件不能恢复 |
| R3 | 取消可能越过在途 checkpoint 写入；终结先排空写者，输入确认核对 epoch、状态和旧水位 | [02 终结](02-runtime-state.md#termination-barrier)、[08 输入](08-human-in-the-loop.md#input-protocol) | 延迟 checkpoint 提交期间取消；终态/abandoned/旧 epoch 确认被拒绝，已证实批次只确认一次 |
| R4 | 同 step 重复请求与迟到响应争用；唯一当前本地 attempt、CAS 预留和唯一采纳 | [05 attempt](05-model-protocol.md#model-attempts) | 重复调度只发送一次，旧本地请求未处置不重试；迟到结果只补审计和幂等费用 |
| R5 | 完整响应缺 usage 被误判失败；响应与计量完整性独立 | [05 重试](05-model-protocol.md#model-retry) | 完整无 usage 可采纳且不重试，保守计量；partial 有 usage 仍不形成决策 |
| R6 | 引导前旧完整答复污染下一 Run；消息来源与用途独立，默认按 result_message_id 选择 | [03 消息](03-data-api-contracts.md#message-provenance) | A 答复后引导生成 B；新 Run 默认只带正式结果 B，重连可识别 A 的来源与失效 |
| R7 | 到期只依赖定时器；发布、answer 和 skip 事务检查服务端时间 | [08 问题](08-human-in-the-loop.md#question-protocol) | 定时器未运行且 now=expires_at 时仍拒绝发布/回答/跳过；已提交幂等回执不重复答复 |
| R8 | 备份先关写入导致收尾死锁；先关新执行准入并排空，再冻结全部写者与 GC | [07 备份](07-reliability-lifecycle.md#backup-barrier) | 注入在途工具、图写入和 GC；备份引用完整，失败只解除本次维护原因 |

补充决策：Electron + React + TypeScript 的评估与 Vue 对比在 01；OpenAI/DeepSeek 的固定 profile、可配置 model_id 和不切换策略在 05；容器结果导入使用受限专用边界在 06。它们不改变上述八项编号。

<a id="contract-alignment"></a>

## 3. 契约演进与证据等级

设计 v0.4、契约发布 2.0.0、HTTP v2、事件 schema、HITL 协议、工具版本、图版本和数据库版本分别演进。任何一个号码都不隐含其余兼容。新增机器契约保留冻结 v1 文件及读取入口，不向 v1 的闭合对象添加字段。

v2 的本轮范围为：Run 的固定供应商 profile、消息来源和用途、供应商续接引用、模型 attempt/采纳约束、输入确认及相关版本化载荷。未改变语义的工具和问题类型复用明确版本的 v1 定义。具体文件、入口与检查命令见 [contracts](../../contracts/README.md)；机器结构以 schema 为准，事务行为以本表列出的所属协议为准。

旧记录不通过默认值猜测 source_attempt_id、context_revision、续接数据或 checkpoint 已应用事实。历史可按原契约只读呈现；继续执行必须具备完整证据并重新通过恢复协议。缺证据进入 recovery_required，不能以格式转换完成替代安全恢复。这里没有业务数据库，不创建虚构 SQL 迁移。

| 等级 | 可以表述的结论 | 不能据此推断 |
| --- | --- | --- |
| 设计已补齐 | 已确定规则归属、失败语义和验收场景 | 程序已实现或并发正确 |
| 契约验证通过 | schema、离线引用、输入输出反例和冻结基线检查通过 | 数据库 CAS、操作系统权限、供应商协议往返已验证 |
| 原型已验证 | 指定依赖/平台版本下的实验及故障注入有结果证据 | 所有版本、平台或生产负载均成立 |
| 集成验收通过 | 实际执行链满足明确场景和约束 | 没有残余风险或所有任务都能完成 |

### 3.1 本次验证记录

2026-12-05，在 Windows 项目虚拟环境执行 `python -m contracts.check`：11 份 schema、两版 OpenAPI、1.0.0/2.0.0 两份发布基线及 119 项测试全部通过。冻结 v1 指纹保持一致；新增 [2.0.0 基线](../../contracts/baselines/2.0.0.json)包含本轮 v2 文件。OpenAPI 和 JSON Schema 均使用本地离线引用解析，未知引用拒绝，不依赖外网下载。

正反例覆盖旧版读取/混版拒绝、模型 profile/消息来源/续接绑定、缺 usage 的完整响应、输入确认的终态/代次/水位约束、模型 attempt 处置和采纳、问题到期及投影来源。另检查了文档链接、显式锚点、代码围栏与 JSON 示例。未执行实际模型请求、数据库迁移、Git profile、进程监管、容器或 LangGraph 集成验收；八项整改在本轮关闭的是设计缺口。

## 4. 实现前的风险原型

| 优先级 | 原型与通过条件 | 未通过时的处理 |
| --- | --- | --- |
| P0 | LangGraph 三类继续路径、一次有界执行段、checkpoint 写者排空、输入确认崩溃窗口 | 调整图分段和适配接口，暂停恢复能力不得对外承诺 |
| P0 | SQLite 事务竞争、事件提交、attempt CAS、批次确认、唯一等待名额 | 修正数据库约束和用例，不能靠前端按钮禁用保证互斥 |
| P0 | Windows 进程监管、多级子进程停止、PID 身份和启动预留处置 | 保留 claim 并要求核实；不得退化成只 kill 父进程后宣告停止 |
| P0 | 两家模型工具回路、流式结束、原始续接往返、缺失 usage、重试关闭与费用差额 | 限制支持的 model/profile 组合，明确能力错误 |
| P0 | Git 观察 profile 在实际版本不执行配置程序、不写工作区或索引 | 不提供自动只读授权 |
| P0 | 两库、artifact、后台写者及 GC 的一致备份/恢复与缺失证据处理 | 暂不开放可恢复备份承诺 |
| P1 | Electron 打包、受限 IPC、主进程令牌、后端启动退出及断线恢复 | 不把独立启动预览当作完整客户端 |
| 后续隔离阶段 | Linux 容器身份、资源/网络/挂载限制、云端清理与导入前提冲突 | 禁用隔离模式或导入；不降级成受控本机执行 |

50 组评测用例属于实现阶段的目标。固定任务、仓库版本、模型配置和验收脚本，分别报告任务成功率、验证结论、请求次数、原生 token 与估算费用；不将文档设计或契约测试数量当作任务成功率。
