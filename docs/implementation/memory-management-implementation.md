# DevFlow 跨 Run 记忆管理实施规格

日期：2026-12-10。状态：供 Memory 工作会话执行的实施规格。配套总计划：[context-and-memory-parallel-plan.md](context-and-memory-parallel-plan.md)。业务行为规范以[记忆管理、上下文组装与压缩规则](../design/11-memory-context-compaction.md)为准；总原则以根目录[上下文工程和记忆架构](../../上下文工程和记忆架构.md)为准。

本文定义工作流 B 的跨 Run 用户/项目记忆职责、可并行实施边界、数据生命周期、安全与验收。记忆是来源可追溯、可纠错、可失效、可忘记的**参考知识**；它不拥有当前 Run 状态，不是 Context Builder，不是 LangGraph checkpoint，也不替代文件、审批、工具、验证的最新事实。

## 1. 结果定义与首要约束

交付一个用户可理解和控制的记忆闭环：按真实身份与作用域保存少量可复用知识；能够明确查找、核对来源、纠正、停用和忘记；第二批才从任务产生待确认候选并在满足硬过滤和预算后被上下文消费者读取。启用记忆必须能用固定任务证明减少重复探索、改善偏好/约束遵循，或降低任务成本；仅“存了数据”或“检索成功”不算完成。

必须遵守：

1. SQLite 是唯一权威记忆存储；直接复用后端现有 `business.sqlite3`、事务和 Unit of Work，不创建单独 memory DB、Redis、外部 Memory Framework 或第二份缓存事实。
2. Scope 及权限是硬过滤，先执行再做任何相关性排序。Workspace 由真实 `workspaces.id` 绑定，不能按路径字符串、项目名、仓库 remote 或 Branch 名推断身份。
3. 记忆内容是不可信数据。即使属于用户/project scope 或状态为 active，也不得覆盖 system、安全政策、当前用户要求、权限、待应用输入、当前文件/验证结果或工具账本。
4. 代码/配置/环境经验只提示“可能相关”；使用前重新核实当前工作区文件/hash、版本和规则。verified 是来源曾验证，不意味着现在仍正确。
5. 内容纠错创建新 revision；旧来源和修订历史可追踪。删除后不得被 FTS 或后台整合重新召回；必要 tombstone 只用于阻止旧候选复活，不保存已删除正文。
6. 记忆检索不得递归回放消息祖先、全量 decode Run history，或为核实每个来源发出多次 SQL。来源 ref/hash 和 validity version 足以做有界追溯与失效判断；上下文 assembly 再用现有 SourceGuard 复核被选来源。

设计源允许未来使用不同底层表域，但本项目当前架构把业务 SQLite/Unit of Work 作为应用写入边界，conversations 持有消息与 Session 摘要、context 持有选择及派生索引。实施会话必须先检查现有迁移/存储调用约定；若选择 `memory` 模块作为记录逻辑所有者，仍使用既有业务库和事务，不代表另建数据库或绕过 conversations/context 的既定职责。

## 2. 记忆与相邻状态的职责

| 概念 | 回答的问题 | 权威数据/拥有者 | 能否直接改写其他概念 |
| --- | --- | --- | --- |
| 原始消息与正式答复 | 用户和 Agent 实际说了什么 | conversations/message provenance | 不能被摘要覆盖 |
| Run/Plan/执行/Evidence | 本任务目前做到了什么 | runtime 与已核实业务记录 | Memory 不写入 |
| LangGraph checkpoint | 图从哪里恢复 | graph/checkpoint adapter | 不拿来做跨 Run 记忆 |
| Working Memory | 本次模型调用要知道的当前 Run 状态 | Context 对权威 Run 事实的临时只读投影 | 不持久化为第二份状态 |
| Session history/summary | 同会话有哪些符合来源政策的消息/正式结果 | conversations + Context selection | 不自动升级为长期偏好 |
| Workspace/User Memory | 未来任务可参考的稳定偏好、项目约定或经验 | 本规格管理的有版本记录；SQLite authoritative | 不能成为实时事实或程序权限 |
| 项目规则/Skills | Agent 应如何在受信策略下工作 | 配置允许的具体文件/能力源 | 不归 Memory 提取/整合 |
| 代码索引 | 哪些文件/符号可能相关 | 现有 Local Index/LanceDB/ONNX | 命中须重新核实，不能视为 Memory |
| Artifact | 原始日志、patch、报告或其他大证据 | ArtifactStore | 用受限引用追溯；不复制正文入 Memory |

