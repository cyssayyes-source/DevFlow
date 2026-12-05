# DevFlow 系统架构与技术选型

版本：v0.4。日期：2026-12-05。状态：目标架构设计；后端与执行协议尚未实施。规则归属与整改记录见[规范索引](00-design-governance.md)。

## 1. 目标与范围

DevFlow 是单用户 Coding Agent 工作台。用户在工作区内提出任务，Agent 检索代码、提出并执行受控操作、运行测试，最终提供修改差异和执行依据。

已确认约束：Windows 优先、LangGraph 编排、自行实现执行策略、每个 Run 独立 checkpoint、Session 管理多轮对话。需要 Linux 时使用现有云服务器。其余具体库、字段和策略是本轮提出的设计建议，可在编码前调整。

执行边界已确认：Windows 首版采用 controlled_local；需要强制隔离时接云端 Linux isolated_container。完整客户端确定为 Electron + React + TypeScript，沿用现有 Vite 渲染端；Vue 3 方案由本轮评估替代，理由见第 5 节。现有 Electron 壳、受限 preload、目录选择和连接探针已接入；后端生命周期、Agent 执行链、安装包和签名发布仍待实现。

首版包括：OpenAI 与 DeepSeek 两家适配器、一个活跃桌面客户端、本地单后端进程、基础工具、审批、暂停/继续、结构化询问、运行中引导、持久化、取消、恢复和小规模评测。每 Run 固定一家供应商及一个模型，暂不建设多租户、分布式队列、多 Agent 协作、同仓多写者、通用插件市场或完整 IDE。

## 2. 可维护性原则

| 原则 | 落地约束 | 验证方式 |
| --- | --- | --- |
| 高内聚 | Run 状态、人工控制与交互、审批、执行账本、调度与恢复统一由 runtime 管理 | 一项状态变更能定位到一个用例入口 |
| 低耦合 | HTTP、LangGraph、数据库、系统进程和遥测通过明确契约连接 | 核心状态测试不启动 Electron、不访问模型 |
| 单一事实来源 | 文件、运行状态、图快照、派生索引有不同所有者 | 禁止前端、图节点和索引独立改写 Run 状态 |
| 按需扩展 | 只为模型、编排、工具执行、存储等实际替换点建立接口 | 增加工具无需修改 Run 状态机 |
| 小步演进 | 保留一个后端部署单元，优先纵向交付 | 每个阶段有独立可演示的任务闭环 |
| 契约稳定 | API 和事件显式版本化，数据库采用迁移，checkpoint 标记图版本 | 升级后旧运行可识别为兼容或需人工处理 |

接口表达具体能力，例如 `execute_tool`、`resume_graph`、`append_events`。不提前设计通用插件容器、万能 BaseService 或全项目共享的可变状态对象。

## 3. 总体结构

```mermaid
flowchart TB
    UI[Desktop Renderer]
    Desktop[Electron Main / Preload]
    API[FastAPI HTTP + SSE]
    Runtime[Runtime: Run / Human Interaction / Approval / Journal]
    Agent[LangGraph Adapter]
    Model[ModelGateway / Provider Adapter]
    Context[Context Builder]
    Gateway[Tool Gateway]
    Local[File / Search / Process / Git]
    Backend[ExecutionBackend: local / container]
    MCP[MCP Adapter]
    DB[(SQLite)]
    Trace[Telemetry / Langfuse]
    UI <--> Desktop
    Desktop <--> API
    API --> Runtime
    Runtime <--> Agent
    Agent --> Model
    Agent --> Context
    Agent --> Gateway
    Gateway --> Local
    Local --> Backend
    Gateway --> MCP
    Runtime <--> DB
    Agent <--> DB
    Runtime -.-> Trace
```

图中的两个 SQLite 连接分别代表业务仓储和框架 checkpointer，不意味着它们天然共享一个原子事务。跨边界恢复规则见[运行状态设计](02-runtime-state.md)。

### 3.1 模块职责

