# Overengineering Audit：过度设计审计

日期：2026-12-10。代码基线：`3947ff9`。范围：正常问答、来源与历史核验、运行状态、工具目录、图组合及进程边界。审计仅新增本文，不修改产品或实施会话的工作队列。

收尾核对：实施会话已开始修改 `sources.py`、`sources_v2.py`、`agent_sources.py`、`agent_runtime.py`，加入历史选择物化与批量读取。OE-02 应标为“基线问题已证明、修复在制”，本文未审查或验收这些并发修改。代码行号对应审计基线，后续修改可能移动位置；不要按本报告重复派发同一修复。

结论：存在明显过度设计，但集中在特定路径，不能按文件数量或类数量整体推倒。最值得优先简化的是同一历史事实被反复解码、展开与校验的机制，其次是普通问答套用任务规划流程，以及高级压缩功能对默认组装和兼容面的扩张。

已有证据来源为 [R1 记录](delivery-r1.md) 和 [校验性能审计](validation-performance-audit.md)。后者在审计时有实施会话未提交的架构分析；统计沿用原记录及其测量范围，本轮通过源码核对调用关系，未重新运行性能探针。不同测量的耗时不可直接作优化前后对比。用户已暂缓启动耗时优化，允许诊断方式进入 R1b；本报告不恢复旧的启动优先队列。

## 1. 五项检查结果

| 检查项 | 判断 | 证据强度 |
| --- | --- | --- |
| 过多抽象层和中间对象 | 局部成立：来源四层继承、跨层回调及同一数据多种表示让核验重复和修改影响难以追踪 | 当前源码明确，部分成本已有测量 |
| 重复状态管理 | 多种状态表示确实存在；尚不能证明同一任务被多个权威状态机错误驱动。主要风险是版本路径、派生状态和协调成本 | 结构明确，未发现双重执行证据 |
| 不必要的跨服务调用 | 后端主要是模块化单体，未见微服务调用风暴；进程内服务重复查询明显，普通问答的模型调用预算偏重 | 源码边界明确，网络往返成本未单独测量 |
| 过长校验链 | 明确成立，是当前最强的性能与设计问题 | 调用归因、次数与代码相互支持 |
| 超前功能 | 相对当前可用产品阶段明显：压缩后继、采纳、拒绝与失败回退的版本链远超首个问答/修复闭环需要 | 已实现的范围明确，不能说这些能力永远无需求 |

## 2. 按优先级排列的发现

### OE-01 [P1] 查询历史事实触发完整重建及祖先核验