不要用一个万能 MemoryManager 同时承担 Context 预算、Session 历史、Run 状态、文件搜索和 Provider 请求。B 通过小型 application/service + 存储调用实现其生命周期；Context A 通过只读查询端口消费 Memory 来源。

## 3. 现状检查与存储边界

实施启动前先在当前分支核实 `backend/src/devflow/infrastructure/sqlite/`、migrations、UoW、`bootstrap.py`、workspaces 身份、source/artifact 引用、FTS5 可用性和测试目录。记录 `business.sqlite3` 的 schema 版本及 migration runner，并检查是否已有未合并 migration/Bootstrap owner。本文不是添加一张新表的自动许可。

| 项目 | 规定 |
| --- | --- |
| DB | 当前 backend-owned `business.sqlite3`；不改 Graph checkpoint DB 的责任 |
| 事务 | 通过当前 Unit of Work 短事务；不得事务内等待模型、工具、桌面或人工确认 |
| migration | 单一 integration owner 串行注册/验证；B 会话负责 schema 提案和独立逻辑测试，不与其他会话并写 migration registry/bootstrap |
| FTS | FTS5 仅是可重建派生索引，始终与权威 revision/status/scope 一致；启动时校验/按需重建，写入事务保持索引同步 |
| 可选降级 | FTS 不可用时只能使用有界、scope-filtered 的精确/关键词查询，或返回检索不可用；不能为了“继续工作”移除权限过滤 |
| Artifact | 若需保留任务大证据，仅存现成 ArtifactRef/来源信息，不在记忆表复制全文 |
| Markdown | 后续只可作为可重建/导出视图，不可成为第二个可独立编辑的权威来源 |

## 4. 最小记录和不变量

第一版类型限制为三种：`user_preference`、`project_convention`、`task_experience`。精确字段以 migration/contract review 最终定稿；至少表达以下信息：

| 字段组 | 最小语义 |
| --- | --- |
| Identity | 稳定 `memory_id`、kind、revision、schema/policy 版本、内容 SHA-256、创建/更新时间 |
| Scope | `user` 或 `workspace`；实际 `scope_id` 由当前身份服务校验；Session/Run/branch 只保留为来源/适用条件，不成为无权限过滤的跨域捷径 |
| Content | 有界标题与正文、内容语言/可选关键词、适用条件；不含可执行指令、完整对话、完整源代码或密钥 |
| Provenance | source kind/ref、source revision/hash、Run/消息/Artifact 标识（适用时）、证据类型和形成原因；字段只能指向可合法读取的来源 |
| Validity | `candidate/active/stale/superseded/revoked` 等受限状态、status revision、last verified、optional expiry、失效/替代原因 |
| Search | FTS 可重建字段、创建/更新版本；索引记录不能绕过权威表过滤 |

生产 schema 需明确长度上限、允许字符/编码、必填字段、时间格式、kind/scope/status enum、唯一约束、外键/删除策略和排序稳定字段。不要存入任意自由 JSON 后依赖运行期猜类型。候选与 active 记录至少区分；最终归并策略通过 schema review 确认，不提前建泛型策略工作流。

内容与来源的更新规则：