| 模块 | 拥有的职责 | 禁止承担的职责 |
| --- | --- | --- |
| desktop | 窗口、系统凭据、连接配置、后端生命周期、受限 IPC | 决定 Run 状态、直接执行模型工具 |
| api | 鉴权、请求校验、用例调用、响应和事件传输 | 在路由内实现 Agent 循环或直接改业务表 |
| workspaces | 工作区身份、根路径、后端归属与能力信息 | 会话历史或模型编排 |
| conversations | Session、用户消息、最终答复、摘要及来源 | 持有协程、子进程、图恢复句柄 |
| runtime | Run 生命周期、暂停控制、输入与问题、资源占用、预算、审批、工具账本、恢复、业务事件 | 绑定某家模型 SDK 或依赖 UI 组件 |
| agent | LangGraph 节点、图状态、checkpoint 适配、图版本 | 自行修改业务状态、绕过 Tool Gateway 执行命令 |
| tools | 工具定义、参数标准化、能力声明、具体执行适配器 | 自行批准权限或调度其他 Run |
| model adapters | 供应商协议、能力、usage 与错误规范化 | 自行重试、持有 Run 状态或执行模型返回的工具 |
| execution adapters | Windows/容器的文件与进程能力、监管、产物收集 | 批准权限、改变执行模式或绕过运行时账本 |
| context | 上下文装配、裁剪、检索、摘要和可重建索引 | 将历史片段视为当前文件内容 |
| integrations | MCP、Langfuse 等外部系统适配 | 成为业务事实来源 |

Tool Gateway 属于 runtime 的执行用例：调用 tools 完成参数标准化和执行，在 runtime 内统一判断权限、记录审批与调用结果。工具适配器返回类型化结果，不直接写业务表。

工具扩展通过版本化 Registry、固定目录/模型曝光、schema 和处理器分派接入，新增工具不修改 Agent 名称分支。Permission Manager 复用现有 runtime 策略/审批/准入职责；MCP、Hooks 与 Tracing 也沿同一链路，具体边界见 [13 工具框架](13-tool-harness.md)。

### 3.2 依赖方向

核心实体、状态转换和策略使用普通 Python 类型，不引用 FastAPI、Electron、LangGraph 或 Langfuse。应用用例依赖少量能力接口；外部适配器实现这些接口；启动入口负责组装实例。

LangGraph 只通过运行时传入的上下文和能力接口访问工具与上下文。RunManager 将框架输出转换为业务动作；LangGraph 内部事件、异常和 checkpoint 结构不直接成为前端协议。

模块通过用例和接口访问其他模块。业务 SQLite 事务由一个 Unit of Work 统一提交；业务模块仍在同一应用进程和业务数据库中，不引入模块间 HTTP 调用。框架 checkpoint 由独立适配器管理，不纳入这一原子事务。

RunManager 是用例入口和状态提交边界，不应发展成包含所有实现的大类。创建、手动控制、问题与输入、审批、取消、终结和恢复分别组织为内聚的用例；状态转换规则、权限策略、进程监管与仓储各自可独立测试，通过启动入口组装。

运行时分别组合 ToolGateway、ModelGateway、ApprovalService、RecoveryCoordinator、BudgetService 和 LifecycleService 等具体用例；命名代表职责边界，不要求每个名字都成为一个大型基类。工具和模型共用准入规则，但副作用恢复、计量和平台实现独立。新增执行后端实现能力契约即可，不能修改整个 Run 状态机；模型供应商适配也不改变审批或 UI 协议。

HITL 增加 RunControl 与 HumanInteraction 用例，复用 RunManager 的事务和调度能力。暂停是独立控制维度，问题与引导共享有序输入记录，权限审批保持独立；工具适配器不等待 UI 回调，模型适配器不自行注入消息。GraphAdapter 将领域控制映射到框架等待点或边界继续，具体协议见[人机协同](08-human-in-the-loop.md)。

建议目录形态如下，实际文件随实现创建：

```text
desktop/                       Electron main / preload / React renderer
backend/src/devflow/
  api/                         HTTP / SSE transport
  workspaces/                  Workspace metadata
  conversations/               Sessions / messages
  runtime/                     Domain / use cases / ports
  agent/                       LangGraph adapter
  tools/                       Definitions / executors
  context/                     Context / retrieval
  integrations/                MCP / Langfuse
  infrastructure/              SQLite / model providers / execution backends
  bootstrap.py                 Composition root
backend/migrations/            Business schema migrations
tests/                         Domain / contract / integration tests
evals/                         Reproducible task cases
docs/design/                   Design sources
```

只有存在真实分工的模块才进一步拆分 domain、application、adapters；不要求每个小模块复制完整分层目录。

## 4. 运行环境

### 4.1 Windows 原生基线

