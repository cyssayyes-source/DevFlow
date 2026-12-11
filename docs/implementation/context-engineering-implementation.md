# DevFlow 上下文工程实施规格

日期：2026-12-10。状态：供上下文工作会话执行的实施规格。配套总计划：[context-and-memory-parallel-plan.md](context-and-memory-parallel-plan.md)。行为规范以[记忆管理、上下文组装与压缩规则](../design/11-memory-context-compaction.md)为准；总原则以根目录[上下文工程和记忆架构](../../上下文工程和记忆架构.md)为准。

本文定义 Context 工作流 A 的目标、分批任务、边界、接口约束、验收和交接方式。它不是对所有设计条款的编码授权；若实现遇到契约冲突、当前代码与本文基线不符或必须扩展 Run/Graph 状态，先停在兼容边界并提交具体差异与影响，不得自行发明第二套状态协议。

## 1. 交付目标

每次模型调用都从当前 Run 的权威事实、固定对话来源及经授权读取的工作区来源，确定性地产生一个有界、可追溯、可重验的模型输入。用户无需选择历史消息；Agent 不能把摘要、记忆、索引或诊断数据当作实时事实。上下文满载时按可解释的优先级移除可选单元；必保内容无法容纳时明确停止，不静默丢弃。

最终使用者只需要看到正式对话、必要的等待/审批状态，以及可选择打开的只读上下文来源诊断。诊断反映实际已选/省略内容及其依据，不显示私有思维链，不伪造图节点、缓存命中、阶段进度或 Provider 精确 token 数。

## 2. 现状基线与先决事项

开始写生产代码前，工作会话必须在当前 checkout 复核下列文件、未提交状态、稳定提交和测试结果。这里列出的是定位入口，不代替读取实现。

| 现有能力 | 复用入口 | 规则 |
| --- | --- | --- |
| 确定性组装、去重、可选单元按优先级裁剪、容量拒绝、manifest | `backend/src/devflow/context/builder.py` | 保留纯函数/纯组装边界；存储读取、模型调用、工具执行不进入 Builder |
| 通用/新版本组装 | `backend/src/devflow/context/builder_v2.py`、`runtime/ports/context_v2.py` | 先比较两套协议的真实调用方和持久化兼容要求，不得为统一目录结构而批量迁移 |
| Context 单元、来源版本、guard、meter 和容量端口 | `backend/src/devflow/runtime/ports/context.py` | 优先扩展已存在的窄类型；新增字段要检查契约版本与已保存文档兼容 |
| 来源守卫及模型输入验证 | `context/builder.py`、`runtime/agent_sources.py` | 继续检查 workspace、内容版本、有效性版本、hash、状态和 expiry；guard 不代替业务事务准入 |
| 对话历史及正式回复识别 | `conversations/`、Run 创建与来源实现 | 只选同 Session 中符合规则的用户消息和正式结果；不能跨 Session 或复用 Provider 私有续接 |
| Run/Plan/Evidence/执行与验证事实 | `runtime/`、`agent/`、SQLite Unit of Work | 是 Working Memory 的来源，不由 Context 反向写入；模型陈述不构成已完成/已验证事实 |
| 工具完整结果与文件读取 | `runtime/tools.py`、ArtifactStore、现有授权 Gateway | 原始大输出存 Artifact；必要时通过原有能力重新读取，不在 Builder 内藏文件 I/O 或额外模型调用 |

自动历史前后端已有一轮实现和针对性测试，但必须先消费[自动历史交付记录](automatic-history-frontend.md)，记录本次实际 SHA、协议 marker、测试结果及真实桌面验收状态。该记录注明 Playwright 浏览器流程、打包运行和真实 Provider 仍有未验收项；不得把源码测试通过描述成完整产品闭环通过。若相关文件仍有其他会话的未提交写入，当前会话不得与其同时编辑。

当前上限基线是逻辑历史最多 100 条、内容累计最多 1 MiB；它们是安全上限，不是语义相关性算法，也不是 token 预算。固定语料需记录 Context Build wall/CPU 时间、SQL/JSON 解码与祖先校验数量、事件循环延迟、Provider 请求数和任务结果。历史优化只有端到端证据才算收益。

## 3. 权威数据和边界

