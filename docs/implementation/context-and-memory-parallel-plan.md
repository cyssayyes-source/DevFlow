# DevFlow 上下文工程与记忆管理并行实施方案

日期：2026-12-10。状态：实施计划，未授权本文件以外的生产改造。依据根目录[上下文工程和记忆架构](../../上下文工程和记忆架构.md)、现有 Context Builder/Artifact/Run State、正在进行的会话历史自动选择改造及 R1 性能证据制定。

工作会话的实施依据分别见[上下文工程实施规格](context-engineering-implementation.md)和[跨 Run 记忆管理实施规格](memory-management-implementation.md)。下文保留两会话的分批关系、合流门及总体验收；启动具体工作包时必须同时阅读对应规格，不能只按本页表格开工。

Skill 接入归上下文 A2，详见[Skill 系统接入方案](skill-system-integration.md)。A 顺序完成发现/读取、Agent 接线与桌面管理，B 继续记忆工作；共享契约、bootstrap 与 UI 由 A 在合流时段串行接线，不增加第三个同时编辑上下文的会话。

## 1. 决策摘要

建立两个相互协作、但权威状态和文件所有权分开的工作流：

| 工作流 | 负责的问题 | 权威边界 |
| --- | --- | --- |
| A：Run 上下文工程 | 本轮 Agent 根据当前任务、项目、历史、工具结果和已验证状态，如何选取并组装模型请求 | 复用现有 Run/Plan/Evidence、Artifact、Provider 和 Context Builder；Working Memory 只是只读投影 |
| B：跨 Run 记忆管理 | 哪些知识值得从当前任务沉淀下来，未来如何隔离、检索、纠正和忘记 | 新增记忆记录是参考知识；不创建第二套当前任务状态，不替代实时源文件、审批、测试或 Run 事实 |

Context 负责“这一次模型调用应看到什么”；Memory 负责“哪些历史知识可能值得作为候选来源”。记忆只有经作用域过滤、时效/状态检查、上下文预算选择后才能进入 Context。项目规则与 Skills 是受信任源/能力定义，不冒充 Memory；History、Summary、Checkpoint 和 Memory 不共用一个可写存储模型。

根目录文档中的建议比例、token 数、检索权重、记忆索引大小均视为待测实验参数，不能硬编码为产品标准。目标源码目录是逻辑职责图，不要求批量建立 Manager、Repository、Engine 等空壳模块。

## 2. 当前基线与必须复用的工作

- 用户已要求同一会话自动管理历史，移除逐条勾选。该前后端改造已经在共享工作区完成一轮实现与针对性测试，尚未完成真实桌面验收；按当前工作区交付记录复核并冻结后作为 A 的先决输入，不重复实现。入口记录：[automatic-history-frontend.md](automatic-history-frontend.md)。
- 现有确定性 Builder、ContextUnit/SourceGuard、Provider 投影、容量拒绝、Artifact 原件、工具调用与结果配对、Run 状态和 LangGraph checkpoint 继续复用。
- R1 性能工作已有历史物化/祖先核验的局部优化证据，但全链路时间和 loop lag 尚未通过。上下文评测必须继续统计重复 SQL、解码、祖先遍历、CPU、wall time 与 loop lag，不得因新增来源令性能回退而不知情。
- 已有 LanceDB/ONNX 是代码索引实现，不等同于记忆向量数据库。记忆首版优先 SQLite 事务和 FTS5/精确过滤；只有对照评测证明关键词/结构检索不足，才评估复用 LanceDB。
- 自动摘要/压缩存在版本、恢复和旧 Run 兼容成本。首两批不重开全量压缩/fallback/successor/state13 队列。先证明确定性裁剪、工作记忆投影和工具输出摘要足够；单独工作包经评测后才扩充摘要。

R0 共同入口：先记录自动历史改造的实际 SHA、协议版本、测试和真实桌面未通过项；复用 Context 基准固定语料。两个工作流开始修改前各登记准确文件及唯一写者，旧共享工作目录中的改动不能自动视为已合流。

## 3. 两批并行节奏