Electron、Python/FastAPI、目标代码和工具进程均在 Windows 运行。默认使用单个后端 worker；Run Manager 管理 asyncio 任务。不要依赖每个 HTTP 请求生命周期或 FastAPI BackgroundTasks 作为持久调度保证。

Electron 主进程通过启动握手获得后端端口和临时认证令牌。后端监听 loopback，验证令牌及适用的 Host/Origin 策略。renderer 关闭 Node 集成、开启 contextIsolation，通过受限 preload API 访问主进程。模型密钥通过系统凭据存储或启动环境注入，不进入图状态、SQLite 业务记录或日志。

启动、退出、备份与升级统一遵循[生命周期](07-reliability-lifecycle.md)；进程环境和凭据遵循[执行安全](06-sandbox-security.md)。本节只规定部署边界，不重复执行流程。

进程适配器需处理 Windows 路径、编码、命令参数和完整进程树退出；优先用受控 Job Object 等系统机制覆盖子进程。支持取消必须有实际退出证据，不能仅取消等待协程。阻塞解析、索引和同步文件操作移出事件循环。

SQLite 数据与 checkpoint 放在本机应用数据目录，和被 Agent 修改的目标仓库分离。启用外键、合适的 WAL/busy_timeout 配置，保持事务短小，不在数据库事务中等待模型、工具或人工审批。

### 4.2 需要 Linux 时的扩展方式

首选复用同一 Python 后端部署到现有云服务器，通过 SSH 隧道连接远端 loopback API。Windows 客户端保留相同 HTTP/SSE 契约；代码、Shell、SQLite 和 checkpoint 一起位于服务器。每个 Workspace 明确归属一个后端与文件系统。

isolated_container 在该远端后端创建受管工作副本，文件工具与 Shell 都对同一副本执行；任务进程无法访问业务库、管理 socket 或模型凭据。结果以验证过的候选补丁返回，经批准与版本检查再导入原工作区。容器配置、能力探测与限制见[沙箱设计](06-sandbox-security.md)。

这一方式避免把本地文件读取和远端命令执行混入同一工作区。首版不实现自动双向文件同步；远端仓库来源和修改取回方式需在增加远端能力时确定。远端断线只影响客户端连接，不自动取消服务器上的 Run。

资料依据：已只读查看 `D:\Desktop\Personal\AGENTS.md`，其中记录了云服务器 SSH 地址、端口、显式账号和本地身份文件使用方式。本轮未连接服务器；系统版本、资源、现有负载和可部署条件尚未核验。项目文档不复制私钥、口令或实际连接凭据，后续使用本地 SSH 别名配置。

## 5. 技术选型

| 组件 | 当前建议 | 取舍 |
| --- | --- | --- |
| Electron + React + TypeScript + Vite | 已确定 | 单一渲染端，复用现有工程；选型依据见下文 |
| Python + FastAPI + asyncio | 采用 | 便于 Agent 生态集成；需隔离阻塞操作并管理执行生命周期 |
| LangGraph | 采用 | 承担图和 checkpoint；业务状态、权限与副作用恢复自行实现 |
| LangChain | 按需 | 使用必要的模型适配器与消息类型，避免重复的编排抽象 |
| OpenAI / DeepSeek | 均支持 | 两个 provider adapter；每 Run 固定 profile 与 model_id，工具由 DevFlow 执行 |
| SQLite | 采用 | 足够支持单用户、少量并发；业务迁移和框架表分别管理 |
| Pydantic | API 与工具参数边界使用 | 参数验证不代替权限判断，也不代替业务状态约束 |
| rg + 文件读取 | 首版检索 | 建立低成本、可解释的精确检索基线 |
| Tree-sitter | 后续增强 | 先支持一种语言的符号提取；不承诺完整类型或调用图分析 |
| LanceDB | 对照评测后引入 | 派生语义索引，失效后可重建；不保存唯一业务事实 |
| MCP SDK | 后续接入 | 外部工具沿用统一 Gateway；不要求内部工具全部协议化 |
| Langfuse | 基础闭环后接入 | 上报脱敏、异步、可失败；运行正确性不依赖观测服务 |
| Windows Job Object / Linux rootless 容器 | 分阶段验证 | 前者负责监管而非沙箱；后者需组合文件、网络、资源及权限限制 |