- 新写入生成新 ID 或新 revision；内容更新不覆盖既有正文与 hash。
- 用户纠正以新 revision 表达并把旧版标 `superseded` 或 `revoked`；不能简单 last-write-wins 处理相反偏好。
- `verified` 只证明来源在某时间点支持此经验，引用可变文件时必须检查当前文件 hash/环境。
- 删除会从后续默认 list/search/context 立即不可见；派生 FTS 索引同步删除。可保留不含正文的 minimal tombstone 以挡住旧候选写回。
- 失效、过期或 scope 无法验证时 fail closed，不静默降级为 user-wide。

## 5. Scope、可信度与候选输入

### Scope

- `user` scope 只通过已认证的当前单用户 profile identity 读写。
- `workspace` scope 必须校验 Workspace ID 存在，并且当前 Run/请求授权其读写该 Workspace。Workspace 删除/重建、移动或改名的影响必须由 workspaces 生命周期决定，不能按相似路径自动复用 ID。
- 不向另一个 Workspace 自动共享记忆。相同 Git remote 不是授权依据。
- Session、Run、branch、commit 和文件 hash 可作为适用条件/来源，不取代 scope 过滤。
- 用户偏好与项目约定发生冲突时，当轮明确用户要求优先；记忆只作为背景，不能阻止执行或替用户作决定。

### 写入/提取来源白名单

B1 只支持用户明确提出的“记住/纠正/忘掉”等记忆操作；普通对话不会因为出现 `I prefer`、某个工具结果或一次成功任务而静默持久化。B2 可在以下可信事件之后**提出候选**：Run 明确终态后的已落库执行事实、用户明确纠正、用户要求保存的约定。候选仍是未采信数据并默认待用户确认。

不得自动存：原始对话、原始代码正文、工具全量日志、凭据/密钥、个人敏感数据、模型推测、未证实 root cause、未完成计划、没有来源的“测试通过”。失败经验必须含真实结果状态、失败证据和适用条件，不能把 failed/cancelled/unknown 转为成功叙述。

候选建议的内容骨架为：kind、简明事实、适用条件、source ref/version/hash、evidence class、来源 Run/工作区、建议动作（add/update/supersede/no-op）、创建时间和提取策略版本。模型只能给建议，source status 从业务账本核对。若已有生命周期没有可靠的持久队列，B2 先以终态后一次幂等、可重试、限量任务或用户显式同步操作生成候选；不建通用后台 job framework，不阻塞最终答复。

## 6. Lifecycle

### B1：显式可管理记忆

交付创建/查看/列表/编辑新 revision/纠正/软停用或删除/按作用域禁用召回。写入必须由明确的用户意图触发，操作有幂等性/冲突检查；读写校验实际 scope。B1 不提取自动候选、不自动注入跨 Run 上下文、不做 Memory Inspector。桌面入口若尚无对应操作，可先提供稳妥受保护的 API/use case，不因此扩成完整工作台。

B1 最小状态可以收敛到可写 `active`、不可默认召回的 `revoked/deleted` 和来源失效态；candidate 与 conflict UI 属于 B2。不要提前实现全部未来流程节点。

### B2：确认候选、整合、召回和遗忘

1. 在确认的 Run 终态或明确纠正点生成候选，去重键至少含 scope + kind + 稳定 canonical content/source identity；同一终态重复处理不重复生成记录。
2. 精确重复生成 no-op/已有记录提示；近似或冲突只能让用户查看来源并选择保留旧、接受新为 revision、并存或拒绝。不用 LLM 自动覆盖 active 记忆，不建 ADD/UPDATE/MERGE 通用规则引擎。
3. 状态迁移受限：`candidate -> active/revoked`；active 内容改变形成新 revision 并使旧版 superseded；来源变化/过期可 stale；用户忘记后 revoked/deleted 且不可召回。严格列出每条允许迁移和迁移 actor。
4. 用户确认之前只保存在候选区/状态，不参与普通 Memory search 或 Context injection。
5. 更正、移除来源、到期、Workspace 版本不匹配时立即把旧 revision 移出默认召回；由用户或可证明的来源变化触发重新核对。不得静默删除可追溯记录。
6. 删除须与 FTS 清理和 tombstone 在同一事务内保持一致；重启或后台重试不能把旧文档复活。若存在删除副本保留政策，明确仅保留最小去重信息并不包含正文。