每批由 A 与 B 各交付一个垂直可验收包；批次内并行，批次间通过稳定的只读 DTO/消费者契约合流。Shared API、migration registry、bootstrap 和跨域集成一次只允许一个集成写者。

| 批次 | A：Run Context | B：Memory | 共同出口 |
| --- | --- | --- | --- |
| 第 1 批：连续运行的可靠上下文 | 自动会话历史、只读 Working Memory、工具结果按需投影、基线容量选择与上下文构成诊断 | SQLite/FTS 记忆最小记录、用户明确写入/纠正/删除/停用、隔离检索 API；默认不自动提取或注入 | 普通对话能稳定续接；用户能管理一条被隔离的长期记忆；无跨作用域读取 |
| 第 2 批：按任务扩展上下文来源 | AGENTS.md/目录规则、轻量 Workspace Snapshot、精确/词法/符号按需检索、Skills 渐进加载；完成时按测试与预算决定压缩 | 完成任务后生成待确认的记忆候选、去重/冲突/失效、受控召回并接入 A 的候选上下文单元；语义索引仅作可选实验 | 固定任务集证明来源正确、召回有用、上下文成本可控，重启后可继续并能纠正/遗忘记忆 |

不能把第 2 批的依赖提前塞进第 1 批：首批不需要向量库、跨会话自动学习、全量 Skill/MCP 动态发现，也不要求新的复杂压缩图。

## 4. 工作流 A：Run 上下文工程

### A1：连续历史和当前任务投影

1. 消费并验收自动历史工作：普通逻辑 Run 由服务端依据 Session 自动选择合格消息；创建意图冻结 ID/版本/顺序；相同幂等键和未知回执使用相同快照。UI 分页不决定模型上下文。
2. 从现有权威 Run 配置、Plan、已接受证据、未完成步骤、当前用户约束及停止/暂停事实生成只读 Working Memory。每次模型调用按角色投影必要字段，不新增持久可写 `working_memory` 表，不让模型直接写可信完成/测试/审批状态。
3. Context snapshot 明确来源类型、稳定顺序、版本/hash、必要/可选性、作用域及实际 Provider 投影。避免每个来源再套通用 Manager；优先复用现有 ContextUnit、manifest 和 SourceGuard。
4. 工具原始输出继续在 ArtifactStore；模型请求只包含受限投影。按工具类型返回退出码/摘要/错误位置/受限片段与 artifact 引用。重读原始 artifact 走既有授权 Gateway。保留 Provider 工具消息配对与不透明 continuation。
5. 加入可重复离线语料和只读组成诊断：各层字节/token 估算、源 ID、剪裁原因、工具输出原始/投影大小、构建耗时。诊断不进入稳定 Prompt 前缀，不记录秘密、原始思维链或完整无界日志。

A1 出口：首轮、第二轮、多轮分页、重开/未知回执及并发创建按固定历史快照工作；用户修改/撤回对话不会改写已创建 Run。普通请求不引入新的全量历史回放；输出配对、来源拒绝和跨 Session/workspace 测试通过。Token meter 仍标明估算，不宣传 Provider 精确值。

### A2：项目、检索和按需能力

1. 从工作目录向上发现适用 AGENTS.md，按路径层级和当前操作路径选取；只读必要规则文件及其版本，不预加载所有子目录内容。仓库文本按不可信数据处理，绝不提升系统策略或工具权限。
2. Workspace Snapshot 采用已有只读本机接口，按需收集仓库根、Git 分支/脏状态摘要、主要语言/构建入口和适用规则引用。文件/进程状态变更后重新取事实，不把启动时快照当永久事实。
3. 检索顺序默认是显式路径/选区 → 文件名/Glob/Grep → 已有符号索引 → 可选语义检索。每级由任务需要触发；返回引用、范围、当前文件 hash 与短片段，进入模型前再按当前工作区核实。不把整个索引结果直接灌入 prompt。
4. Skills 先以受控清单的短 metadata 发现，按需读取单个 SKILL.md，再按需读受限资源。首版可使用本地受信目录和现有仓库技能文件；禁止自动运行脚本、MCP 启动或加载任意资源。记录来源、hash、scope 和成本。
5. Planner/Actor/Evaluator/Reporter profile 先做基于现有输出/工具职责的静态差异投影，不建独立角色 memory store。普通回答角色允许直接答复与否由 Agent 决策契约另行验收；本包不以复制完整角色流程作为上下文设计前提。
6. 只在 A1/A2 证明超限或重复内容造成目标失败时，提出有界 Compaction 子包。摘要为派生候选，保留原始来源和拒绝恢复路径；不允许摘要替代实时授权、测试或文件事实。