定位：[replay_sources.py](../../backend/src/devflow/runtime/replay_sources.py#L396)、[agent_sources.py](../../backend/src/devflow/runtime/agent_sources.py#L437)、[agent_runtime.py](../../backend/src/devflow/runtime/agent_runtime.py#L405)。

`_replays` 每轮选择当前 Run 所有已采纳输出并 acquire；`_build` 再读取 material；后续来源准备、派发、采纳和终结又进入 `replay.fact`。`fact` 经 `_load_stored` 解码文档、重算 binding、核对嵌入字节、完整校验输出并重建 messages/data refs；binding 再返回来源及祖先核验。`_lineage` 内有去重，不能说完全没有保护，但新的调用作用域仍会重新做这些工作。

现有固定四响应样例记录 532 次完整 ModelOutput 校验，其中 509 次来自持久历史复核，四份输出分别出现 307/154/66/5 次。另一组归因记录 1,416 次 `_lineage`、63,829 次受测 SQL execute。后者不是物理磁盘读次数，重叠方法耗时也不能相加。

设计问题是“核验当前仍有效”与“完整重建不变历史内容”被绑在同一个读取接口。它使小型问答也支付复杂恢复/来源重建成本。不是必要安全检查本身过度，而是检查的输入准备被反复执行。

最小调整：在一次一致操作内，先物化一份已核验的历史材料，再将它交给需要的消费者；依赖核验共享该次遍历上下文，避免返回上层后重开相同遍历。可变 owner、版本、撤销、有效期和审批在原副作用/提交边界继续复查。不要直接扩大缓存跨事务/await 的寿命，也不要先新增一套全局 HistoryManager。

验收：同一响应语料、同一安全反例全部保留；完整结构解码与祖先访问次数显著下降；列出每一项仍重复工作的独立信任边界；固定消费者总耗时和 loop lag 改善。不要用更快校验器掩盖 532 次工作仍然存在。

### OE-02 [P1] 每条历史用户消息重复解析整份选择快照

定位：[sources.py](../../backend/src/devflow/runtime/sources.py#L174)。

`historical_user` 分支每次从 `run_inputs` 取同一 `input_snapshot`，重新 hash、完整 JSON 解码，然后只消费其中一个 ordinal。N 条消息重复解码包含 N 条选择的快照，形成这一局部路径上 O(N²) 的处理字节量。

现有长历史探针选择 100 条消息时，同一 89,043 字节快照解码 100 次，共 8,904,300 字节；三次检查约 0.45–0.48 秒。该样例是跨 Run 用户历史选择，不代表 100 轮模型祖先链或整个产品都是平方复杂度。

最小调整：一次操作读入并验证选择快照，按消息 ID/ordinal 建立局部索引，再逐条核对当前消息状态、版本和归属。保留快照篡改、选择变化、跨工作区和历史结果失效反例。无需新增持久缓存或新数据库。

优先级依据：它不是当前全部延迟的最大来源，但重复工作已被直接证明，边界较小，适合作为架构简化的第一个验证包。

### OE-03 [P2] 来源抽象依赖多层继承和反向调用，同一输出反复转形

定位：[sources_v2.py](../../backend/src/devflow/runtime/sources_v2.py#L68)、[agent_sources.py](../../backend/src/devflow/runtime/agent_sources.py#L54)、[validation_agent_sources.py](../../backend/src/devflow/runtime/validation_agent_sources.py#L20)、[role_output_attempt.py](../../backend/src/devflow/agent/role_output_attempt.py#L32)。

来源链为 `ContextSourceService → GenericContextSourceService → AgentSourceService → ValidationAgentSources`；基类逻辑会调用可覆写的 `_fact`，子类又进入 replay 和 assembly 核验。调用路径不是清楚的单向流水线，添加一个基础参数就要检查多层覆写，原 `preparation_check` 安装态不兼容已经说明其变更成本。该具体错误已有修复，不是本报告新发现的未修 bug。

模型输出另有可直接确认的小重复：`_decode_output` 先 `decode_model_document`，随后 `validate_attempt_output` 又完整校验输出。`PreparedRoleCandidate` 同时携带 output、decision bytes、trusted context 与证明，`ToolCallMapping` 的属性访问重新解码 bytes。准备与提交分离、外部 DTO 和内部类型分离有合理用途，但不应使每次普通内部取值都重新走输入解析流程。

最小调整：随 OE-01 的调用链简化，明确“一次解析/物化的内部结果”与“当前准入核验”的入口，保持现有外部/持久契约。先消除单次可信调用中的重复解析，再决定是否将最末端验证策略改为组合注入。不要全量重写继承体系，也不要为每个 DTO 再加一层 DTO。

### OE-04 [P2] 普通问答被放进通用计划、执行、评估、汇报流程

定位：[run_graph.py](../../backend/src/devflow/agent/run_graph.py#L252)、[run_graph.py 的角色转移](../../backend/src/devflow/agent/run_graph.py#L420)。

没有 plan 时选择 planner，有待办 step 时选择 actor，StepCandidate 转 evaluator，完成后再进入 reporter。已测无工具样例确实执行四次模型响应。源码说明这是通用任务工作流；不能据此断言所有问题必定恰好调用四次模型，但目前缺少清楚的普通对话直答分支。

复杂代码任务需要规划和验证，纯解释/问答也承担同样流程则缺少收益依据。这既增加外部模型往返，又放大 OE-01 的历史核验。四角色流程也不等于四个真正并行的 Agent。

建议在 R1b/R2 的产品决策中明确：普通对话能否由一个角色给出正式答复，需要工具或多步骤时再升级到任务路径。保留同一请求身份、模型 Gateway、权限、用量和正式结果出口；不能通过匹配“你是什么模型”这句话绕过系统，也不增加一个额外 LLM 分类器。此项会改变行为与图语义，应先确认产品范围，不能在性能修复中顺手加入。

验收：普通问答、误分类后升级、需要写文件的请求以及拒绝升级都有明确结果；比较请求次数、质量及耗时，而非只比较节点数量。

### OE-05 [P2] 压缩扩展已进入普通 Owner 的组装依赖

定位：[execution_owner.py](../../backend/src/devflow/runtime/execution_owner.py#L236)、[run_graph.py](../../backend/src/devflow/agent/run_graph.py#L74)、[compaction_versions.py](../../backend/src/devflow/runtime/compaction_versions.py#L1)。

Owner 在公共组装中接入 compaction/successor/fallback 检查回调，构建相应 preparation/adoption/continuation 对象；后面才按所选 graph version 分派编译器。图类型包含旧版、受控版、逻辑版、角色准备版、压缩版及扩展，默认路径的读者需要理解大量非默认能力。

本次按文件名统计，runtime（含 ports）和 agent 共 211 个 Python 文件，其中 64 个文件名命中 compaction/successor/fallback。该数值只说明审查面，不能当作 30% 运行耗时或直接删除的依据。已实现却还没有稳定用户闭环的高级失败路径，具有明显的阶段性超前投入。

最小调整：继续冻结新增高级分支，先将仅特定 profile 所需的组装延后到明确启用时；固定一个正常模式的生产执行路径。历史数据/图版本读取和明确拒绝规则保留。能否删除旧执行器需要统计实际持久 Run 引用及兼容承诺，不能仅看单个测试没调用就删。

### OE-06 [P2] 原生工具身份绑定到共享运行时源码，扩大常规修复影响

定位：[native_catalog.py](../../backend/src/devflow/runtime/native_catalog.py#L73)、[目录升级记录](conversation-catalog-upgrade.md)。

只读工具 implementation digest 包含整个 `runtime/tools.py`、`runtime/run_limits.py` 等共享文件。常规运行时修改因此可能改变多项工具身份，连带目录和 profile 兼容处理。已有行尾归一化修复了格式差异问题，但没有消除共享源文件粒度带来的变更扩散。

最小调整：本阶段先固定构建和一组受支持目录/配置，完成可解释升级。后续评估让发布构建清单承担整包身份，将工具行为版本与共享构建身份的关系明确化；这是协议设计调整，不能偷偷缩小 digest 覆盖来让旧身份接受新代码。

## 3. 状态管理：保留什么，收敛什么

| 状态 | 权威用途 | 审计判断 |
| --- | --- | --- |
| 业务库 Run、model attempt、工具/审批 journal | 业务终态、权限、外部副作用、幂等与持久证据 | 必须保留，不能让 LangGraph checkpoint 替代 |
| LangGraph RunState/checkpoint | 节点游标、局部值、等待与子图位置 | 必须保留；checkpoint 含 outcome/ref 不意味着第二套业务终态 |
| graph_segments、wait/resume intent、消费记录 | 双存储之间的派发与确认窗口 | 有真实崩溃一致性用途；可整合访问接口，不能直接删掉握手 |
| RunDriver.phase、Owner handles、Supervisor task flags | 当前进程调度与资源所有权 | 合理局部状态；必须由业务状态约束，不能成为恢复权威 |
| 旧 agent_loop_states/events 与新 logical model-step 计数 | 不同图协议的计数策略 | 存在兼容成本；logical 分支会跳过旧 count，未证实同 Run 重复计数 |
| replay document、context snapshot、material/messages | 历史和来源的派生表示 | 优先收敛活动路径中的重建，避免新增一套可写历史权威 |

相关定位：[RunState](../../backend/src/devflow/agent/run_graph.py#L55)、[旧 count 的逻辑分支](../../backend/src/devflow/agent/run_graph.py#L206)、[RunDriver](../../backend/src/devflow/runtime/run_driver.py#L190)、[Supervisor](../../backend/src/devflow/runtime/supervision.py#L189)、[旧 loop 表](../../backend/migrations/0017_agent_ledger.sql#L80)。

RunDriver 与 Supervisor 都能观察超时/停止，但前者推进图、后者在图等待期间监管生命周期。没有证据证明应删除其中一个；先分清“谁判定、谁持久提交、谁唤醒”，重复读和重复投影可以收敛，停止证明不能省略。迁移文件重建同名表也不能计作当前数据库同时存在多套同名状态。

## 4. 跨服务调用：没有发现微服务过度拆分

后端主要服务通过同一 Python 进程的对象调用与本地 SQLite 交互。桌面 renderer → preload/main IPC → 本地 HTTP/SSE → Python 是现有 Electron/Python 进程边界；Provider、MCP、Langfuse 是确有外部端点的适配。见 [httpTransport.ts](../../desktop/src/main/backend/httpTransport.ts#L68) 和 [Owner 组装](../../backend/src/devflow/runtime/execution_owner.py#L208)。

目前应优化的是进程内服务反复查询/重建和任务角色造成的模型请求数量。没有网络测量支撑“一堆微服务 RPC 导致慢”的结论，也没有必要为减少调用次数拆掉 IPC 的权限隔离。本次未做全量桌面网络请求归因，HTTP 接口粒度是否过细仍属待测项。

## 5. 建议执行顺序与边界

1. 先交 OE-02 的局部快照物化，验证减少重复工作可在原安全规则下成立。
2. 再交 OE-01/OE-03 的历史材料与有效性核验分离，保持当前 R1b 目标；一次处理一个调用段，避免同时新增缓存系统、内部类型框架和校验引擎。
3. 产品确认普通对话直答语义后，才实施 OE-04；其效果与底层性能修复单独验证。
4. OE-05/OE-06 先冻结和隔离影响，随正常模式发布处理版本/组装问题；暂不开展全仓删除与迁移重构。

保留外部输入严格解析、提交前动态准入、文件/进程 journal、身份及版本绑定、未知结果不重试、停止与排空证明。LangGraph 自主编排不变；图可视化只消费执行事实，不再增加一个运行状态权威。

不建议为此次审计另建长期并行工程会话；实施会话已在分析同一性能问题，应消费一份收敛的工作包。本文没有向该会话发送指令，也没有宣称任何审计建议已实施。