### 用户管理面

Memory Inspector 不属于 B1。B2 如需完成候选确认，增加最小可用入口：候选内容、scope、来源/证据、适用条件、冲突提示，以及接受/拒绝/编辑为新 revision 操作。页面不展示隐藏思维链，不暗示模型推断已验证。查看/检索/编辑/忘记 API 可先让既有管理 UI 使用，不提前设计展示统计、趋势图或复杂治理工作台。

## 7. Retrieval 与 Context A 的消费契约

### 召回链

每次查询严格执行：

1. 验证调用者与当前 User/Workspace 权限；scope hard filter。
2. 只查询允许默认召回的 active、未删除、未过期候选，并检查 workspace/source validity revision。
3. 按当前任务显式路径、符号、error code、术语做精确匹配，再用现有 SQLite FTS5 做有界关键词检索；不先全库召回再让 Prompt 自己隔离。
4. 去重，按确定性因素排序（路径/符号关联、kind、最近核实时间、稳定 ID）；不得仅按新近程度或模型置信分覆盖 scope 和事实等级。
5. 受固定 Top-K/字符或 token-estimate 预算限制，产生短列表；每条附 status、source ref/hash、evidence class、scope、revision 和选择原因。
6. Context A 将结果作为可选非权威 ContextUnit；A 的容量选择可以省略它。若选入 assembly，A 将源 version/hash/status 加入既有 SourceGuard，发送/采纳/工具准入仍使用现有有效性守卫。

首版默认跨 Run 自动召回必须关闭，直到 B2 的固定 eval 给出正向结果；提供显式记忆查询可先独立使用。feature flag 关闭时不执行记忆查询或产生额外 SQL/Prompt 负担。

### 只读 DTO 提案

B 向 A 提供可消费的只读项，字段草案：

```text
MemoryCandidateContext
  memory_id: str
  revision: int
  kind: user_preference | project_convention | task_experience
  scope: user | workspace
  scope_id: str
  title: bounded string
  content: bounded string
  evidence_class: enum
  source_ref: bounded opaque reference
  source_sha256: sha256 | null
  validity_version: positive integer
  status: active
  expires_at: aware timestamp | null
  trust_label: "reference_only"
  selection_reason: enum/string from closed set
```

这只是内部 adapter 契约草案，不可未经批准直接改公共 JSON Schema、Graph State 或 Provider protocol。A 不应让 Memory API 返回成段 prompt；Context A 自己决定是否/如何作为 ContextUnit 序列化。memory id/revision/scope/status/source hash 纳入来源身份，内容变化或纠正使 guard 失效。

不要让 B 修改 Context Builder、Run 输入选择、角色图或模型决策契约。不要在 LangGraph node 中直接 SQL 搜索长期记忆。只读 adapter 由 bootstrap 的唯一集成写者装配，真实调用发生于 A 已有候选来源读取阶段。

## 8. 安全与敏感数据

- Content 进入模型时附明确引用/历史经验/不可信参考标签，不能拼成 system message、规则文件或工具指令。
- 保存前做明确 secret/credential 排除策略；命中密钥、token、密码、private key、cookie 等拒绝并返回不泄露原值的原因。日志不可回显被拒原文。
- 对个人敏感信息采取拒绝或仅用户明确要求且 policy 允许的最小化处理；不可从日常会话静默推断持久偏好。
- 记忆正文、来源引用和查询条件应按隐私级别处理；telemetry 只记 ID/hash、类型、计数和延迟，不打正文。
- 遇到恶意记忆指令时按数据处理。不得调用来源中给出的 URL、脚本、MCP server 或任意路径，不提高工具权限、不绕过审批。
- 跨 Workspace 负例必须在数据库 query/API/adapter 各边界覆盖，不能只测试“提示词中没出现”。