A2 出口：对受控小仓库完成指定任务时只加载相关规则、符号/文件和 Skill；更新文件后不会使用陈旧片段；无索引/无 Skill 时清楚降级到基础搜索；恶意规则、跨工作区和过期索引场景均拒绝或标为不可用。

## 5. 工作流 B：跨 Run Memory

### B1：安全的显式记忆基础

1. 定义最小 Record：稳定 ID、kind、scope/scope_id、标题、内容版本与 hash、来源引用及版本/hash、evidence class、status、适用条件、创建/更新/验证/过期时间。类型先限三类：用户偏好、项目约定、已验证任务经验。不保存原始对话、代码正文、凭据、未经验证推断。项目/workspace scope 必须绑定 workspaces 模块的真实 Workspace ID，不以路径或项目同名代替身份；纠错创建新 revision，不原地改写历史内容。
2. 复用现有 `business.sqlite3` 和 Unit of Work；不另建记忆数据库。SQLite 是唯一权威，FTS5 作为可重建查询索引。DB migration 由指定集成写者合入，memory 模块本身不得拥有独立状态副本。启动缺少 FTS 能力时可降级为有界关键词扫描，但不能静默放宽 scope。
3. Scope 首版限 user 与 project/workspace；Session/branch 仅做来源维度，不跨范围共享。每次读写由当前 Workspace/用户能力决定，scope 是硬过滤，不参与软排序。
4. B1 只允许用户明确要求“记住”后写入，并支持用户纠正/编辑/删除/停用；B1 不生成待确认候选，也不依赖 Memory Inspector。B2 才增加候选确认入口。Memory 内容进入模型均作为不可信参考资料，不能覆盖系统、项目权限、当前请求或只读权威事实。
5. 记忆来源保存稳定 ref/hash 和来源类别以便解释。召回不递归验证整段历史祖先；代码相关记忆返回后必须按当前文件/配置重新核对。不能以 `verified` 标签替代对可变事实的当前检查。
6. 建立最小管理读模型或 API：按 scope 列表、查看来源/状态、修改、忘记、按 scope 禁用召回。桌面 Memory Inspector 不在 B1 实施；若 B2 候选确认需要 UI，只增加完成该确认所需的最小入口，不扩成独立管理工作台。

B1 出口：记忆 CRUD、FTS 查询、scope 拒绝、删除后索引同步、事务回滚、旧 DB 迁移及敏感数据拒绝均有测试；默认不开跨 Run 自动记忆召回，旧 Run 与现有 artifact/history 数据不迁移或重写。

### B2：候选提取、整合与受控召回

1. 从成功/失败终态或明确用户纠正生成 MemoryCandidate，不在每次模型/工具调用后运行提取。首版候选包含事实类别、正文、来源 Run、证据级别、适用项目/版本和建议动作；默认待用户确认。
2. 按稳定 key + scope 做简单精确去重；遇到冲突时生成候选让用户选择旧/新/并存/都删除，不做模型自动覆盖。状态有限：candidate、active、stale、superseded、revoked。无需建立 ADD/UPDATE/MERGE 等通用工作流引擎。
3. 召回顺序：scope/status hard filter → 精确术语/路径/error code → FTS5 关键词 → 可选结构化标签排序；Top-K 与预算有上限。初期不增加向量记忆检索，不重复实现代码索引。
4. A 消费只读 `MemoryCandidateContext` 单元：标题、简短正文、来源/证据级别、有效状态和明确的“非权威参考”标识。先提供独立查询 API/adapter，不让 B 直接修改 A 的 Context Builder 或图状态。
5. 过期/用户纠正/文件或版本不匹配只会让记忆降级、标 stale 或退出默认召回；不隐式删除来源记录。忘记操作需使 FTS 结果不可见并保留必要的最小撤销 tombstone，以防后台整合再次写回。
6. 异步提取若无现成可靠任务队列，首版在 Run 终结后用有界、可重试、幂等的后台任务；不能阻塞用户最终答复。若生命周期/队列不存在且工作量不成比例，先提供用户确认的同步候选生成，不提前造通用作业平台。