两家供应商已确定，具体 model_id 保留配置；API profile、能力差异和官方依据集中在[模型协议](05-model-protocol.md#provider-profiles)。嵌入模型后置。桌面打包、Windows 监管和 LangGraph 恢复适配须原型验证后锁定兼容版本，不将“最新版”当依赖约束。

<a id="client-decision"></a>

### 5.1 完整客户端选型依据

决策：Electron + React + TypeScript，开发构建沿用 Vite。用户无 React/Vue 熟悉度偏好并已确认该结论。目标是高密度代码工作台：对话流、任务/审批、Diff、日志和多会话状态，不是完整 IDE。

| 评价维度 | React + TypeScript | Vue 3 + TypeScript | 本项目结论 |
| --- | --- | --- | --- |
| Electron 集成 | 支持独立 renderer 与受限 preload | 同样支持 | 无决定性差异；安全边界在 Electron/IPC |
| 现有工程 | 已有 React、TS、Vite 启动预览及测试 | 需替换或并存后迁移 | React 减少现阶段构建和组件迁移，预览规模小，不能作为唯一理由 |
| 代码工作台组件 | 可接编辑器、Diff、虚拟列表等组件 | 同样可集成这些能力 | React 的组合方式与当前 TS 工程一致；不声称 Vue 无法实现 |
| 状态与恢复 | 可用独立 reducer/store 消费 DTO 和事件 | 同样可用独立 store | 正确性取决于权威状态、版本和契约，不取决于框架 |
| 维护风险 | 需控制 effect 订阅、闭包和资源清理 | 需控制响应式副作用与深层依赖 | 单一风格、类型检查和生命周期测试比框架名称更重要 |
| 性能 | 取决于渲染粒度、批次和日志虚拟化 | 同样需要这些策略 | 未做基准，不声称 React 更快、更轻或天然更可靠 |

采用 React 是基于现有工程连续性、所需组件的可接入性和无偏好条件下较低的迁移成本。若团队未来主要维护 Vue 或原型证实关键组件不适配，应通过新的决策记录复评；不同时维护两套业务客户端。

Electron 延续已选桌面方案，负责系统凭据、进程启动与受限 IPC；Python 后端仍独立运行。相对更轻量的 WebView 容器，其代价是安装体积和内存，需要实测冷启动、打包及退出；首版没有触发更换桌面壳的约束，不增加另一语言工具链。

### 5.2 前端维护边界

- 业务视图按 sessions、run、interactions、changes 划分；组件通过类型化用例和数据投影工作，不直接拼接模型或 Shell 请求。
- 一个 Run 投影层按 seq/version 合并 HTTP 快照与 SSE；不得在多个组件各自实现状态机。输入草稿、折叠和选中项是本地 UI 状态，独立于服务端事实。
- 订阅、连接和事件归并集中在 transport 层；React effect 只建立/清理订阅。重复挂载不得重复提交运行命令，命令由显式事件处理触发并带幂等键。
- 编辑器/Diff 等第三方组件通过薄适配层接入，避免其私有类型进入公共 DTO。流式文本批量更新，长日志采用有界缓存与虚拟化，验证大输出和重连行为。
- 安全边界包括关闭 renderer Node 集成、受限 preload、IPC 参数验证、CSP 与不可信 Markdown/链接处理；不因代码显示组件支持 HTML 就允许任意脚本或任意系统 URL。供应商配置提案不构成读取凭据的授权，可信绑定及连接探针遵循 [06 凭据边界](06-sandbox-security.md#credential-binding)。

具体 UI 组件库、路由和本地状态库在纵向原型中按实际需求选择，不为选型表提前增加所有依赖。客户端验收要覆盖重复挂载、取消订阅、离线重连、旧响应、HITL 待办与大日志，而非只验证启动动画。

## 6. 工具、上下文与记忆

首版工具覆盖列文件、按行读文件、文本搜索、补丁修改、进程执行和 Git 状态/差异。工具数量随真实能力确定，不以凑齐 12 项为目标。新增工具只需定义参数、能力、结果、执行器和恢复类别，并注册到 Gateway。

工具准入、逐文件修改和实际执行边界分别由[状态机](02-runtime-state.md#execution-admission)、[文件协议](04-tool-file-protocol.md)及[安全协议](06-sandbox-security.md)定义。Git 查询是否可自动执行必须通过专用观察 profile，不能按名称假设只读。

记忆分层、作用域与失效、精确检索、上下文组装、token 容量和压缩发布统一由[记忆、上下文与压缩规则](11-memory-context-compaction.md)定义。context 构建派生表示，conversations 拥有消息和会话摘要，runtime 拥有执行事实与条件发布；历史片段和索引命中不能作为当前文件内容。

Session 的跨 Run 来源仍遵循[消息契约](03-data-api-contracts.md#message-provenance)，工具消息组与供应商续接仍由模型协议约束。首版先实现 Run 工作记忆与 Session 历史表示；Workspace 长期记忆自动写入和跨项目记忆后置。

## 7. 实施与验收顺序

| 阶段 | 交付内容 | 验收证据 |
| --- | --- | --- |
| 0. 风险原型 | Windows 监管、LangGraph 继续路径、两家模型的工具/续接/计量、React/Electron + Python 打包 | 形成版本化证据；具体待验证清单见 00 |
| 1. 有界的最小闭环 | 薄界面、业务库/checkpoint、检索、审批、暂停/继续、单阻塞问题、有序引导、逐文件补丁、预算、取消、Diff 和验证 | 10 个任务及基础故障注入，覆盖人工控制竞态；从第一版即有统一状态和账本 |
| 2. 完整恢复与生命周期 | 存储故障、人工处置、备份恢复、升级、事件重连 | 未知副作用不重放、取消不受旧图阻断、产物备份完整 |
| 3. 扩展与隔离 | MCP、Langfuse、按需部署 Linux 容器后端 | 隔离与凭据验证通过、不降级执行、观测失败不影响运行 |
| 4. 检索与评测增强 | 结构索引、按需语义检索、扩充到 50 组 | 与精确检索基线做同模型同预算对照，报告成本与成功率 |

每个评测用例固定仓库提交、依赖、模型配置、工具权限、时间与 token 上限；使用独立验收测试，并检测原有测试回归。修复类和开发类分别报告结果。50 个用例用于版本比较，不支撑广泛性能承诺。

## 8. 决策记录

| 编号 | 决策 | 状态与依据 |
| --- | --- | --- |
| D-001 | 模块化单体，按能力接口隔离外部依赖 | 本轮建议；降低单人项目维护与部署成本 |
| D-002 | Windows 原生优先，需要 Linux 时使用已有服务器 | 用户确认 |
| D-003 | Session 管对话，每个 Run 独立 checkpoint 链 | 用户确认；具体映射见状态文档 |
| D-004 | 单后端 worker、同工作区单执行占用 | 本轮建议；降低状态竞争和代码修改交错 |
| D-005 | 业务运行状态和框架 checkpoint 分别拥有、显式协调 | 本轮建议；避免将图快照误作外部副作用完成证明 |
| D-006 | 先精确检索，再用对照评测决定语义索引投入 | 本轮建议 |
| D-007 | controlled_local 首版，isolated_container 按需扩展 | 用户确认；所需隔离不可用时拒绝 |
| D-008 | 执行、文件、模型、健康分别拥有协议，准入与状态统一提交 | v0.2 细化；避免适配器各自补业务策略 |
| D-009 | 首版退出显式停止，无后台常驻；持久化和取消进入首个闭环 | 按本轮补齐要求采纳上轮建议 |
| D-010 | 暂停到当前完整操作的安全边界；继续仅解除手动暂停 | 用户已分别确认两项语义；generation 防止迟到控制覆盖新意图 |
| D-011 | 引导在下一安全边界优先应用并重评剩余计划 | 用户确认；有序持久输入、不自动批准、不撤销已有副作用 |
| D-012 | 首版提问阻塞当前 Run，问题与审批分离；暂停独立于生命周期 | 用户确认阻塞式提问；每 Run 一个阻塞等待，复用唯一等待意图协议 |
| D-013 | Electron + React + TypeScript + Vite；替代早期 Vue 3 方案 | accepted，用户确认；取舍见第 5.1 节，集成验证 pending |
| D-014 | 支持 OpenAI 与 DeepSeek，每 Run 固定 provider/model/profile | accepted，用户确认；型号保留配置，适配验证 pending |
| D-015 | 单一规则归属，消费文档仅维护映射与链接 | accepted，用户确认；治理和整改追踪见 00 |

具体实体、状态和恢复行为以[运行状态设计](02-runtime-state.md)为准；数据持久化和对外接口以[数据与 API 契约](03-data-api-contracts.md)为准。

## 9. 评审与验证入口

评审问题、修订位置、验收要求及尚未验证的假设集中维护在[规范索引与整改追踪](00-design-governance.md)，本篇不复制另一份问题清单。设计定版、机器契约冻结和实际运行验证是不同状态，不能互相替代。