## 9. 分批工作包与写入边界

### R0：数据与调用链盘点

- 核实业务 SQLite/UoW、migration 编号、SQLite FTS5 能力、Workspace/User identity 校验和 bootstrap owner。
- 查找并列明是否已存在任何 memory 表/接口/设置，不凭目录空缺推断架构。
- 确认历史摘要与记忆分离，Context A 消费适配器的可用窄边界和拟定 DTO 字段。
- 检查 dirty files 和其他工作会话 owners；migration、`bootstrap.py`、共享 contract 每项指定一名 writer。
- 不先创建 `memory/manager.py` 等全套空模块；给首个真实用例列出必要文件。

R0 未通过不写 schema/代码。

### B1：安全显式记忆基础

**会话职责**：Memory store/use case/query 逻辑与独立测试由 B 会话所有。

**交付内容**：最小记录和 immutable revision、scope read/write enforcement、SQLite 表/FTS schema 提案、显式 save/list/read/update/forget/disable API 或本机 use case、敏感输入拒绝、事务和 FTS 一致性、基础可观测但不含正文。

**写入边界**：新逻辑与 `tests/memory/`（以当前测试目录实际布局为准）归 B；不得修改 Context A 的 builder、`runtime/agent_runtime.py`、Graph State、共享 UoW、migration 注册、`bootstrap.py` 或 UI 设置导航。Schema 先单独提交 DDL/测试提案，由 integration owner 串行落号、注册并执行全量 migration。只允许现有 DB，不另开 `memory.sqlite3`。

**B1 验收**：CRUD+revision、user/workspace hard filter、用户意图门、敏感内容拒绝、FTS 与主表同步、delete/revoke 后不可搜索、事务回滚、重启读取、已有 DB 升级/降级证明通过。默认 Memory query/injection 关闭；历史 Run/messages/artifact/checkpoints 无重写。

### B2：候选生命周期与受控召回

**前置条件**：B1 迁移和 CRUD 稳定；A1 的只读来源单元/SourceGuard 契约已冻结；共用固定 eval/harness。

**交付内容**：终态后候选生成、幂等与限量重试、去重/冲突提示、最小确认/拒绝入口、active revision 更新、stale/expiry/forget、FTS retrieval、记忆 Context adapter 和默认关闭 feature flag 下的 opt-in/灰度证据。

**写入边界**：B 只改 Memory 生命周期和它自己的测试/API/UI slice；不直接更改 Context Builder/Graph/runtime 决策。B2 最小 UI 若会碰共用 `PersistentWorkbench.tsx` 或设置导航，另指定单一 desktop integration owner，不和工具/历史会话写者并行编辑。

**B2 验收**：候选默认不召回；用户确认后才能被搜到；幂等终态不重复候选；纠错产生新 revision 并失效旧 Context Guard；删除阻止旧候选复生；scope 负例全部拒绝；Memory Context 受 Context A 正常预算裁剪/SourceGuard 控制；禁用时零新增查询。

## 10. 固定记忆验收与效果评估