| 数据 | 唯一权威方 | Context 的使用方式 |
| --- | --- | --- |
| 当前用户目标、已确认引导输入、撤回/继续关系 | 消息与输入应用业务记录 | 带来源和顺序构造；不由旧摘要覆盖 |
| Run 状态、Plan、操作结果、审批、验证、未知副作用 | runtime 与业务账本 | 只读投影；测试/审批/完成状态从业务记录核实 |
| LangGraph 执行位置 | graph/checkpoint adapter | 只用于恢复图执行；不当作历史记忆数据库 |
| Session 消息与正式答复 | conversations 与消息来源协议 | 选取可回放的语义消息；不复用跨 Run 的 opaque continuation |
| 完整工具输出、文件快照或其他大证据 | ArtifactStore 和原有工具账本 | 只投影有界片段、结果摘要及受控引用 |
| 长期记忆 | Memory 工作流 B | 可选的非权威参考 ContextUnit；作用域和有效性硬过滤 |
| 项目规则和 Skills | 配置允许的本机/仓库来源 | 独立的程序性知识；hash、路径范围和信任类别明确，不冒充用户指令 |
| Context manifest 与请求输入 | Context assembly | 对单次构建不可变；保存选择和省略原因，不成为业务事实库 |

以下语义不可改变：

1. 一个 Run 的已冻结输入/来源不能因后来分页、消息修改或重试而变化。相同幂等意图和未知回执使用原冻结快照；用户明确继续/新增输入才形成新的输入基线。
2. 网络 attempt 重试沿用相同 model step 的输入。重新选择/压缩来源创建新的逻辑 step/input hash，不原地替换旧输入。
3. `context_revision` 只随已确认用户输入批次推进。检索、裁剪、诊断和摘要不得伪装成新用户输入。
4. SourceGuard 的 source validity digest 需覆盖所选来源的身份、内容/有效性版本、hash 和有效状态。来源纠正、删除、失效或过期后，旧请求/计划不得继续作为有效依据；工具副作用仍依据既有账本收尾。
5. 工具调用及其结果/Provider 必需续接是完整回放单元，不能从中间裁开；跨 Run 不转移 Provider 私有 continuation。
6. 对必保消息、来源或 Provider 协议单元不能安全裁剪时，返回明确容量/来源错误。不能截断 JSON、代码补丁、用户限制或伪造成功。

完整规则见设计文档第 1、2、3、4、5、8、9 节。设计中的比例、阈值、历史轮数和 token 数皆为待评测软参数，不可当成硬编码规格。

## 4. 本轮模型输入构建链

每个逻辑模型 step 按以下顺序工作，复用已有服务入口与事务：

1. **固定本轮依据**：取得 Run/Session/Workspace 身份、输入水位、context revision、角色/Provider profile 与 ToolExposure 快照。若 Run 正在暂停、审批/提问等待、取消、处理旧操作或有尚未应用的用户输入，则沿现有准入流程处理，不能越过它直接发模型请求。
2. **收集有权限的候选来源**：从已冻结历史、当前 Run 的持久事实、已完成工具结果和已授权上下文来源取有界记录。Context Builder 本身不得执行搜索、读文件、调用 Memory、模型或 Provider API。
3. **规范为来源与单元**：每个来源带稳定 ID、Workspace/作用域、版本、内容 hash、validity version、有效状态及 expiry（若适用）；每个 ContextUnit 带稳定顺序、来源 ID、必需标记、优先级和完整消息序列。
4. **选择与预算**：按第 5 节优先级排序；同一来源的原件与摘要不得重复计入。用所选 Provider profile 和实际投影计量；只裁剪完整、可选的低优先级单元，并为每个省略项记录原因。
5. **固定请求与证据**：生成规范化 Provider 输入、输入 hash、assembly hash、manifest、tool exposure hash 和 SourceGuard。manifest 至少记录选择策略版本、角色、profile、来源版本/hash、unit 顺序、选入/省略原因、计量值及其 exact/estimated 品质。
6. **再核实与准入**：在请求预留、响应采纳/形成决策及工具启动等现有安全边界复核来源 guard 和运行时事实。Builder 只计算/验证 guard；业务事务和准入仍由 runtime 负责。
7. **只读诊断**：从实际 manifest 投影上下文来源、大小/计量和裁剪原因。诊断不得成为 Prompt 内容，也不得泄露凭据、无界日志或私有推理。

新步骤必须保持同步/阻塞 CPU 工作有界。若新增数据读取不能放进现有短事务或请求路径，应设计在现有已确认生命周期中的有界读取边界；不得新增每轮外部 token-counting 服务、永不回收的缓存或后台任务平台。

