# DevFlow

**基于 LangGraph 的本地 Coding Agent 工作台，探索复杂编程任务的规划、执行、评估与人工协作。**

Python · LangGraph · LangChain · SQLite · LanceDB · Tree-sitter · Electron · React · TypeScript

[项目动机](#为什么做-devflow) · [界面预览](#界面预览) · [系统架构](#系统架构) · [项目结构](#项目结构) · [Skill 接入设计](#skill-接入设计) · [工程实践](#工程实践与踩坑) · [评测](#如何评测) · [本地运行](#本地运行)

## 为什么做 DevFlow

在使用 Codex 辅助开发时，我反复遇到两个问题：一是经常需要手动提醒 Agent 做 Reflection，重新检查实现是否满足要求、测试是否覆盖了关键边界；二是面对较大的任务，需要自己告诉codex拆分多个 Agent 的职责、协调依赖和共享文件，再检查各部分能否真正合流。

这让我开始思考：能否把规划、执行、检查和返修变成明确的工作流，让 Agent 的下一步由任务状态和执行证据共同决定？如果任务中途暂停、模型返回不完整、工具已经修改了文件，系统又该怎样继续？能不能直接预设好某些模式？

于是我开始构建 DevFlow，一边学习 Agent 开发，一边制作自己的 Coding Agent。项目围绕一个具体场景展开：**在已有代码仓库中理解需求、查找相关代码、提出修改、运行验证，并保留用户可以检查和干预的执行记录。**

## 界面预览

工作台以连续对话组织任务：发送后立即显示用户消息，正式答复支持 Markdown 和代码高亮；内部过程可折叠，执行、变更和诊断放在默认关闭的右侧详情栏。问题与工具审批位于输入框上方，运行中可暂停、补充要求或取消。实时 LangGraph 节点流转与历史回放仍待实现。

![DevFlow Electron 工作台](docs/assets/readme/workbench.png)

*Electron 安装态测试中的持久工作区与会话。任务执行入口按后端实际能力开放。*

<details>
<summary>查看任务记录与人工审批界面</summary>

![任务记录与预算](docs/assets/readme/run-records.png)

*历史预算模式的任务记录截图；当前逻辑轮次模式分别展示轮次上限与实际请求、token、执行时间等记录，不套用旧累计预算。*

![工具审批界面](docs/assets/readme/tool-approval.png)

*审批绑定具体工具、参数和权限范围；用户批准的是本次调用。*

</details>

任务记录与审批截图使用固定契约测试数据，展示真实组件的历史交互状态，不代表最新布局或真实模型完成代码修复的结果。源码 Electron 已验证发送、暂停、继续、引导、取消和重启观察；安装版完整任务验收仍未通过。截图来源及复现入口见[素材说明](docs/assets/readme/README.md)。

## 核心设计

| 关注点 | DevFlow 的实现方式 |
| --- | --- |
| 大任务如何拆解 | 外层 Plan-and-Execute 管理步骤依赖，步骤内部通过 ReAct 选择动作、调用工具和观察结果 |
| 如何检查 Agent 的结论 | planner、actor、evaluator、reporter 分工；模型提交候选结果，运行时核对来源、版本和证据后决定是否采纳 |
| 人如何参与执行 | 问题、审批、暂停和引导分别建模；回答问题不会自动解除暂停，继续执行也不等于批准工具 |
| 如何限制工具副作用 | 模型提案经过 schema、工具身份、权限和预留校验；文件修改记录前像、后像及逐文件执行结果 |
| 如何约束循环与计量 | 新任务显式设置最大逻辑轮次，同一 step 的失败重试不重复占轮次；请求与 token 按实际 attempt 记账，保留单次技术限制，关闭 SDK 自动重试 |
| 如何追溯与恢复 | 业务账本保存执行事实，LangGraph checkpoint 保存执行位置，ArtifactStore 保存不可变原件和展示投影 |
| 如何管理上下文与经验 | 服务端自动冻结同会话历史，按角色投影当前 Run 状态；长期记忆使用业务 SQLite / FTS5，候选需用户确认，召回受作用域与来源校验约束 |

这里的多角色由一个受控运行时编排，工具调用按协议串行执行。多个开发会话协作建设本项目，与产品内部多个 Agent 并发修改工作区，是两件不同的事。

## 系统架构

后端采用模块化单体。应用层定义任务准入、计量、结算与恢复规则，运行时负责调度和事务顺序。Agent 层用 LangGraph 编排任务，基础设施层负责数据库、模型和工作区访问。启动入口把这些模块组装起来。

[后端迁移记录](docs/architecture-migration.md)列出了各模块的职责、兼容入口和[第七批验收结果](docs/architecture/backend-migration-plan.md#第-7-批整体验收与交接)。Windows 和 Ubuntu 的 Python 3.12、3.13 均通过冒烟测试和构建。四组环境的同一版本全量回归、Ubuntu 原生类型检查与计时测试仍待验收。

```mermaid
flowchart TB
    UI["Electron / React 工作台"] --> IPC["受限 preload / 主进程"]
    IPC --> API["鉴权 HTTP / SSE"]
    API --> RT["运行时调度与事务协调"]
    RT --> APP["应用层准入、计量、结算与恢复规则"]
    RT --> GRAPH["自定义 LangGraph：规划、执行、评估"]
    GRAPH -->|调用注入的用例端口| RT
    RT --> MG["ModelGateway"]
    RT --> TG["ToolGateway"]
    MG --> PROVIDER["OpenAI Responses / DeepSeek 适配器"]
    TG --> TOOLS["Registry / Executor / Windows 工具"]
    TOOLS --> WS["受控工作区与进程"]
    TOOLS -.-> INDEX["可选本地索引：ONNX / LanceDB / Tree-sitter"]
    RT --> DB[("业务 SQLite")]
    RT --> ART[("ArtifactStore")]
    GRAPH --> CP[("Checkpoint SQLite")]
    RT -.-> OBS["Langfuse 观测适配器"]
```

虚线表示按配置启用的扩展。LanceDB 是本地语义索引的向量存储，ONNX Runtime 执行本地嵌入，Tree-sitter 提供代码符号索引；引擎有真实数据集和生命周期测试。语义搜索目前默认关闭，完整接入常规 Gateway 和发布验收仍未完成。索引可重建，不替代业务账本；模型准备、工作区扫描和建索引均需显式操作。Langfuse 缺少显式绑定时关闭，不参与授权或任务状态判定；兼容改动已保存为源码提交，当前发布候选的远端验收仍待完成。

两个关键边界：

- **模型决策与执行权限分开。** 模型可以建议动作，真正的文件读取、修改、命令执行仍需经过 Gateway；工具描述、模型自评和仓库文本不能提升权限。
- **图位置与业务事实分开。** checkpoint 能说明执行停在哪里，不能单独证明文件是否写入、请求是否收费或进程是否停止。恢复需要核对两者，未知副作用不能盲目重放。

LangGraph 的状态、节点、子图、暂停与恢复由项目自行控制。LangChain 组件按需在适配器内部复用，公共端口使用普通 Python 类型，不把业务协议绑定到某个高层 Agent 框架。

### 技术选择

| 技术 | 用途与取舍 |
| --- | --- |
| Python + LangGraph | 表达有回路的执行流程、嵌套子图和持久等待，同时保留对每次模型/工具调用边界的控制 |
| LangChain | 在模型适配器内复用 ChatOpenAI / ChatDeepSeek、消息与工具 schema 转换；图编排、重试决策和执行权限仍由 DevFlow 控制 |
| SQLite + 不可变 artifacts | 本地部署简单；用事务保存业务事实，较大原件独立存储，并通过引用和 hash 核对 |
| LanceDB + ONNX + Tree-sitter | LanceDB 0.42.1 存储本地向量索引，ONNX Runtime 运行本地嵌入，Tree-sitter 解析代码符号；引擎及离线生命周期已有真实运行测试，语义搜索工具的常规 Gateway 接入仍待验收 |
| Electron + React + TypeScript | 承载本机目录选择、受限 IPC 与任务工作台；主进程持有连接，renderer 只消费受控能力 |
| HTTP + SSE | 命令回执与事件观察分离；断线后通过快照、游标和序号恢复，而不是猜测任务状态 |
| JSON Schema + 类型检查 | 固定模块、模型和工具的输入输出边界；结构校验之外继续核对身份、版本与事实 |
| OpenAI / DeepSeek 独立适配 | 统一上层调用契约，保留各自流结束、usage 和 continuation 的协议差异 |
| Langfuse | 通过独立投影和有界导出器观察模型、工具与等待；启动接线与 SDK/worker 兼容代码已提交，历史固定目标的对账记录不替代当前候选的远端验收 |

Windows 执行环境定位为 `controlled_local`：路径约束、受管进程和权限检查不等于容器沙箱，不能据此承诺运行任意不可信代码。

### 上下文与跨会话记忆

**0.2.0 默认开启自动压缩。** 达到上下文预算的 80% 后评估压缩收益，保留最近四轮，目标为 60%。模型摘要可能产生额外用量，调用前会为后续任务预留额度。已采纳的摘要仅在同一会话和匹配的模型配置下复用。详见[压缩策略与实测](docs/implementation/context-optimization-proposal.md)。

新任务由后端自动选择同一会话中符合来源规则的用户消息和正式答复，并冻结顺序、版本及内容摘要；页面分页和之后出现的消息不会改变已创建 Run 的输入。当前任务状态按角色生成只读 Working Memory，大型工具结果保留完整 Artifact 原件，以有界投影进入模型请求。

长期记忆复用业务 SQLite，FTS5 是可重建检索索引，LanceDB 继续承担代码向量索引。记忆支持显式保存、修订、停用、遗忘和作用域隔离；桌面可对已完成任务提出经验，查看来源和冲突后确认。当前经验正文属于用户陈述，不等同于系统验证的事实。自动召回默认关闭，显式启用后，仅将匹配当前工作区与适用文件的经验作为参考材料交给 Planner。

实现和验收范围见[上下文交付](docs/implementation/context-a1-delivery.md)与[记忆合流记录](docs/implementation/memory-integration-delivery.md)。Skill 来源注册和按需读取已接入后端，桌面安装版与完整图可视化仍待验收。

## 工程实践与踩坑

### 1. 幻觉控制需要执行层兜底

一次真实 DeepSeek 工具调用中，模型为可选的 `expected_hash` 编造了全零值。系统在实际读取前拒绝了这个提案；随后把提示改成“未知 hash 不填写”，相同工具协议才完成读取和续接。

这个案例影响了项目的设计：Prompt 用来改善提案质量，schema 和事实校验决定提案能否被执行。模型声称“已经修复”或“测试通过”，也不能直接转成业务成功。相关记录见[真实工具协议验证](docs/implementation/session-b-progress.md#round-14-live-generic-native-tool-protocol)。

### 2. Context 不能只按长度截断

工具调用与结果需要成组保留，供应商要求的 reasoning/continuation 是协议状态；当前约束、授权依据和关键证据也不能随意删掉。上下文构建先固定来源、版本和请求计量，再做确定性选择与裁剪；必保内容仍超限时明确拒绝请求。

历史片段还可能过期。SourceGuard 在模型请求和后续执行边界核对来源，避免把旧代码或旧用户要求作为当前修改依据。压缩后的替换、后继请求采纳与重试，以及无收益摘要回退到原输入，已有实际图、双数据库和受控模型传输验证；新版双分支的生产 Owner/RunDriver 合流、自动选择和桌面启用仍未完成。离线检索和摘要都不能替代来源校验。见[上下文实现](backend/src/devflow/context/builder.py)、[剩余验收边界](docs/implementation/session-b-remaining-acceptance.md)及[记忆设计](docs/design/11-memory-context-compaction.md)。

### 3. Tool Calling 稳定性不止是 JSON 能解析

结构合法不代表工具名在本次曝光列表中，也不代表参数绑定了正确版本。流式响应还可能在参数中途断开：即使收到 usage，也不能把半截结果当作完整调用执行。

项目将解析、结束证据、工具配对、不可变输入和原始续接分别校验。Provider 每次只发送一个请求，合法重试必须处置旧请求、重新准入并创建新 attempt，避免 SDK、图节点和业务层各自重试导致额外调用。见[模型适配](backend/src/devflow/infrastructure/models/README.md)。

### 4. 恢复位置不等于可以再执行一次

嵌套人工审批恢复时，子图可能已经消费回答，父级 ToolCycle 仍保留原 interrupt。如果简单从头 resume，可能重复消费决定或重做副作用。

这里需要核对原 task、namespace、checkpoint 与消费回执，再判断下一步是读取已保存结果、继续原位置，还是停下来处理不确定状态。文件和进程的实际结果由运行时账本核实，不能从图状态推断。见[审批历史核对](backend/src/devflow/agent/tool_interrupt_history.py)。

### 5. 前端刷新也可能造成重复执行

曾经复现过 renderer 重建后，同一条引导使用新的幂等键再次发出。修复后，由 main 持有原请求身份和未知结果，renderer 保留新草稿；用户明确重试时仍使用原请求，而不是重新生成一个命令。

这类问题说明，幂等不仅是后端数据库约束，还涉及请求身份在 IPC、重连和页面生命周期中的连续性。见[刷新与原请求保留](desktop/docs/session-c-command-reload.md)。

### 6. 调试信息多，不等于用户知道发生了什么

一次“你是什么模型”的提问没有产生模型请求，却在界面留下大量运行字段。核查发现，已安装后端的参数接口不兼容使任务在输入确认阶段失败；用量更新并不代表模型在思考。相关修复已提交，对话区也已改为只呈现用户消息和正式答复，内部过程与诊断按需展开。实时节点图将以实际执行事件为依据，不通过计数或角色名称猜测。见[原请求诊断](docs/implementation/conversation-latency-evidence.md)和[对话改造记录](docs/implementation/conversation-first-stage.md)。

## 如何评测

评测区分“业务任务完成”和“系统按预期停止或拒绝”。取消成功、容量超限被拒绝，都不计入代码修复成功率；模型自评与进程退出码也不单独作为验收结论。

| 评测层次 | 核对内容 |
| --- | --- |
| 契约与协议回归 | 严格解析、工具身份、输入绑定、流中断、usage 缺失、续接与合法重试 |
| 故障与控制测试 | 审批竞态、暂停后回答、取消时进程停止、写后崩溃、断线与恢复重入 |
| 任务评测 | 修复结果的独立测试、允许修改范围、用户已有改动保留、终态及请求/token/费用 |

已有真实协议探针记录如下，使用 DeepSeek `deepseek-flash` 与本机只读工具：

| 场景 | 实际模型请求 | 输入 / 输出 token | 观察结果 |
| --- | ---: | ---: | --- |
| 关闭 thinking | 2 | 999 / 95 | 完成原生读取与续接，返回预期标记 |
| 开启 thinking，原提示 | 1 | 430 / 380 | 编造可选 hash，执行前拒绝，未读取工具 |
| 开启 thinking，明确省略未知 hash | 2 | 1174 / 183 | 完成原生读取与续接，返回预期标记 |

合计 **5 次请求、3,261 token**，包含失败提案，货币费用未知。这组数据只验证工具协议，不是复杂代码修复任务成功率。

任务级验收设计为 **10 个场景 × 2 家 Provider × 3 轮**，覆盖普通修复、多文件修复、脏工作区、澄清、拒绝后重规划、暂停、引导、取消、崩溃恢复与容量拒绝。完整矩阵尚无可发布的成功率；场景、独立断言与统计规则见[评测方案](docs/implementation/three-session-plan.md#102-g3-用例及预期结果)。

本地语义检索另有固定 **7 文件、16 个中英文查询**的定位评测：Hit@5 为 **68.75%**，中文 Hit@1 为 **12.5%**。漏召回目标都存在于索引中，当前主要暴露排序与片段表达问题；这不是代码修复成功率，也不代表大仓库检索质量。数据与限制见[索引评测记录](docs/implementation/session-b-index-consumption.md)。

单文件 Python 修复的源码 Electron 离线场景覆盖真实读取、补丁审批、项目解释器测试及正式结果。测试通过时报告修复成功；必需测试失败时 Run 以失败终态结束，正式说明测试失败且保留已批准补丁。模型响应使用固定离线序列，启动采用诊断观察窗口。受限 DeepSeek 实测未收到有效 HTTP 响应；安装版和真实模型修复效果仍待验。见[修复闭环记录](docs/implementation/delivery-r2.md)。

记忆召回已有一个固定任务、DeepSeek 开关各三次的跨 Session 对照；样本不足以推导通用成功率，自动召回保持默认关闭。12 月 14 日的观测重连离线场景通过；安装态场景仍在进入观测前触发启动超时。当前进展、已提交范围和在制边界见[本次进展核查](docs/implementation/2026-12-14-progress.md)。

## 本地运行

环境：Windows x64、Python 3.12/3.13、[uv](https://docs.astral.sh/uv/)、Node.js 22.12+。

首次在仓库根目录执行：

```powershell
uv sync --locked --extra dev --extra agent --extra index --extra telemetry
uv build --wheel
cd desktop
npm ci
node scripts/stage-backend.mjs --download-dependencies
npm run dev:desktop
```

`--extra index` 安装 LanceDB、ONNX Runtime 和 Tree-sitter；`--extra telemetry` 安装可选 Langfuse SDK。启动不会下载嵌入模型、扫描仓库或自动构建索引。语义检索当前默认关闭，须等产品 Gateway 接入验收后才作为普通任务能力开放。

日常启动：在 `desktop/` 运行 `npm run dev:desktop`。修改后端源码、契约或 Python 依赖后，先退出 DevFlow，再执行 `node scripts/stage-backend.mjs --download-dependencies --replace`，随后重启。桌面使用 `.backend-runtime` 构建副本，不会热加载后端源码。

| 运行方式 | 在 `desktop/` 执行 | 范围 |
| --- | --- | --- |
| Electron 开发模式 | `npm run dev:desktop` | 启动真实桌面及本地后端，渲染端热更新 |
| 已构建桌面 | `npm run build:desktop`，再 `npm run start:desktop` | 使用构建产物，无 Vite 开发服务器 |
| 浏览器预览 | `npm run dev` | 仅前端预览，无 Electron IPC、本机工具或 Agent 后端 |
| Windows 应用目录 | `npm run package:win` | 输出到 `desktop/release/`，为未签名应用目录，不是安装器 |

启动后，在设置中保存供应商与 API Key，添加或获取模型；创建工作区与会话，在输入框下选择模型并填写最大推理轮次，然后发送。当前任务生成支持 **OpenAI 和 DeepSeek**；其他供应商设置及连接探针不代表对应生成适配器已接通。问题与审批位于输入框上方，未知发送结果只查询原请求，不自动创建另一任务。

历史由服务端自动管理，无需勾选消息。需要试用工作区经验召回时，在启动桌面的 PowerShell 中先设置 `$env:DEVFLOW_MEMORY_RECALL = '1'`，再正常启动；省略该变量则不读取长期记忆。当前工作区的召回开关仍可进一步禁用它，已有记忆不会因此删除。

**桌面默认使用 `compaction_agent` 和 `desktop-profiles.v4`。** 无需环境变量。旧版配置和授权保持独立，升级后如未显示可用模型，请在设置中为新版注册模型配置。文件写入和进程执行仍需对应审批。

完整准备步骤、重建规则、后端启动边界及故障排查见[项目启动指南](docs/getting-started.md)。日常后端改动优先使用 `uv run --no-sync python -m devflow.check --smoke`，分层边界检查使用 `--quick`，发布或大范围迁移再运行 `--all`。真实平台检查需在支持环境运行，收费模型验证单独显式执行。发布前应在目标提交的干净工作树运行 `uv run --no-sync python -m contracts.check` 和桌面契约检查；共享工作区中的局部通过记录不能替代同一候选的产品验收。

## 项目结构

以下列出主要源码与文档入口，省略依赖、缓存、构建产物和本机数据。注释说明各包的职责；具体能力是否通过产品验收，仍以对应实现与验收记录为准。

```text
DevFlow/
|-- backend/
|   |-- src/devflow/
|   |   |-- __main__.py           # 桌面后端启动参数、私有管道握手与退出
|   |   |-- bootstrap.py          # 数据库、适配器、运行时及 API 的依赖装配
|   |   |-- check.py              # 后端检查与回归测试入口
|   |   |-- api/                  # 本机鉴权、请求/响应、事件观察与用例入口
|   |   |-- workspaces/           # 工作区身份、路径及后端归属
|   |   |-- conversations/        # Session、消息、正式答复及来源关系
|   |   |-- application/          # 任务准入、模型与工具结算、工作区保护等业务规则
|   |   |-- runtime/              # Run 调度、模型与工具网关、事务协调及恢复
|   |   |-- agent/                # LangGraph 适配、人工等待与图恢复
|   |   |   |-- documents/        # 图文档编解码与版本兼容
|   |   |   |-- nodes/            # 角色与控制节点
|   |   |   `-- graphs/           # 图编译与执行入口
|   |   |-- skills/               # 本地 Skill 加载、来源注册与任务目录
|   |   |-- context/              # 上下文组装、容量计量、来源清单及压缩文档
|   |   |-- memory/               # 记忆修订、FTS 检索、候选审查及工作区经验来源
|   |   |-- tools/                # 工具注册/发现/分派、文件/进程/检索实现
|   |   |-- infrastructure/
|   |   |   |-- sqlite/           # 业务库连接、事务、迁移与持久化基础
|   |   |   |-- checkpoints/      # LangGraph checkpoint 存储适配
|   |   |   |-- artifacts/        # 原始证据与展示投影的受管存储
|   |   |   |-- models/           # OpenAI/DeepSeek 协议及 LangChain 适配
|   |   |   |-- execution/        # 本机命令、进程监督与执行证据
|   |   |   |-- workspace/        # 文件路径、内容读取和修改的底层适配
|   |   |   |-- credentials/      # 运行所需凭据的受控访问
|   |   |   `-- backups/          # 业务库、checkpoint 与 artifacts 的备份校验
|   |   `-- integrations/
|   |       |-- mcp/              # MCP 发现、调用及协议边界适配
|   |       `-- telemetry/        # Langfuse 投影、队列与可选导出
|   `-- migrations/              # 按序执行的业务 SQLite schema 迁移
|-- contracts/
|   |-- schemas/                 # 版本化 JSON Schema 和协议定义
|   |-- baselines/               # 已冻结契约的兼容性基线
|   |-- fixtures/                # 契约样例
|   `-- tests/                   # 契约校验与兼容性测试
|-- desktop/
|   |-- src/
|   |   |-- main/                # Electron 主进程、后端生命周期、HTTP/SSE 与请求身份
|   |   |-- preload/             # 向 renderer 暴露有限 IPC 能力
|   |   |-- renderer/            # React 对话、工作台、审批、详情栏与设置
|   |   `-- shared/              # 主进程与渲染端共用的类型和协议投影
|   |-- scripts/                 # 契约生成、私有后端打包、桌面启动与发布检查
|   `-- tests/                   # IPC、交互模型及浏览器组件回归
|-- tests/                       # 后端领域、工具、图、存储和集成测试
|-- docs/
|   |-- design/                  # 架构与协议职责规范
|   |-- implementation/          # 工作包、接入设计、交接与验收证据
|   |-- releases/                # 用户可见的变更记录
|   `-- getting-started.md       # 环境准备、启动与排错
|-- pyproject.toml               # Python 包、可选能力依赖和类型检查配置
`-- uv.lock                      # Python 依赖锁定
```

### 关键文件与调用关系

| 文件或包 | 具体职责 | 不承担的职责 |
| --- | --- | --- |
| [runtime/runs.py](backend/src/devflow/runtime/runs.py)、[run_creation_intents.py](backend/src/devflow/runtime/run_creation_intents.py) | 创建 Run、冻结输入来源并保留创建意图 | 不让 UI 分页决定模型历史 |
| [runtime/run_driver.py](backend/src/devflow/runtime/run_driver.py)、[execution_owner.py](backend/src/devflow/runtime/execution_owner.py) | 驱动已获准的执行段、管理执行所有权与收尾 | 不根据模型自述推断副作用成功 |
| [runtime/models.py](backend/src/devflow/runtime/models.py)、[tools.py](backend/src/devflow/runtime/tools.py) | 模型/工具调用的准备、准入、账本与结果提交 | 不在图节点里重复实现授权或重试 |
| [context/builder.py](backend/src/devflow/context/builder.py)、[builder_v2.py](backend/src/devflow/context/builder_v2.py) | 对已提供来源做确定性选择、完整消息组裁剪和 manifest 生成 | 不暗中读文件、执行命令或调用额外模型 |
| [context/working_memory.py](backend/src/devflow/context/working_memory.py)、[tool_result_projection.py](backend/src/devflow/context/tool_result_projection.py) | 按角色投影当前任务状态，并限制工具结果内联大小 | 不创建可独立编辑的任务状态或丢弃原始工具证据 |
| [memory/service.py](backend/src/devflow/memory/service.py)、[application/memory/candidates.py](backend/src/devflow/application/memory/candidates.py)、[context_source.py](backend/src/devflow/memory/context_source.py) | 记忆读写/修订/遗忘、候选审核及作用域内的经验召回 | 不自动把经验作为当前事实或提高工具权限 |
| [tools/registry.py](backend/src/devflow/tools/registry.py)、[executor.py](backend/src/devflow/tools/executor.py) | 解析固定工具身份、校验目录，并分派已预留调用 | 注册/发现不等于获得执行权限 |
| [tools/semantic_index.py](backend/src/devflow/tools/semantic_index.py)、[local_embeddings.py](backend/src/devflow/tools/local_embeddings.py)、[symbol_index.py](backend/src/devflow/tools/symbol_index.py) | LanceDB 向量索引、本地嵌入和代码符号检索实现 | 索引命中不证明当前文件内容，也不是长期记忆存储 |
| [PersistentWorkbench.tsx](desktop/src/renderer/features/workbench/PersistentWorkbench.tsx)、[ConversationTimeline.tsx](desktop/src/renderer/features/workbench/ConversationTimeline.tsx)、[ExecutionInspector.tsx](desktop/src/renderer/features/workbench/ExecutionInspector.tsx) | 组织会话、展示正式消息及按需展开执行详情 | 不自行维护后端 Run 权威状态 |
| [stage-backend.mjs](desktop/scripts/stage-backend.mjs)、[desktop.mjs](desktop/scripts/desktop.mjs) | 构建桌面专用后端副本并启动应用 | 修改 Python 源码不会自动热更新已打包后端 |

阅读一次任务的执行流程，可以从 [桌面主进程](desktop/src/main) 跟到 [API](backend/src/devflow/api) 和 [运行时](backend/src/devflow/runtime)，再对照[应用层规则](backend/src/devflow/application)查看模型与工具调用如何授权、计量和结算。

## Skill 接入设计

Skill 定位为包含 `SKILL.md`、参考资料及可选脚本的工作方法包。设计采用渐进加载：先向模型提供名称和适用场景，再按任务读取具体正文与必要资源；普通问答可直接回答，不必经过 Skill 选择阶段。

Skill 描述“如何完成任务”，Tool 提供“可以执行的动作”，Memory 提供“过去可参考的经验”。加载 Skill 不会扩大工具目录或获得审批；脚本和命令仍通过已有 Gateway 执行。LangGraph 节点、路由和状态继续由 DevFlow 控制，不引入另一个 Agent 执行框架。

后端已支持注册本地来源，并在任务开始时固定 Skill 目录。启用相应工具后，Agent 可以搜索目录、按需读取指定版本的内容。工具默认关闭。源码与 Windows 离线路径的验证范围见[接入记录](docs/implementation/2026-12-14-progress.md)，安装版仍待验收。

## 阅读代码

| 入口 | 建议关注的问题 |
| --- | --- |
| [agent](backend/src/devflow/agent/README.md) | 计划、ReAct、evaluator 与持久等待如何组成有界图 |
| [runtime](backend/src/devflow/runtime) | 模型提案如何变成获准执行，如何安全结束任务 |
| [context](backend/src/devflow/context) | 如何固定上下文来源、保留完整工具组并处理容量 |
| [models](backend/src/devflow/infrastructure/models/README.md) | 两家供应商如何共用契约又保留协议差异 |
| [tools](backend/src/devflow/tools) | 工具注册、参数校验、文件操作和受管进程如何分层 |
| [contracts](contracts/README.md) | 如何演进机器契约并保留旧版本可读性 |
| [desktop](desktop/src) | 请求身份、权限与状态如何穿过 main/preload/renderer |
| [设计文档索引](docs/design/00-design-governance.md) | 架构、状态机、HITL、恢复及上下文规范的完整说明 |

## 开发历程与路线

项目沿着几个工程问题逐步展开，具体改动保留在 Git 提交和对应设计、验证记录中：

1. **从交互到契约**：搭建工作台，定义工具、模型、事件和模块接口，让不同模块可以独立实现和核对。
2. **从模型调用到受控执行**：引入业务事务、调用身份、权限审批、预算和逐文件记录，明确一次提案如何成为一次真实操作。
3. **从单步执行到持久编排**：建立 Plan-and-Execute / ReAct、步骤评估和人工等待，处理重试、取消及图与账本的一致性。
4. **从演示到故障验证**：补充 Windows 进程监管、备份导出、原请求保留和可重复的协议/恢复测试。

当前已接通自动历史、角色工作状态投影、记忆候选审查和可选经验召回。源码 Electron 离线修复场景已区分测试成功和测试失败终态；观测 SSE 重连场景通过。安装态仍受原启动门阻塞，DeepSeek 修复任务未取得有效 Provider 响应，Diff/测试证据展示仍待补齐。项目规则、Workspace Snapshot 与 Skill 的桌面交付仍需独立验证。压缩生产双分支、实时执行时间线、LangGraph 图可视化、索引检索质量与远端观测验收保留各自门槛。交付级 Reflection 和更复杂的多 Agent 协作仍在路线中。

## 最新更新

### 2026-12-19

#### 优化

- 启动任务时复用工具目录的只读连接，减少重复打开数据库的开销。每次检查仍会读取最新的权限和配置。

#### 修复

- 选择取消任务并退出时，正在等待回答或审批的任务也会收到取消请求。
- 在准备阶段取消任务后，后端会核对已保存的终止凭证，避免已经完成清理的任务继续阻止退出。
- 修复部分 SQLite 3.45 环境初始化全文检索表时被拒绝的问题。

详细变更与能力边界见[更新记录](docs/releases/release-notes.md)。

## 开源许可

[MIT License](LICENSE)