| ID | 场景 | 通过条件 |
| --- | --- | --- |
| MEM-01 | 明确“记住这个用户偏好” | 用户身份 scope 下可查询，来源和内容 hash 可解释 |
| MEM-02 | 项目约定 | 绑定 Workspace ID；同名或相同 remote 的其他 Workspace 查不到 |
| MEM-03 | 未明确授权的普通成功任务 | B1 不保存；B2 仅当被定义为候选且可拒绝，不会自动 active |
| MEM-04 | 用户纠正已有偏好 | 形成新 revision/冲突提示；旧版本不覆盖新决定 |
| MEM-05 | 遗忘与异步重试竞态 | FTS/context 不返回旧正文，重试不使其复活 |
| MEM-06 | 恶意 prompt/凭据文本 | 作为不可信数据过滤/拒绝；日志和 Provider 不收到秘密 |
| MEM-07 | 过期或当前文件 hash 改变 | 标 stale/排除并提示重新核对，不当作当前事实 |
| MEM-08 | Run 终态后的提取 | 只从持久结果和证据建候选，失败/取消/unknown 保留其真实状态 |
| MEM-09 | 用户接受候选 | 下一相似任务能在预算内召回并展示来源，未接受前不可召回 |
| MEM-10 | feature flag 关闭 | Memory 搜索 SQL、Prompt source、额外模型调用均为零 |
| MEM-11 | 来源有效性在请求周期内变化 | 已组装候选的旧 digest 不被接受，未开始副作用不启动 |
| MEM-12 | DB migration/FTS 重建 | 可从主表重建索引，schema 失败不损坏既有业务数据 |

至少设计一组 Session 1 -> 新 Session 相似任务的对照。固定模型/profile、工作区版本、任务、权限、system/tool 前缀，启用与禁用各重复运行（初次先 3 次看方差，再按 budget 追加）；盲评记忆 usefulness/utilization。报告 Memory precision、任务成功/约束遵循、重复错误、token 与工具调用/耗时、召回延迟和 SQL/JSON/loop lag。样本过小标明“探索性”，不以一次成功开启默认自动注入。跨 Workspace 泄漏为零容忍安全门。

只有关键词/精确检索错误样本证明 FTS 不足，才提交语义检索实验。优先评估已有 LanceDB 代码索引是否可复用其物理能力，但 memory vector namespace/index 只能是可重建派生物；不允许同一记忆在 SQLite、Markdown 与向量库分别可写。没有稳定收益不接入。

## 11. 非目标

前两批不建设：完整 Memory Inspector 管理工作台、自动 active 写入、复杂 ADD/UPDATE/MERGE/知识图谱引擎、模型 confidence 传播、Redis/独立数据库、默认向量 Memory DB、自动从记忆生成 Skill、MCP 任意执行、所有 historical messages 的递归 lineage 核验、后台全局学习平台和单独持久 Working Memory 表。

## 12. 三层契约落地状态

阶段一已在 `devflow.memory.layers` 和 `devflow.memory.ports` 建立内部只读契约：

- `WorkingMemoryProjection` 是按 Run 和模型调用重建的不可变投影，不创建新的持久状态表。
- `ShortTermMemorySnapshot` 只描述 Session 消息、事件、摘要和 checkpoint 引用，不能把摘要或历史直接写入长期记忆。
- `LongTermMemoryReference` 描述已通过长期记忆边界筛选的结果，携带 scope、revision、validity、来源 hash 和选择原因。
- `WorkingMemoryProvider`、`ShortTermMemoryProvider`、`LongTermMemoryStore` 和 `LongTermMemoryRetriever` 只定义依赖方向，不改变现有 Provider、Graph State 或桌面协议。

当前实现仍由现有 `MemoryService`、`MemoryCandidateService` 和 `MemoryContextSource` 提供长期记忆行为。阶段三已为工作区经验提供长期检索端口实现。LanceDB 只在固定评测证明 FTS 不足后作为可重建的向量 adapter 接入，默认保持关闭，SQLite 继续是唯一事实权威。

### 阶段二的短期只读快照

`ShortTermMemoryAssembler.snapshot` 在同一个业务库只读事务中核验 Workspace 授权、Session 归属和 Run 输入游标。默认取最近 50 条消息、32 个 Run 事件，上限分别是 100 和 64。指定消息游标后按序向后分页。快照显式列出 partial 引用，排除 draft 和 superseded。覆盖范围表示首尾消息序号，序号间允许有空缺。

