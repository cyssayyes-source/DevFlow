# A 消费方接口核对

依据：`three-session-plan.md` 4.1、02/05/08 的事务规则，以及 B 的 `session-b-progress.md` 和候选 `agent/human.py`、`agent/model_call.py`。本记录不表示 G0 已冻结；下述运行时用例尚未实现。

## 已可交付的 A 能力

- Artifact：`SqliteArtifactRegistry.register(tx, record, kind=..., created_at=...)` 已可将 B 的 `RunModelArtifacts` 注册回调接入业务库。回调须由 A 的组装层持有固定 Run 与 kind，不接收来自模型的权限参数。登记必须提交后返回，文件 I/O 在事务外。
- Credentials：`PersistentCredentialResolver` 实现现有 `CredentialResolver`。`SqliteProviderConfigurations` 保存规范化 endpoint/profile/reference/version 和撤销，组装层读取指定可信版本后传给 `BoundModelCredentials`。历史可读不代表仍可执行。
- Workspace/Session：已提供创建用例，工作区注册使用真实身份观察，后续执行仍重验身份。当前尚无 Run 创建和 HTTP 入口。

## B 候选调用边界的反馈

1. `ModelCallRuntime` 的单 attempt、复用已采纳结果和将退避交回调度器的方向与 05 一致。A4 将实现相应业务操作；`retry_wait` 必须关联持久 retry 事实与旧 attempt 的本地处置证据，不能仅用 wall clock 令其 ready。计费收尾和采纳分别保存。
2. `HumanRuntime` 的 prepare、entry recheck、inspect、after-wait 分段与 08 一致，但 `recheck_wait_entry(identity, request, binding)` 目前没有显式原始 continuation/task/namespace/checkpoint 输入。必须通过正式 DTO 或组装时受限能力提供可核实位置，不能从 request_id 猜测图位置；这由 B 的图领域文件维护。
3. preparing 不等于 pending。A5a 的协调器将在持久 interrupt 核实后发布审批；业务决定提交唯一 intent 后才派发 resume。`after_wait` 只读取已由协调器核实的消费，不能把图节点返回当作已消费。
4. `settle_unentered_wait` 所需“步骤已停靠、从未进入、无在途 resume、旧写者已排空”证据必须来自协调器核实。不得在仍运行的图节点中宣称其自身 driver 已停止。证据不足保留名额并走核对。
5. `InputBatch` 和 `AppliedInputs` 沿用 B 的候选 graph 端口；A5b 保存 prepared 批次及原始来源，确认时重验 Run/epoch/水位/revision/完整 checkpoint 绑定，终态或 abandoned 不补确认。
6. `current_decision_basis` 必须核实 SourceGuard 失效/撤销/到期，即使 context_revision 未变化。完成候选由 A6 在图外核验结果、输入、验证状态和写者终结屏障后提交。

上述 DTO/Protocol 目前位于导入 LangGraph 的 `agent/human.py` 与 `agent/model_call.py`。在 A 生产实现消费前，由其 B 语义所有者将正式共享部分放入不含框架依赖的 B 所属 ports 文件，并提供独立 schema、序列化 fixture、正反例；A 不直接让核心运行时导入这些图实现模块。

## 交付顺序

A1 Message/工具元数据与 G0 缺口 -> A2 Run/准入 -> A3a 只读 Gateway -> A5a 真实等待链 -> A3b/A4/A5b/A6。上述未就绪用例不能由恒真回调、内存 registry 或模拟成功替代。B 的真实 DeepSeek 证据和 OpenAI 暂缓状态由 B 自己的交接记录维护，A 的 G3 整体放行仍未完成。