B2 出口：跨会话对照证明至少一个高价值记忆能减少重复探索/输入 token 或改善约束保持；关闭记忆时无额外检索；错误/过时/越权记忆不会改变当前业务事实。达不到正向收益时默认关闭自动召回并留作显式搜索。

## 6. 分批并行实施与合流门

### 批次一：A1 与 B1 并行

- A1 唯一修改上下文/history/context-builder 文件；先消费自动历史改造的稳定提交/交接，不碰 memory 表和 migration registry。
- B1 唯一修改新 `memory/` 模块和 `tests/memory/`；migration/schema 注册由合流写者完成。不得改 `agent_runtime.py`、Builder 或前端对话主流程。
- 共同协议仅约定只读 `MemoryCandidateContext` 的字段草案及 scope 字典；首批无默认 memory injection，因此两边不等待对方的生产代码。
- 合流出口：A1 独立通过当前对话续接/上下文快照；B1 独立通过显式 CRUD/FTS/权限测试。集成写者运行完整 schema/contracts、迁移及单一构建检查。

### 批次二：A2 与 B2 并行

- A2 实现项目规则、Workspace Context、检索与 Skill 加载；不改记忆存储、候选提取或 Memory Inspector。
- B2 实现候选生命周期和 FTS 召回；通过 A 已接受的只读 context-source 接口提供数据，不改 Context Builder、角色图或模型决策契约。
- 两边共用 manifest 字段约束和 context-eval harness：来源、scope、hash、token estimate、selection reason、age/status。
- 合流先由 E2E 集成者接 MemorySource adapter；按 feature flag 默认关闭逐步灰度。若语义检索缺少效果证据不接 LanceDB。

### 集成阶段：一名写者负责跨域接线

1. 同一候选上接通 A 输出的 ContextSnapshot 和 B 的 memory candidate adapter。
2. 运行固定 eval 及跨 workspace/恶意内容/过期数据安全套件；桌面只读展示实际所选来源和省略原因，不展示私有推理。
3. 只对行为变化触及的契约、迁移和安装包重验；产品主线完成真实桌面多轮/重启流程。
4. 每批分别记录实测 token/估算、模型请求数、Context Build wall/CPU/SQL/JSON 数、召回命中、任务成功与约束保持。Prompt cache 只报告 Provider 原始 usage 字段；未获得真实 cache 数据时写“未测”。

## 7. 文件所有权建议

| 范围 | 批次一负责人 | 批次二负责人 | 不可并行共享点 |
| --- | --- | --- | --- |
| Context/runtime | A：`backend/src/devflow/context/` 的既有 Builder/Projection 相关文件；具体清单在工作包启动时核定 | A：项目规则/检索/skills 新增模块 | `runtime/agent_runtime.py`、ExecutionOwner、图/角色协议由一个集成写者修改 |
| Memory | B：新增 `backend/src/devflow/memory/` 与对应测试 | B：同目录 candidates/FTS retrieval/lifecycle | migrations、`bootstrap.py`、common Context DTO 各自只设一个写者 |
| Desktop | A：仅自动历史相关会话 UI/IPC 已属既有独立工作包 | A：后续只读来源 Inspector | `PersistentWorkbench.tsx` 和设置导航一次只允许一个桌面写者 |
| Contracts | 只提交各自不可变消费 DTO 提案 | 合流写者决定是否新增公开版本 | `contracts/baselines`、生成文件、`uv.lock` 严禁双写 |

团队启动时逐文件核对 `git status` 和既有交付，不能覆盖自动历史改造仍在制的前后端文件；如该工作尚未稳定合入，A1 先做接口/评测，不与其共享写同一文件。两个平行会话不代表要创建两套永久服务或两份产品状态。