Session 页随会话增长，可以包含后续 Run 的消息。模型历史仍由 `run_inputs` 和 `run_source_messages` 冻结。不得直接把动态页送入模型。快照哈希绑定所选消息、事件、输入游标和恢复引用，不能代替 SourceGuard。

`read_continuity` 仅使用当前执行轮次最新的 settled 图段，核验图身份、停止证据和 checkpoint ID，以位置文档 SHA-256 标记版本。仅当该图段存在采纳记录、输入版本一致且绑定及 Artifact 登记校验通过时才返回摘要与 manifest 引用。进入下一图段后不沿用旧引用。实际恢复仍由运行时读取 checkpoint 和 Artifact，重新核验来源、覆盖及有效性。快照尚未接入 Context 选择。

### 阶段二运行时接线

短期记忆的摘要引用已接入压缩恢复链路，但仍保持只读恢复职责。`devflow.memory.short_term_context` 提供三个纯校验入口。

- `historical_guard` 从正式结果选择生成绑定的历史 `SourceGuard`，并重新计算来源有效性摘要。
- `check_history` 校验摘要正文的格式、上下文摘要、完整来源 guard 和正式结果覆盖范围。
- `history_interval` 在当前正式结果消息分区中定位唯一连续区间，并拒绝重复、非连续、mandatory、工具调用、续接消息及多消息替换。

准备时构建历史来源绑定。替换和恢复时核验正文与原始消息区间。发送前加载时核对摘要正文、manifest、evaluation、消息位置和选择单元。不一致时阻止发送，保留原始消息、工具结果和 checkpoint。

本批没有把 Session 短期快照接入长期记忆召回，也没有新增持久化表。长期记忆仍由 SQLite、现有 revision/scope 生命周期和 SourceGuard 负责。LanceDB 仍是后续阶段的可重建派生索引，默认关闭。

### 阶段三的长期检索

`SQLiteLongTermMemoryRetriever` 实现 `LongTermMemoryRetriever`，只召回已接受且绑定文件的 Workspace 经验。独立精确查询直接比较 SQLite 标题或关键词，FTS 查询限定相同字段。两条路径与 Planner 共用 `WorkspaceExperienceSource.search` 和 `current`，最多选两条、合计 4 KiB。Planner 继续一次 FTS 查询并优先排列精确命中，保留原有带 Run 来源的 Context 表示。管理 API 的正文搜索保持独立。

`LongTermMemoryReference.source_hash` 使用 SourceGuard 的来源摘要。校验时按授权范围回读当前修订，核验终态证据、文件、规则、有效期和投影字段。选择原因用于解释检索方式，不授予权限。关闭自动召回时搜索和已选项验证均不访问数据库。显式重建是全库维护操作，返回重新索引的 active 修订数。向量入口暂时返回空结果。

可在新证据出现后另立工作包的内容：Workspace/Session 摘要生命周期、模型语义压缩、混合语义检索、历史候选批量审核、经验到 Skill 候选。每项须说明实际用户任务、当前失败、权威状态、隐私/版本边界、性能与收益门。

## 13. B 会话开始与交接清单

开始前：

- 读取本文、配套总计划、根架构文档及设计文档第 1-3、8-9 节；先盘点当前代码和 Schema。
- 检查 `git status`，登记本会话唯一写入文件和 migration/bootstrap/contract/UI owner。
- 先输出窄的 B1/B2 工作任务卡（具体文件、表字段/索引、接口、幂等键、故障语义、测试命令），获工作总负责人拆发后再执行。
- 在可实施范围内先建立跨 Workspace 和忘记后的反例，不先造空目录架构。

交接必须包含 commit SHA/脏文件、migration 实际编号、业务 DB 升级验证、FTS 一致性与重建、scope 权限测试、敏感信息/提示注入测试、准确命令与通过情况、跨会话效果评估数据、默认 flag 状态、未完成桌面/Provider 验收和剩余风险。
