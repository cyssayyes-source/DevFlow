# DevFlow

**基于 LangGraph 的本地 Coding Agent 工作台，探索复杂编程任务的规划、执行、评估与人工协作。**

Python · LangGraph · LangChain · SQLite · LanceDB · Tree-sitter · Electron · React · TypeScript

[项目动机](#为什么做-devflow) · [界面预览](#界面预览) · [系统架构](#系统架构) · [工程实践](#工程实践与踩坑) · [评测](#如何评测) · [本地运行](#本地运行)

## 为什么做 DevFlow

在使用 Codex 辅助开发时，我反复遇到两个问题：一是经常需要手动提醒 Agent 做 Reflection，重新检查实现是否满足要求、测试是否覆盖了关键边界；二是面对较大的任务，需要自己告诉codex拆分多个 Agent 的职责、协调依赖和共享文件，再检查各部分能否真正合流。

这让我开始思考：能否把规划、执行、检查和返修变成明确的工作流，让 Agent 的下一步由任务状态和执行证据共同决定？如果任务中途暂停、模型返回不完整、工具已经修改了文件，系统又该怎样继续？能不能直接预设好某些模式？

于是我开始构建 DevFlow，一边学习 Agent 开发，一边制作自己的 Coding Agent。项目围绕一个具体场景展开：**在已有代码仓库中理解需求、查找相关代码、提出修改、运行验证，并保留用户可以检查和干预的执行记录。**

## 界面预览

工作台组织工作区、会话和任务记录；运行中的交互包括问题回答、工具审批、暂停与引导。界面只展示后端发布的能力和事实，不能通过按钮或模型文本自行生成授权。

![DevFlow Electron 工作台](docs/assets/readme/workbench.png)

*Electron 安装态测试中的持久工作区与会话。任务执行入口按后端实际能力开放。*

<details>
<summary>查看任务记录与人工审批界面</summary>

![任务记录与预算](docs/assets/readme/run-records.png)

*任务记录将模型请求、token、执行时间、输入历史、工具调用和验证结果分别呈现。*

![工具审批界面](docs/assets/readme/tool-approval.png)

*审批绑定具体工具、参数和权限范围；用户批准的是本次调用。*

</details>

任务记录与审批截图使用固定契约测试数据，展示真实组件的交互状态，不代表真实模型完成代码修复的结果。截图来源及复现入口见[素材说明](docs/assets/readme/README.md)。

## 核心设计

| 关注点 | DevFlow 的实现方式 |
| --- | --- |
| 大任务如何拆解 | 外层 Plan-and-Execute 管理步骤依赖，步骤内部通过 ReAct 选择动作、调用工具和观察结果 |
| 如何检查 Agent 的结论 | planner、actor、evaluator、reporter 分工；模型提交候选结果，运行时核对来源、版本和证据后决定是否采纳 |
| 人如何参与执行 | 问题、审批、暂停和引导分别建模；回答问题不会自动解除暂停，继续执行也不等于批准工具 |
| 如何限制工具副作用 | 模型提案经过 schema、工具身份、权限和预留校验；文件修改记录前像、后像及逐文件执行结果 |
| 如何控制调用成本 | 每个逻辑 step 与实际 attempt 分开记录，预算先预留后结算；关闭 SDK 自动重试，由运行时统一决定是否再次派发 |
| 如何追溯与恢复 | 业务账本保存执行事实，LangGraph checkpoint 保存执行位置，ArtifactStore 保存不可变原件和展示投影 |

这里的多角色由一个受控运行时编排，工具调用按协议串行执行。多个开发会话协作建设本项目，与产品内部多个 Agent 并发修改工作区，是两件不同的事。

## 系统架构

采用模块化单体，按业务职责和副作用边界拆分；LangGraph 负责流程编排，运行时负责授权、预算、事实提交和最终状态。

```mermaid
flowchart TB
    UI["Electron / React 工作台"] --> IPC["受限 preload / 主进程"]
    IPC --> API["鉴权 HTTP / SSE"]
    API --> RT["运行时：调度、审批、预算、恢复与终结"]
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

虚线表示组件已实现、产品运行链路尚待接入的扩展。LanceDB 保存可重建的语义索引，不替代业务账本；Langfuse 接收执行观测，不参与授权或任务状态判定。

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
| LanceDB + ONNX + Tree-sitter | 离线向量检索与代码符号解析；实际引擎已验证，工具装配、模型下载和桌面开关仍待接入，默认不启用 |
| Electron + React + TypeScript | 承载本机目录选择、受限 IPC 与任务工作台；主进程持有连接，renderer 只消费受控能力 |
| HTTP + SSE | 命令回执与事件观察分离；断线后通过快照、游标和序号恢复，而不是猜测任务状态 |
| JSON Schema + 类型检查 | 固定模块、模型和工具的输入输出边界；结构校验之外继续核对身份、版本与事实 |
| OpenAI / DeepSeek 独立适配 | 统一上层调用契约，保留各自流结束、usage 和 continuation 的协议差异 |
| Langfuse | 通过独立投影和有界导出器观察模型、工具与等待；适配器已有验证，生产接线及迟到 usage 去重验收尚未完成 |

Windows 执行环境定位为 `controlled_local`：路径约束、受管进程和权限检查不等于容器沙箱，不能据此承诺运行任意不可信代码。

## 工程实践与踩坑

### 1. 幻觉控制需要执行层兜底

一次真实 DeepSeek 工具调用中，模型为可选的 `expected_hash` 编造了全零值。系统在实际读取前拒绝了这个提案；随后把提示改成“未知 hash 不填写”，相同工具协议才完成读取和续接。

这个案例影响了项目的设计：Prompt 用来改善提案质量，schema 和事实校验决定提案能否被执行。模型声称“已经修复”或“测试通过”，也不能直接转成业务成功。相关记录见[真实工具协议验证](docs/implementation/session-b-progress.md#round-14-live-generic-native-tool-protocol)。

### 2. Context 不能只按长度截断

工具调用与结果需要成组保留，供应商要求的 reasoning/continuation 是协议状态；当前约束、授权依据和关键证据也不能随意删掉。上下文构建先固定来源、版本和请求计量，再做确定性选择与裁剪；必保内容仍超限时明确拒绝请求。

历史片段还可能过期。SourceGuard 在模型请求和后续执行边界核对来源，避免把旧代码或旧用户要求作为当前修改依据。离线检索引擎已有实现，接入上下文组装和摘要记忆仍需独立验收，不能替代这些正确性约束。见[上下文实现](backend/src/devflow/context/builder.py)、[本地索引实现与验证](docs/implementation/tool-local-index-handoff.md)及[记忆设计](docs/design/11-memory-context-compaction.md)。

### 3. Tool Calling 稳定性不止是 JSON 能解析

结构合法不代表工具名在本次曝光列表中，也不代表参数绑定了正确版本。流式响应还可能在参数中途断开：即使收到 usage，也不能把半截结果当作完整调用执行。

项目将解析、结束证据、工具配对、不可变输入和原始续接分别校验。Provider 每次只发送一个请求，合法重试必须处置旧请求、重新准入并创建新 attempt，避免 SDK、图节点和业务层各自重试导致额外调用。见[模型适配](backend/src/devflow/infrastructure/models/README.md)。

### 4. 恢复位置不等于可以再执行一次

嵌套人工审批恢复时，子图可能已经消费回答，父级 ToolCycle 仍保留原 interrupt。如果简单从头 resume，可能重复消费决定或重做副作用。

这里需要核对原 task、namespace、checkpoint 与消费回执，再判断下一步是读取已保存结果、继续原位置，还是停下来处理不确定状态。文件和进程的实际结果由运行时账本核实，不能从图状态推断。见[审批历史核对](backend/src/devflow/agent/tool_interrupt_history.py)。

### 5. 前端刷新也可能造成重复执行

曾经复现过 renderer 重建后，同一条引导使用新的幂等键再次发出。修复后，由 main 持有原请求身份和未知结果，renderer 保留新草稿；用户明确重试时仍使用原请求，而不是重新生成一个命令。

这类问题说明，幂等不仅是后端数据库约束，还涉及请求身份在 IPC、重连和页面生命周期中的连续性。见[刷新与原请求保留](desktop/docs/session-c-command-reload.md)。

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

## 本地运行

环境：Windows x64、Python 3.12/3.13、[uv](https://docs.astral.sh/uv/)、Node.js 22.12+。

首次在仓库根目录执行：

```powershell
uv sync --locked --extra dev --extra agent
uv build --wheel
uv run --no-sync python -m contracts.check
cd desktop
npm ci
node scripts/stage-backend.mjs --download-dependencies
npm run dev:desktop
```

日常启动：在 `desktop/` 运行 `npm run dev:desktop`。修改后端源码、契约或 Python 依赖后，先退出 DevFlow，再执行 `node scripts/stage-backend.mjs --download-dependencies --replace`，随后重启。桌面使用 `.backend-runtime` 构建副本，不会热加载后端源码。

| 运行方式 | 在 `desktop/` 执行 | 范围 |
| --- | --- | --- |
| Electron 开发模式 | `npm run dev:desktop` | 启动真实桌面及本地后端，渲染端热更新 |
| 已构建桌面 | `npm run build:desktop`，再 `npm run start:desktop` | 使用构建产物，无 Vite 开发服务器 |
| 浏览器预览 | `npm run dev` | 仅前端预览，无 Electron IPC、本机工具或 Agent 后端 |
| Windows 应用目录 | `npm run package:win` | 输出到 `desktop/release/`，为未签名应用目录，不是安装器 |

**桌面可启动不等于完整 Agent 闭环已开放。** 已提交的默认入口支持工作区、会话与记录；显式只读 Agent 的配置、控制和重试有独立集成证据。“点击发送直接启动、审批选项位于输入框上方”的交互正在接入，现有安装产物不会随源码更新。历史原生确认窗口和审批截图不代表这一新交互已经交付。

完整准备步骤、重建规则、后端启动边界及故障排查见[项目启动指南](docs/getting-started.md)。后端回归入口为 `uv run --no-sync python -m devflow.check --all`；真实平台检查需在支持环境运行，收费模型验证单独显式执行。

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

接下来重点探索：将交付级 Reflection 接入最终答复前的检查与返修流程；完成会话内审批、直接发送与可配置最大循环次数的产品入口；接入 Langfuse 与已实现的 LanceDB / Tree-sitter 引擎；评估摘要记忆，并为更复杂的多 Agent 协作明确资源限制、所有权和冲突处理规则。这些路线不计作已交付能力，现有步骤 evaluator 也不等于交付级 Reflection 已全部完成。

## 最新更新

- 显式只读 Agent 新配置采用支持持久重试的受控图，提供暂停、继续、引导、回答、取消与审批控制；旧配置和原请求记录保留。
- 增加验证结果对当前文件与必需验证范围的适用性检查，避免把过期测试结果算作当前通过；正式任务验收接入仍待完成。
- 补充 LangChain 完整执行链验证，明确 LanceDB、Tree-sitter 与 Langfuse 的接入边界，并统一启动及后端重建说明。

详细变更与能力边界见[更新记录](docs/releases/release-notes.md)。

## 开源许可

[MIT License](LICENSE)