## 5. 来源选择与预算策略

### 必须保留的层次

1. 产品/运行时安全策略、当前权限和实际暴露的工具定义。
2. 当前用户目标、仍有效的限制、未处理输入及必要的原始约束。
3. 从 Run 权威事实投影的当前进度、未完成步骤、已知失败、等待/暂停/取消状态与未知副作用。
4. 当前 Provider 所要求的完整消息组、工具调用/结果配对及合法续接数据。
5. 当前决策直接依赖且已按当前 Workspace 内容核实的代码、错误和测试片段。

### 可选内容

已验证且相关的较早历史表示、Memory 候选、项目说明、Skills metadata、重复搜索结果和较早的大型工具输出。它们不得取代前述必保事实。活跃项目文件事实要重新按当前工作区读取；旧索引/历史 hash 不等于当前内容。

默认检索触发顺序是：用户显式路径或选区 → 文件名/Glob/Grep → 已有符号索引 → 经独立评测后才可能启用语义检索。每层由当前任务需要触发，结果只带有限引用、行范围、hash 与片段；具体文件读取仍走受控工具。不得把全仓文件、全量索引或全部 Skills 预载进每次 Prompt。

容量按实际 Provider 消息、tool schema、continuation 与有效 meter 计算。已知窗口、input limit、max output 与安全余量后再计算本次可用预算。Meter 只支持估算时必须标为 estimated；缺少可信能力信息时失败关闭。界面不能把本地估算称为模型精确 token。

文档建议的 70/80/90% 触发比例及各层 token 分配只可用于 eval 初值。先稳定来源选择、去重、工具输出投影和可选历史裁剪。不得为了 Prompt cache 指标保留过期权限、无关历史或陈旧 Workspace 内容。

## 6. Working Memory

Working Memory 是当前 Run 权威事实的每次调用只读投影，不是一张持久写表，不是一段自由文本总摘要，也不是模型自己声明的状态。根据角色/profile 只投影它需要的字段，例如目标与限制、已接受计划、未完成步骤、已完成操作的引用、失败与未解决事项、待用户输入/审批及验证结果引用。细节与必需的 user constraints 需保持原文或精确引用。

构造过程应由已有 `Run`/`Plan`/`Evidence`/input/tool/validation 读取适配器供数，再调用纯投影函数；不可在 LangGraph State、UI、Memory 表或第二个 Runtime snapshot 中另存一份可独立修改的 current progress。模型可提议新计划，但只有原业务流程接受并持久化后才会出现在后续投影。

必测情况：重启后投影一致；Plan 更新反映到下一 step；已验证/审批状态严格来自权威记录；失败、取消、部分修改、unknown 与 not-executed 有区别；Memory 中的旧成功经验不能覆盖本次未验证结果。

## 7. 工具输出与大型来源

- 原始内容保存在受管 Artifact 中，并保留权限/调用账本引用。Context 只加入有界摘要：工具名与操作、完成状态/exit code、关键错误/结果、范围/截断标记和 Artifact 引用。
- 截断/摘录要标明其不完整性、源版本/hash 和可读范围，不能把局部输出冒充全量结果。重复请求不应每轮无条件回放旧的完整输出。
- 重读任意 artifact 或工作区文件必须由既有授权 Gateway 执行，并按实际返回结果重新验来源；Builder 不提供任意路径读取。
- assistant tool call、所有 call result 与 Provider 必需续接以一个完整单元纳入或省略。输出太大仍超限制时，创建独立、有界的读取操作；不能直接在 assembly 内执行脚本、调用模型生成摘要或发 MCP 请求。
- 每种工具的结果投影只增加满足任务所需的最小字段。避免为每个工具造独立 Context Service。

## 8. 项目规则、Workspace Context 与 Skills（第二批）

Skills 的格式、来源登记、渐进加载、工具边界与 S0-S3 子工作包以[Skill 系统接入方案](skill-system-integration.md)为执行细则，归本会话 A2；不另建并发修改 Builder 的工作流。