## 8. 固定验收集

| ID | 用例 | 成功条件 | 禁止行为 |
| --- | --- | --- | --- |
| C01 | 普通会话第二轮自动续聊 | 服务端确定选择历史，顺序稳定，分页不改变请求 | UI 勾选 ID 控制上下文 |
| C02 | 未知创建回执后重试 | 原幂等请求使用原冻结来源 | 混入后来消息或生成新 Run |
| C03 | 100 轮长会话/容量边界 | 原始目标约束仍在，保留/裁剪原因可解释，超限安全拒绝 | 固定任意层级比例，不标估算为精确 token |
| C04 | 大型 Shell/搜索输出 | Artifact 保留完整原件，模型只见有界投影，能按权限取范围 | 拆散工具调用/结果或把无界日志每轮重放 |
| C05 | 当前 Plan/进度/约束投影 | Working Memory 与权威 Run 数据一致，重启后重建一致 | 新建第二权威可写状态 |
| C06 | 项目规则与恶意指令 | 适用文件按目录载入；仓库内容不能提权/覆盖安全政策 | 全仓预载或把仓库文本当系统指令 |
| C07 | 代码变更后重复检索 | 旧 hash 结果标 stale/拒绝，当前工作区重新读取 | 把旧向量片段当当前事实 |
| C08 | 跨项目记忆 | scope 硬隔离；无权限结果不存在于上下文 | 用排序分数代替权限过滤 |
| C09 | 用户纠正/忘记 | 冲突候选可确认；撤销后 FTS/默认召回不返回 | 后台自动将旧记忆写回 |
| C10 | 提取出的失败经验 | 仅候选且可追溯；确认后跨 Run 找回并改善一个固定复测任务 | 未验证推断直接成为事实/指令 |
| C11 | 缓存稳定性 | 固定系统/工具定义/消息序列化前缀；真实 Provider cache 字段如有则原样测 | 为命中而保留过期权限或声称未测的收益 |
| C12 | 闭环性能 | 对照同一固定语料记录耗时、SQL/JSON 次数、token 和效果 | 用组件通过/Prompt 变短宣布产品效果 |

C01/C02 复用自动历史工作包测试，不重复创造第二套来源协议。长会话规模、token 预算及阈值由既有 100 条/1 MiB hard bounds 与 Provider profile 作为初始安全边界，再以实际样本调整软预算。

## 9. 明确不在前两批实施

- 为抽象目录图创建的完整 ContextManager + 6 个子 Service + 每源 Repository。
- 每轮调用外部 Token Counting API；Prompt 固定按 12/13/15/25/20/10/5% 划分。
- 默认自动语义摘要、全局自动改写历史、跨 Run 自动记忆注入。
- 记忆知识图谱、复杂可信度传播、递归 source lineage、独立 Redis/向量服务。
- 自动将经验转 Skill、任意自动执行 Skill 脚本、自动启动 MCP server。
- 完整 100-skill/数百工具动态加载平台与为未来角色预建数据库。
- 为 Context Inspector 伪造 cache hit 或过程动画；界面仅呈现真实 ContextSnapshot 事实。
- 因“可能提高缓存命中”永久锁定历史或保留失效授权。稳定前缀作为可观察优化，不改变语义正确性。

## 10. 放行规则

- 第一批目标不是功能数量，而是消除手动历史选择、维持 Run 状态连续性，并让记忆可被用户显式掌控且无默认跨 Run 副作用。
- 第二批只有在第一批的候选和来源边界稳定后启动；每项新来源必须有一个固定用户任务证明其增益。
- 两个流程都按一个完整交付包推进；连续两轮仅增加内部协议而没有提高固定场景结果，停止扩展并回到测量。
- 任何阶段不得跳过现有审批、来源/当前文件核对、工具副作用账本或未知结果处理。
- LangGraph 仍由 DevFlow 自主编排；LangChain、LanceDB 可在已有 adapter 中按需使用，不成为 Memory 的新公共协议。
- 完整发布仍需同一构建下桌面闭环、数据升级、契约和适用 Provider 评测；组件或离线 Memory Eval 单独通过不构成整体通过。