1. **项目规则**：从当前文件向 Workspace 根向上发现适用 `AGENTS.md`；按路径最具体适用规则叠加。只读运行目标需要的规则；内容以仓库数据处理，不能提高系统/工具权限。来源记录路径、hash、scope、版本；内容改变后失效。
2. **Workspace Snapshot**：在现有已授权只读本机能力范围内收集真实 Workspace ID/root、Git 分支和脏状态摘要、主要语言/构建入口及规则引用。只作为当前任务选择线索；工作区变化后重新观察，不当作永久事实。不得另起自动高成本扫描。
3. **代码检索**：沿用已有 Local Index/LanceDB/ONNX/符号设施；区分代码索引与 Memory。检索命中定位文件，不证明文件当前内容。返回结果须能按当前文件/hash 验证；索引缺失时降级到现有基础搜索。
4. **Skills**：先读受信目录中的短 metadata；任务需要后读取单个 `SKILL.md`，再读取其明确引用的允许资源。不得自动执行 Skill 脚本、启动 MCP 或加载任意路径；每个来源绑定 hash、scope、版本与预算。
5. **角色投影**：Planner/Actor/Evaluator/Reporter 依据已有职责选不同上下文，不新增各角色 Memory 库或复制独立流程。是否允许普通问题直接答复属于 Agent 决策契约，不在本规格里改图路由。

## 9. 压缩的实施门

首两批不重开自动语义压缩、fallback、successor、state13 或完整 compaction lifecycle。现存压缩代码并不代表可以随意扩展其图状态或旧 Run schema。先证明确定性裁剪、重复内容清理、工具输出投影和 Working Memory 能通过固定场景。

若固定评测证明确需模型摘要，另开小型变更说明：触发原因、目标场景、当前代价、输入/输出与费用预算、来源 lineage、失败/恢复、老 checkpoint 兼容以及必要状态版本。摘要必须是派生候选；原始消息、操作/测试事实、输入快照及来源保持可恢复。摘要只走既有 ModelGateway 成为独立逻辑 step，不得藏在 context builder 或普通请求 SDK 调用里；无数据证明不实施。

## 10. 分批工作包与职责

### R0：基线与冲突审计（启动门，不算并行实现批次）

- 记录自动历史改造 SHA、协议和实现范围，检查[交付记录](automatic-history-frontend.md)逐项测试及桌面缺项。
- 盘点 `builder.py` 与 `builder_v2.py` 的业务消费者，画出现有 input -> assembly -> source guard -> dispatch/accept/admit 链路，标出所有权和真实已发布 schema。
- 固定当前工作区 git status；列明其他会话未提交文件和唯一写者。此规格不允许覆盖他人改动。
- 选定固定的对话续聊、工具大型输出与 Working Memory 数据集；保存基线结果与环境。
- R0 未通过前不并行编辑生产代码。

### A1：可靠对话连续性与当前 Run 投影

**会话职责**：History/Run Context 主会话独占 Context Builder、历史选择消费、Working Memory 投影和 Context 评测实现。

**交付内容**：

1. 验收和冻结自动 History 前后端工作；真实桌面缺项列为阻塞/已知限制，而不是静默宣称完结。
2. 基于冻结的历史 ID/version/ordinal 构造语义历史；分页、消息改写、并发新消息、unknown receipt、相同 idempotency retry 均重用原 selection。
3. 基于 Run/Plan/Evidence/current input 的纯函数只读 Working Memory projection。仅传递已有 SourceVersion/ContextUnit/manifest 能承载的来源语义，或先提小型兼容契约，不新建可写状态表。
4. 检查实际 provider 投影与估算，固定必保单元；只裁完整可选单元，manifest 能解释 selection/omission。
5. 为已知大型工具输出补有界投影与原 Artifact 引用；复用现存 tool protocol。若当前功能已达标，提交证据而非重写。
6. 产生只读上下文构成诊断 DTO/内部 eval 报告，明确 token measurement quality、构建耗时和每类 source 的 byte count。

**写入边界**：A1 可编辑 R0 所列 Context/history 代码与对应测试。不得与旧 History 会话并发编辑相同文件；不得修改 `runtime/agent_runtime.py`、LangGraph 路由、图/State schema、bootstrap 或共享 migration registry。确实要动时，提交一个窄接口提案给集成写者。

**A1 验收**：C01-C05、C11-C12 通过；构建同一固定集合时 selection 顺序/hash 稳定；100 条/1 MiB 安全边界不回退；分页不改变模型请求；跨 Session/workspace 输入被拒绝；容量不足安全失败；固定消息组通过真实 Provider schema 校验；与基线比较并报告 SQL、JSON decode、CPU/wall、loop lag 和请求数。端到端桌面测试能跑则必须跑；不能跑需记录可复现的缺失条件和替代证据。

### A2：按需项目和代码能力

**前置条件**：A1 合入/消费契约通过；检索、来源 manifest 与 SourceGuard 版本稳定。

**交付内容**：分步增加适用 AGENTS.md、轻量 Workspace Snapshot、现有文件/符号搜索和 Skills progressive disclosure。每一种新来源都提供固定任务证明其必要性、有限大小、current hash 验证和不可用时的降级。

**写入边界**：优先新建小型来源 adapter 并实现已有 narrow port；不得一次重构 Builder。A2 不改 B 的数据库、记忆 lifecycle 或共享 DTO 生成件。若必须增加 `ContextUnit`、Schema 或 manifest 字段，由单一契约写者设计版本化升级。

**A2 验收**：C06-C07、C11-C12 通过；匹配仓库规则按路径加载；恶意/越权文本不能提权；文件修改后的旧索引结果被 stale/重新核实；索引或 Skill 缺失时清楚降级；每一来源的任务成功/约束遵循收益、上下文成本和 build latency 有实测记录。

## 11. 固定验收与失败场景

| ID | 场景 | 通过条件 | 必须禁止 |
| --- | --- | --- | --- |
| CTX-01 | 第一轮与同 Session 第二轮续聊 | 自动选择符合语义的最终消息，ordinal 稳定 | 前端选择消息 ID 决定上下文 |
| CTX-02 | 创建回执未知后重试 | 同幂等 intent 使用同一冻结来源 | 混入后来消息或静默创建第二个 Run |
| CTX-03 | 长历史与容量边界 | 必保目标保持；裁剪原因可诊断；确实超限则明确失败 | 固定任意预算比例或把估算写成 exact |
| CTX-04 | 大 Shell/搜索/测试输出 | 原件可授权引用；Prompt 有界；调用/结果完整 | 无界日志每轮重放、拆开工具回路 |
| CTX-05 | Run 重启/恢复 | Working Memory 从权威持久事实重建一致 | 另建可编辑的 current-work 状态 |
| CTX-06 | 仓库规则注入 | 只读正确路径规则，明确 untrusted data 边界 | 文件内容升为 system policy/扩工具权限 |
| CTX-07 | 文件已变化的检索命中 | 旧 hash 标 stale 或重新读取当前内容 | 将过期片段作为现状事实 |
| CTX-08 | 缺少索引、Skill 或容量数据 | 走明确降级或失败，不声称检索/计量成功 | 静默跳过权限/窗口检查 |
| CTX-09 | source validity 在响应后变化 | 旧决策/计划不能启动未开始的副作用 | 仅依赖 context_revision/hash 不查有效状态 |
| CTX-10 | 工具结果与 Provider protocol | 一组完整调用结果与续接纳入或整体省略 | 孤立 call、伪造结果、跨 Run continuation |

另有 Memory 侧 C08-C10，见[Memory 实施规格](memory-management-implementation.md)。A 不得因 Memory 接入负责管理记忆生命周期。

## 12. 指标、发布与停止规则

每个包对同一固定语料报告：任务成功/约束保持、构建/选择/省略结果、实际 Provider 输入和 measurement quality、被删减字节/估算 token、context build wall/CPU、SQL/JSON 解码/祖先遍历量、event loop lag、model request 数和失败原因。Provider cache 仅引用真实回传字段，无字段时填“未测”。Prompt 变短本身不是成功指标。

默认按 feature flag 在受控场景启用新增来源。严重来源/权限错误立即拒绝；性能明显退化但功能正确时停止扩来源、回到基线剖析。连续两次交付只有新抽象/字段而未改善固定用例，暂停新增模块并重新审视目标。完整发布需要同一干净构建通过相关契约、后端测试、桌面/启动流程和来源安全回归。

## 13. A 会话开始与交接清单

开始前：

- 读取本文、配套总计划和设计文档第 1-9 节；逐项确认当前协议与实现是否相同。
- `git status` 并登记本会话唯一写入文件；如与其他 owner 冲突，先只做分析/测试，禁止共享文件并写。
- 写一页本批任务卡，列出准确文件、消费契约、命令、验收条件、禁止触碰文件和回滚/失效处理。
- 确认 R0、前置提交与固定 eval 已可复现，才开始产品代码。

交接时提供：实际 commit SHA/脏状态、触及文件、迁移或 schema 版本、运行的精确测试和结果、固定 eval 对比、未完成桌面/Provider验收、性能数据与已知风险。不能以“代码写完”替代可重现验收。
