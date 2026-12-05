# DevFlow 三会话并行开发技术实施方案

日期：2026-12-05。状态：实施规划，尚未开始业务编码。

本方案以当前工作区的设计和实现为基准，覆盖 `docs/design/00` 至 `13`、图及工具 harness 参考代码、`contracts/` 和现有桌面接入点。规则仍由[设计规范索引](../design/00-design-governance.md)所列文档拥有；本文只规定工作分配、交付顺序和验证门槛，不另建状态机或权限规范。

## 1. 分工结论

采用以下三个开发会话，每个会话独占自己的实现目录。先并行完成风险原型和契约补齐，再按共同里程碑接入。

| 会话 | 负责范围 | 交付给其他会话的能力 |
| --- | --- | --- |
| A：运行时、持久化与 API | 业务状态、事务、调度、两类 Gateway、HITL、恢复、业务存储、artifact 存储、HTTP/SSE、组装入口 | 可调用的运行时端口、可靠的业务事实、统一客户端协议 |
| B：Agent、上下文与模型 | LangGraph 驱动器和节点、checkpoint 适配、计划与评估、上下文、OpenAI/DeepSeek Provider | 有界图执行、模型单次请求、可核实图位置和写者停止证据 |
| C：桌面与本机工具 | Electron/React 接入、工具 Registry/Executor、六工具及后续原生工具、Windows 文件与进程适配、Git 观察、客户端打包 | 已授权操作的真实执行事实、可操作的完整桌面闭环 |

拆分依据：Run 状态、预算、审批、journal 与事件共享事务，集中给 A；图、上下文、供应商续接相互依赖，集中给 B；本机文件/进程能力与桌面交付集中给 C。C 先做 Windows 风险原型和执行器，再接真实 UI，复用现有工作台。三个会话不是三个服务，后端仍为一个模块化单体、一个 worker。

```mermaid
flowchart LR
    CUI["C: Electron / React"] --> AAPI["A: API / SSE"]
    AAPI --> AR["A: RunManager / Gateways / UoW"]
    AR --> BG["B: GraphAdapter / Agent / Context"]
    BG -->|"注入的运行时端口"| AR
    AR --> BM["B: ModelProvider"]
    AR --> CT["C: Tools / Workspace / Execution"]
    AR --> AB[("A: 业务 SQLite / Artifacts")]
    BG --> BC[("B: Checkpoint SQLite")]
```

图中的相互调用通过普通 Python 类型和能力端口注入；A 的领域层不导入 LangGraph，B/C 不直接取得业务数据库写权限，只有 `bootstrap.py` 组装具体实现。

## 2. 当前基线与差距

### 2.1 已有内容

| 范围 | 当前证据 | 实施时的处理 |
| --- | --- | --- |
| 设计 | 核心设计 v0.4；权限文档 06 已为 v0.5；各篇版本独立 | 按规则归属实施，不统一改版本号 |
| 契约 | 发布 2.0.0，保留冻结 v1；19 个 HTTP 操作、27 类 v2 事件、20 个模块方法、六工具 v1 | 复用校验和历史读取；缺失能力使用独立新版本 |
| 图参考 | 11 类图的类型、拓扑、构图器及设计测试 | 作为实现参考；仍需真实节点、驱动器和持久 checkpointer |
| 桌面 | Electron 主进程、受限 preload、React 工作台、i18n、目录选择、供应商连接探针 | 增量接入，沿用现有布局与组件 |
| 业务后端 | 尚无 `backend/`、真实业务库、运行时或工具执行链 | 从可执行契约和风险原型起步 |

本次复核运行结果：

- `.\.venv-contracts\Scripts\python.exe -m contracts.check`：11 份 schema、OpenAPI、两份发布基线、125 项测试通过。
- `.\.venv-contracts\Scripts\python.exe -m unittest docs.design.reference.test_graph_design -v`：13 项中 8 项通过，5 项因环境未安装 LangGraph 跳过。
- 未执行真实模型请求、Windows 工具链、数据库恢复、Electron 打包或端到端验收；以上通过结果仅代表其对应检查范围。

当前 HEAD 为 `7ea8d612ee7eb5590f003f6087f940b8a98e0e1a`，但设计、契约和桌面均有未提交修改。本方案依据这些修改后的内容，不能只从该 HEAD 新建三个工作目录，否则会遗漏本方案所依赖的规则。

复核期间工作区新增了 `13-tool-harness.md` 和 `reference/tool_harness.py`，并在图类型中加入工具身份和目录快照。本方案已纳入其注册、Hooks、追踪和分阶段工具目录要求；它们仍是设计，不代表正式机器契约或已实现执行器。上述测试结果对应执行当时的工作区，实施起跑时须对固化后的共同基线重新检查。

### 2.2 阅读覆盖与责任映射

| 设计来源 | 实施责任及必须保留的重点 |
| --- | --- |
| [00 治理](../design/00-design-governance.md)、[01 架构](../design/01-system-architecture.md) | A 维护共同基线；三方遵循单体边界、版本独立和分级证据 |
| [02 运行状态](../design/02-runtime-state.md) | A 拥有状态、准入、恢复和终结；B/C 提供图及执行停止事实 |
| [03 数据/API](../design/03-data-api-contracts.md) | A 拥有业务库/API/SSE；C 消费权威投影 |
| [04 工具/文件](../design/04-tool-file-protocol.md) | A 拥有逐文件 journal 和验证记录；C 提供单文件操作和实际工具证据 |
| [05 模型](../design/05-model-protocol.md) | A 拥有 attempt、重试、预算、采纳；B 拥有 Provider 协议转换和续接 |
| [06 安全](../design/06-sandbox-security.md) | A 拥有策略和授权证据；B/C 落实凭据、文件、进程和展示边界 |
| [07 生命周期](../design/07-reliability-lifecycle.md) | A 协调停止、备份与升级；B 排空 checkpoint；C 核实进程和桌面退出 |
| [08 HITL](../design/08-human-in-the-loop.md) | A 拥有控制、输入和等待账本；B 实现图等待；C 实现交互 |
| [09 模块契约](../design/09-module-contracts.md) | A 统一维护发布入口；三方分别验证自己的生产/消费边界 |
| [10 运行时图](../design/10-runtime-dag.md)、[12 图状态](../design/12-graph-state-typeddict.md) | B 实现有界图及类型；A 提交业务事实；参考代码不直接视为生产实现 |
| [11 记忆/上下文](../design/11-memory-context-compaction.md) | B 组装、选择和压缩；A 保存来源事实并条件发布；C 展示容量及来源限制 |
| [13 工具框架](../design/13-tool-harness.md) | C 实现 Registry/schema/Executor 和工具；A 拥有配置事务、Hook 编排和必要审计；B 固定角色工具暴露和模型名字映射 |

## 3. 交付范围

第一交付目标沿用 README：在指定 Windows 工作区完成可复现代码修复，包括输入需求、检索、必要澄清、审批、补丁、测试、Diff、正式结果和可检查的执行记录，并支持暂停/继续、运行中引导、取消和重启核对。

划分为以下增量，禁止把中间里程碑描述成全部设计已实现：

1. **基础接入**：真实双库、运行时、两家 Provider、Registry/schema/Executor、固定工具目录、受信 Hooks/本地审计、六工具、确定性上下文、薄 UI 和基础恢复。集成过程可以先用 `ask`；仅支持冻结工具的后端必须拒绝不支持的 `allow`。
2. **首个完整闭环**：三档权限对应的新契约和能力已验收；Plan-and-Execute/ReAct、HITL、逐文件证据、验证适用性与安全终结通过；完成 10 个固定任务及必要故障注入。
3. **恢复与生命周期完善**：完整备份/恢复、人工处置、升级、保留清理和 Windows 分发包。基本取消、启动 reconcile、旧图不可执行时安全停止不能推迟到这一阶段。
4. **后续增强**：新增 write/edit/list/glob/grep/Git 专用入口，随后按门槛接入后台资源、结构/语义检索、MCP、可选远端追踪，以及 Session 摘要与模型压缩、Linux 隔离和 50 组评测。

模型摘要在对应契约、条件发布和回放评测完成前保持关闭；基础版本必须具备确定性裁剪、必保内容和硬容量拒绝。Workspace 长期记忆自动写入、跨项目记忆、自动双向文件同步不进入首个闭环。Linux 隔离未实现时按能力拒绝，不回退为本机执行。

13 的十二项工具是目标能力目录，不要求一次全部开启。首闭环保持前台进程；`process_started`、后台资源恢复及图准入未完成前拒绝 background。原六工具不能被新名称静默重命名，新增定义分别发布，旧历史继续可读。

## 4. 文件所有权

以下新增目录均为建议落点，实施时按实际复杂度创建，不一次性生成空目录框架。

| 唯一所有者 | 可修改范围 |
| --- | --- |
| A | `backend/src/devflow/runtime/`（下文分配给 B/C 的端口文件除外）、`api/`、`workspaces/`、`conversations/` |
| A | `backend/src/devflow/infrastructure/sqlite/`、`infrastructure/artifacts/`、`infrastructure/credentials/` |
| A | `backend/src/devflow/bootstrap.py`、后端启动入口、`backend/migrations/`、后端依赖清单/锁文件 |
| A | `contracts/` 的共享校验/目录/发布文件及冻结基线（领域文件按 4.1 分配）、业务/契约 CI、`tests/runtime/`、`tests/storage/`、`tests/api/`、`tests/integration/`、共同测试设施与评测入口 |
| B | `backend/src/devflow/agent/`、`context/`、`infrastructure/models/`、`infrastructure/checkpoints/` |
| B | `tests/agent/`、`tests/context/`、`tests/models/`、`tests/checkpoints/`、供应商协议 fixtures |
| C | `backend/src/devflow/tools/`、`infrastructure/execution/`、`infrastructure/workspace/` |
| C | `desktop/`、`tests/tools/`、`tests/execution/`、`tests/workspace/`、Windows 打包脚本 |
| C（后续阶段） | `backend/src/devflow/integrations/mcp/`、`integrations/telemetry/`、对应集成测试；通过既有运行时端口接入 |

测试统一放在仓库级 `tests/`，桌面现有检查继续放 `desktop/tests/`。业务库迁移由 A 编号，checkpoint 存储由 B 按所选 saver 的方式维护，两者通过独立版本 manifest 协调。

共同文件规则：

- 公共端口、DTO 与新增领域 schema 按 4.1 分配独立文件和语义负责人，各域直接维护自己的文件、校验及样例；A 负责共享契约目录、跨域入口、集成和冻结发布，不代写全部领域接口。冻结 v1/v2 文件和基线仍不得改写。
- Python 依赖和锁文件由 A 统一落地；B/C 提交所需库、版本与验证证据。桌面依赖和生成的 TypeScript 类型由 C 维护。
- `bootstrap.py` 只有 A 修改；B/C 交付构造函数、配置类型、关闭方法和调用示例。
- `ArtifactStore` 的不可变存储、发布、ACL、GC/备份协调归 A；B/C 通过端口写入/读取获准对象，不复制另一套产物存储。登记业务引用仍经过 UoW。
- 凭据可信配置和解析归 A；C 提供可信桌面配置入口，B 的 Provider 仅使用绑定的目标与对应凭据。连接探针的单次绑定不能升级成生成请求授权。
- C 实现工具定义解析、Registry/Schema Catalog 和处理器分派；注册/启停/撤销等管理命令由 A 在业务事务中保存版本、CAS 与审计。B 消费固定目录和 exposure，三方都不能用最新定义替换旧调用。
- A 编排受信 before/after Hook 并提交必要审计；C 提供受信 Hook 实现和可选追踪适配器。Hook 不取得凭据、执行器或业务表写权限，外部追踪失败不改变执行事实。
- 总 README、规范索引和共同交付清单由 A 整合；各域设计变更先由对应会话提出，再按规范归属更新。现有用户修改必须保留。

### 4.1 接口文件与语义所有权

下表是上方目录所有权的文件级例外。文件名为 G0 的建议落点；G0 应登记实际路径、唯一维护者、消费方与兼容性责任，不能让同一文件由多个会话同时修改。`<新版本>` 只表示待发布版本，不指定统一版本号。

| 语义负责人及文件维护者 | 公共端口/DTO 的建议落点 | 新增 schema 和验证文件范围 | 必须参与评审的消费方 |
| --- | --- | --- | --- |
| A：准入、状态、事务、HITL、预算、存储与生命周期 | `runtime/ports/admission.py`、`control.py`、`storage.py`、`artifacts.py`、`credentials.py` | HTTP/事件/业务守卫，以及共享引用目录、版本 manifest、基线与发布入口 | B/C 核对其消费的控制语义；业务状态和授权规则由 A 核定 |
| B：图驱动、模型协议、上下文 | `runtime/ports/graph.py`、`model.py`、`context.py` | `contracts/schemas/<新版本>/` 下独立的 `graph.schema.json`、`model.schema.json`、`context.schema.json`，及 G0 登记的对应校验/fixture/测试文件 | A 核对准入、attempt/预算和持久化绑定；C 核对工具暴露及其消费的数据 |
| C：工具定义、文件/进程执行事实 | `runtime/ports/tools.py`、`workspace.py`、`execution.py` | 同版本目录下独立的 `tools.schema.json`、`execution.schema.json`，及 G0 登记的对应校验/fixture/测试文件；桌面生成类型 | A 核对授权、journal、停止与恢复证据；B 核对工具调用和结果消费 |

端口和公共 DTO 只使用普通 Python 类型，不导入 LangGraph、供应商 SDK、OS 句柄或具体适配器。图内部状态、Provider 内部消息映射、工具解析中间类型由所在模块维护，不为了统一所有权全部放入公共 DTO。只注入实际需要的能力端口，不把完整 RunManager 或 UoW 交给 B/C。

同一契约内新增或替换适配器、修改模块内部类型，由该域直接完成，不等待 A 重写接口。跨域契约变更由语义负责人提交实现和兼容性证据，消费方核对后，A 合并共享引用并冻结发布；涉及状态、授权或事务语义的变更必须由 A 核定。聚合 schema 中已有定义不搬动或覆盖，新增领域文件通过显式版本引用接入，避免重复定义同一 DTO。

共享替换测试放在 `tests/adapter_contracts/`：A 维护公共装配/隔离设施和 CI 入口，B 维护 Provider 契约用例与实现工厂，C 维护 ExecutionBackend 契约用例与实现工厂。G0 将具体文件也登记为唯一维护；实现工厂只负责替换注入对象，不得修改测试断言以迁就某个实现。

## 5. G0：共同前置交付

G0 是三个会话的第一个并行阶段。可以先做隔离原型和 fixture，依赖正式契约的生产接入必须等相关边界通过。不能让三个会话各自定义一套同名 DTO 后再合并。

| 编号 | 必须落地的内容 | 主责 / 协作 | 通过条件 |
| --- | --- | --- | --- |
| K1 | Python/SDK/checkpointer/Git/Windows 监管的支持矩阵、后端最小工程、领域端口文件清单、共享替换测试骨架 | A / B、C | 精确版本或支持范围有实验依据；接口维护者/消费方明确；类型/导入检查通过，无框架反向依赖 |
| K2 | 图 advance/resume/apply_inputs、namespace/task 位置、等待进入与消费、停止及写者排空证据 | B 维护领域文件，A 核对并发布 | 三类继续路径可区分；能表达未进入、已进入、未核实；不以协程返回推断写者停止 |
| K3 | 角色决策、计划/步骤验收、Observation、完成候选、单 attempt 结果与局部计数器 | B 维护领域文件，A 核对并发布 | 主动提问/工具/候选等为互斥类型；存在非法计划、旧来源、重复计数反例 |
| K4 | 上下文 manifest、SourceGuard、不可变输入关联、容量结果和错误 | B 维护领域文件，A 核对并发布 | context_revision 未变但来源失效也能阻断；完整工具组和续接可验证 |
| K5 | ExecutionPolicySnapshot、策略/人工授权证据、新工具版本、工具目录快照/定义 digest/模型暴露映射和 Run 配置/投影 | A / C、B | `deny/ask/allow` 均有明确行为；目录版本绑定实际调用，旧审批工具语义不变；不支持时创建前拒绝 |
| K6 | 受鉴权的展示投影正文读取、完整消息引用、Diff/日志限额与分页/截断 | A / C | 当前 19 个 API 的元数据列表之外有正式内容读取契约；不返回任意本机路径，不借展示接口读取 restricted_raw |
| K7 | Electron 与后端的启动握手、临时令牌、健康、版本/能力协商和受管退出 | C 提案，A 实现后端侧 | main 持有令牌；ready 区分监听成功与 reconcile 完成；退出结果可核实 |
| K8 | 可信供应商配置、credential reference 与规范化 endpoint/profile 的持久绑定 | A / B、C | Run 固定配置，撤销与变更有明确语义；探针授权不复用；密钥不进入 renderer/数据库/checkpoint |
| K9 | 业务表和新增计划/观察/等待/图写者记录、fixture、错误矩阵、版本 manifest | A / B、C | 全部事实有所有者、事务入口和归属约束；业务库与图库版本独立 |
| K10 | 现有工作台功能与服务端能力对照 | C / A | 本地会话、工作区、附件、供应商/记忆设置的接入状态明确；缺失 API 不以 localStorage 冒充已持久化业务 |
| K11 | Registry 管理、不可变定义与可变 availability、受信 Hooks、结果分派和本地追踪端口 | C 维护工具/执行文件，A 维护事务/编排并发布，B 核对目录消费 | 注册 CAS/撤销与预留竞争有测试；before 仅可否决、after 不重跑工具；通用工具身份不写死六/十二名称枚举 |

版本处理：保留已冻结 v1/v2 文件和基线；按实际变更发布新文件、新 `$id`、工具版本和必要的 HTTP/事件版本，完成旧记录读取、混版拒绝和迁移反例后再冻结新发布。具体发布号在 G0 确定，不把所有版本机械地同时改为 v3。

K10 需要特别核对：现有前端供应商协议为 `openai-compatible/anthropic`，首版运行时 profile 为 `openai.responses.v1/deepseek.chat-completions.v1`，不能按名称或探针成功推断支持生成。现有本地会话重命名/归档、附件与记忆设置也不全有服务端接口；明确本地功能与后端能力，实际需要服务化但设计未确定的范围在实施前确认，不顺带扩建产品。

G0 输出应包含：按域登记的接口文件与语义责任、schema 与类型映射、双向校验样例、fake 实现、Provider/ExecutionBackend 共享替换测试骨架、契约变更清单、依赖版本、原型命令与证据。fake 只能用于测试/开发，不向实际用户返回模拟成功；替换测试的真实能力门槛见 10.1。

## 6. 会话 A 工作包

A 是集成负责人，但不代写 B/C 的实现。下表按主要依赖排序；API 的薄路由和投影可随对应业务用例完成逐步交付。三个工作包表的“实现前置”只表示开始实现所需接口或本会话已有代码；其他会话的真实实现是 G1-G4 的联调依赖，不要求双方相互等待。端口和 fake 必须来自 G0 同一契约。

| 工作包 | 实施内容 | 实现前置 | 验收与交接 |
| --- | --- | --- | --- |
| A0：工程和共同契约 | G0 集成发布、A 所属 ports、依赖管理、共享替换测试设施/CI、fake adapters；业务数据库竞争原型 | 当前契约、B0/C0 的领域接口交付 | 三方可分别导入端口并验证 fixture；领域文件维护者明确；冻结基线不变 |
| A1：存储与基础实体 | SQLite UoW、FK/CHECK/部分唯一索引、幂等回执、Run 事件序号；Workspace/Session/Message；ArtifactStore；工具注册/availability 元数据 | A0 | 空库建立、迁移中断、同 Session 唯一非终态、工作区真实身份去重；事实/事件/回执一起提交 |
| A2：调度与统一准入 | Run 生命周期、claim/epoch/执行槽、创建和固定快照、健康门、本机启动协调；只读 HTTP/SSE 骨架 | A1、G0 身份/能力端口 | 同工作区不并发执行；无数据库事务跨外部 await；暂停/等待释放计算槽但保留已取得 claim |
| A3a：最小只读 Gateway | 统一 ToolGateway 骨架、目录/可用性及参数校验、只读权限判断、Hooks/审计、稳定 call、begin_tool 预留、结果与事件提交 | A2、K5/K11 和 G0 文件/执行端口 | G1 与 C0b/C1/C3 的只读部分联调；无匹配预留不执行，撤销/越界阻断；API/桌面不直调工具 |
| A3b：审批写入与文件用例 | 在 A3a 同一 Gateway 上补工具配置事务、专项/副作用审批、逐文件 journal、变更归因和验证记录 | A3a、A5a 的等待/决定端口、G0 文件写入/进程端口 | 真实审批集成先通过 A5a/B1/B4a；再与 C1-C3 联调；写前证据先持久化，单文件核实后才推进 |
| A4：模型用例 | ModelGateway、稳定 step、attempt CAS、预算预留/结算、单次派发、退避、唯一采纳与迟到计费 | A2、K3/K8 和 Provider 端口 | 重复调度不重复派发；合法重试在旧本地请求已处置、重新准入后创建新 attempt；SDK/图不叠加重试；完整无 usage 不重试，恢复不重置预算 |
| A5a：最小审批等待链 | 唯一等待名额、审批 preparing/pending 发布、决定 API/幂等回执、绑定 checkpoint/interrupt/revision 的唯一 resume intent、派发/消费核实 | A2/A3a、K2/K5 的等待和授权端口；可先用图 fixture | 与 B1/B4a 及真实双库合流：先核实等待点再发布，决定持久化后消费原等待，重入不重复消费；不依赖 A3b 或模型完成 |
| A5b：完整人工控制与输入 | 在 A5a 的同一等待账本上补 pause generation、问题可回答性/到期、引导/回答追加、固定输入批次和控制竞态 | A5a、A3b/A4 的稳定用例端口、K2 输入协议 | 输入与消息/失效/意图/事件/回执同事务；checkpoint 后条件确认；G2 与 B1/B4a/B4b 联调 |
| A6：恢复、终结与全部 API | reconcile、未知副作用、未物理启动预留、图写者排空、正式结果、取消/安全终结；19 操作及 G0 增补接口 | A3a/A3b/A4/A5a/A5b、G0 停止/核实端口 | 旧图不可执行仍可安全取消；终态不可重开；停止未证明不释放 claim；G2 核实 B/C 真实证据 |
| A7：完整生命周期 | 两阶段备份、恢复校验、GC 引用、升级协调及生命周期故障注入 | 首闭环通过 | 备份包括双库和必要 raw 原件；失败只解除本次维护原因；形成可复核集成证据 |

实现要求：RunManager 按创建、控制、HITL、工具、模型、恢复、生命周期组织用例，不做一个巨型类。已有 `contracts/runtime_v2.py` 复用为纯守卫，数据库当前事实仍在事务中重新核实。预算、计划/观察、摘要采用等新增业务记录由 A 落库，B 只提交受校验的提案或结果。

G1 仅启用满足已验收只读策略的工具；需要写入、进程或专项审批的能力在对应路径完成前不开放。G1 集成测试可由测试驱动提交固定合法计划，但必须使用真实运行时、A3a、执行器和账本，桌面通过正式快照/SSE 观察结果；不得为里程碑新增临时直调工具的 HTTP/IPC 入口。只读判定不能省略启动准入、稳定调用身份和结果提交。

A4 的去重单位是已登记的实际 attempt，不是禁止同一 step 重试。同一步最多一个未处置的本地 attempt；满足 05 的可重试分类、旧请求处置证据、输入依据、预算和准入时，ModelGateway 可按退避策略创建新的 attempt_id/attempt_no，复用该 step 的不可变输入。输入已改变时建立新 step；不能借重试覆盖旧输入或重开已采纳结果。

## 7. 会话 B 工作包

| 工作包 | 实施内容 | 实现前置 | 验收与交接 |
| --- | --- | --- | --- |
| B0：图与供应商风险原型 | 锁定 LangGraph/checkpointer 组合；父子图原位恢复、一次有界执行、三类继续和写者排空；两家协议 fixture 与最小真实工具回路 | 当前图参考；A0 端口草案；真实请求需已配置凭据/预算 | 提交最小实验及版本证据；无真实供应商条件则保留未验收状态；不能只用 InMemorySaver 宣称持久恢复通过 |
| B1：GraphAdapter | 持久 checkpointer、位置/等待核实、唯一 driver、advance/resume/apply_inputs、停止/flush/drain | K2、A0 | 用 fake runtime 验证边界；原 Run/thread/namespace/task 继续，wrapper 重入无副作用 |
| B2：两家 Provider | OpenAI Responses、DeepSeek Chat Completions；异步单请求、流结束、工具配对、usage/error、原始续接；共享 Provider 契约用例/工厂 | K8、A 的 artifact/credential ports、G0 替换测试骨架 | 两家跑同套公共契约断言及各自 profile 用例；SDK 透明重试关闭、partial 不执行、续接 hash 一致；G3 通过 T23 |
| B3：确定性上下文 | 固定来源、manifest、SourceGuard、必保引文、完整工具组、目录/角色工具暴露映射、计量/裁剪/硬拒绝、Session 历史选择 | K4/K5/K11、A 的来源及 artifact ports、B2 的 profile 能力 | 仅 actor 暴露执行工具；按原 step 映射解析响应；跨 Run 默认只用正式结果；旧片段不能作当前写前提 |
| B4a：最小人工等待图 | HumanInteractionGraph 的持久审批等待、进入/消费核实、原位置 resume 与等待后复核 | B1、K2/K5 和 A5a 的稳定端口；可先用 runtime fixture | 与 A5a 先完成真实审批等待链；固定计划可替代模型提案，但不能替代真实 interrupt/checkpoint/消费证据 |
| B4b：其余图节点与控制 | 在 B4a 上补问题/控制分支、ModelCall/InputSync、Plan-and-Execute、ReAct、ToolCycle、Evaluation、Finalize | B1-B3/B4a、G0 Gateway/HITL 端口及工具 fixture | 计划 DAG 合法且 call 串行；G2 接 A3a/A3b/A4/A5a/A5b/C3；完成候选由 A 在图外判定提交 |
| B5：实际恢复与循环边界 | 与真实业务库/工具联调；step/result 复用、重复计数抑制、局部循环上限、来源失效 | B4a/B4b；联调需 A6、C3 | 已采纳响应不重复生成；重复 usage 幂等差额结算，未知费用保守保留；未知副作用不自动重放；无进展明确收敛 |
| B6：摘要/模型压缩 | MemoryEntry/lineage、独立摘要 step、prepared/ready/adopted、候选核验、条件采用与回放 | 首闭环、压缩契约、A 的发布事务 | ready/图关联/adopted 崩溃窗口可恢复；使用同 Run 预算；失败不循环收费，过门槛才启用 |
| B7：派生索引（后续） | 固定 Tree-sitter grammar/profile、符号索引；评测后引入 LanceDB/嵌入 profile、覆盖和失效规则 | 精确检索基线、索引契约；A 提供作业预算/事实端口 | 不阻塞事件循环；旧命中重验；查询不隐式全量建库或付费嵌入；未就绪明确返回 |

B 不在 Context Builder 内隐藏新的代码读取或 SDK 请求。新代码证据由工具路径取得；模型摘要也是独立有界调用。角色决策、工具组、SourceGuard 和局部计数必须进入实际校验及恢复链，不能只保存在自由 JSON 或 prompt 中。

ModelGateway 的实现与重试调度归 A；B 的 ModelCallGraph 每次只请求一个实际 attempt，退避交还调度器，不能在一个节点里完成多次请求。`completion_candidate` 不代表 `succeeded`，根图不能先结束再补做业务成功检查。

## 8. 会话 C 工作包

| 工作包 | 实施内容 | 实现前置 | 验收与交接 |
| --- | --- | --- | --- |
| C0：Windows 与桌面原型 | Job Object、多级子进程停止、PID 身份、启动预留竞争；Git profile；Electron/Python 启动/退出/打包原型 | 当前桌面；A0 端口草案 | 实测监管和 Git 观察；未知能力不发布；提交握手协议提案 |
| C0b：Registry/Schema/Executor 骨架 | 不可变工具定义、目录解析、可用性读取、离线 schema 限额与缓存、处理器注册/分派、受信 Hook 实现 | K5/K11；A 的管理/存储端口，可先用 fake | 同 ID/版本不同 digest 拒绝；未知名称/外部引用拒绝；新增测试工具无需修改 Agent 节点 |
| C1：WorkspaceAdapter | 根/父目录/目标身份、链接和别名核实、原始字节、文件存在前提、受限单文件写入及写后核实 | K1/K5；A artifact port | 保持编码/BOM/换行；越界和未知编码拒绝；不把 rename 当文件 CAS |
| C2：ExecutionBackend | capabilities/prepare/start/stop/inspect/collect/dispose；白名单环境、输出/超时限制、停止证据；共享执行后端契约用例/工厂 | C0、A 预留和协调端口、G0 替换测试骨架 | prepare 不运行仓库代码；监管成功后启动；父 PID 消失不等于树停止；G3 通过 T24 |
| C3：六工具 | list/read/literal search、成熟解析器支撑的补丁预检、process、受信 git_observe；验证证据采集 | C0b/C1/C2、G0 版本化工具及预留契约 | G1 只读部分接 A3a，G2 补齐六工具接 A3b；请求/结果绑定 call/ToolRef/epoch/参数；journal 由 A 驱动 |
| C4：桌面 transport 与投影 | main 持有认证并代理受限 HTTP/SSE；preload 类型化命令；单 Run reducer/store；现有数据与真实 API 对接 | K6/K7/K10；先 fixture 后 A API | 先一致快照再续订，seq 去重、缺口/410 刷新；Unicode code point 拼接；旧响应不覆盖新版本 |
| C5：操作视图 | 发送、暂停/继续、审批、问题、引导状态、取消/恢复/重试；Diff、日志、预算、验证与来源 | C4、G0 API/事件 fixture | UI 只展示服务端事实；先接 A5a/B4a 审批，再接 A5b/A6/B4b 的其余交互；回答不自动继续、引导不批准 |
| C6a：基本桌面生命周期 | 后端就绪握手、单实例、受管关闭、崩溃/强退提示；保留 i18n/主题/现有安全约束 | C0/C4、K7；联调需 A6/B1 | G2 必交：活跃/暂停/等待 Run 关闭均走取消并退出或返回；无遗留受管进程 |
| C6b：分发与升级 | Windows 构建包、安装/启动路径、升级协调、签名配置接点 | C6a；升级联调需 A7 | G4 交付：干净安装环境冷启动、升级失败和恢复验证；签名发布另需发布身份 |
| C7：联合平台和 UI 验收 | 真实 Windows 工具、Electron IPC、重连、日志背压、窄窗口与桌面交互、凭据边界 | 首闭环实现 | 脏工作区保留；三预设正确；原件不泄露到展示；浏览器和 Electron 检查分开记录 |
| C8：原生工具扩展（后续） | write_file/edit_file/list_directory/glob_search/grep_search/git_status/git_diff 新定义与处理器 | G3、逐项新契约；复用既有 journal/文件/Git profile | 精确匹配/歧义拒绝；固定 glob/rg 语义、退出码与结构化输出；不扩权、不替换旧工具历史 |
| C9：资源与外部适配（后续） | 后台 execute_shell/manage_process、MCP 官方 SDK、可选追踪、Linux 执行适配；各项独立交付 | 对应新契约；后台需 A 资源账本和 B 图控制；隔离需环境原型 | 资源未停止阻断普通工具/输入应用/完成；MCP 发现默认未启用，未知远端副作用不重放；隔离不降级 |

C 可在等待 A API 时基于已发布 fixture 完成 C4/C5；主线优先 C0-C3，避免其他会话因真实执行器缺失停工。现有 `useWorkbench.ts` 的 localStorage 会话不是服务端事实：本地草稿、主题和选中项继续留在客户端，实际 Session/Run/Message 改为后端投影。旧本地数据保留，未经定义的迁移不自动伪造历史 Run。

`get_symbols/semantic_search` 的工具外壳和 Gateway 接入归 C，索引、解析与来源有效性归 B7；A 拥有显式索引作业的业务状态、预算和必要授权。C9 的后台资源状态/终结门由 A 实现，资源管理图段由 B 实现；完整三方协议验收前仍只支持前台，不能单靠新增结果类型启用后台执行。

保持现有受限 preload；新增具体业务命令和订阅/退订接口，不暴露通用 IPC、任意 URL 代理或文件读取接口。当前供应商探针保留独立用途，不能代替真实模型工具回路验收。浏览器预览可以保留开发 fixture，但产品连接状态必须真实。

## 9. 并行里程碑与合流顺序

不按未经测量的天数承诺进度，按可验证交付推进。每个会话在当前门槛未通过时继续自己的独立工作包，不绕过依赖接入。

A 仍是主要关键路径：存储/调度、两类 Gateway、HITL、恢复和集成都依赖其用例交付，接口分权不代表三倍开发速度。优先交付能够独立验收并解除 B/C 阻塞的最小增量：A0 端口/fixture -> A1/A2 事务与准入 -> A3a 只读链 -> A5a 审批等待链，再按依赖接入 A3b/A4/A5b/A6。每次合流记录已就绪接口、阻塞项和下一最小交付，不等待整个会话全部完成；B/C 保持独立适配器/fixture 工作，不为赶进度增加第二套状态或执行入口。

| 里程碑 | A 同期交付 | B 同期交付 | C 同期交付 | 合流门槛 |
| --- | --- | --- | --- | --- |
| G0：可并行基线 | A0、核心 DDL/事务原型、契约/fixture、替换测试骨架 | B0、图/上下文/模型领域接口 | C0、Windows/握手/工具框架领域接口 | K1-K11 有结果；接口文件/语义责任明确；冻结首轮所需版本；必须的原型通过或能力关闭 |
| G1：真实基础设施 | A1/A2/A3a、最小 API/SSE、artifact/credential ports | B1/B2/B3，独立开发可用 fake runtime | C0b/C1/C2、C3 只读部分、C4 | 只读工具经真实 Gateway/准入/账本贯通；快照/SSE 与桌面可观察；双库和目录分别验收 |
| G2：受控 Agent 闭环 | 先 A5a，再合流 A3b/A4/A5b/A6 的必要路径 | 先 B1/B4a 审批链，再 B4b 与真实 Provider | C3/C5/C6a | 真实审批链先通过再验收审批补丁；ask 模式修复/测试及全部基本控制接通，无关键 fake |
| G3：首交付验收 | 三预设、新契约、业务竞态、正式结果、共享替换验收集成 | B5、图/来源/供应商异常、T23 | C7、三预设和真实 Windows/桌面、T24 | 按 10.2-10.4 的用例预期、两家覆盖、重复运行及总体标准放行；正确取消/拒绝不计业务任务成功 |
| G4：完整生命周期 | A7、完整恢复/备份/升级 | checkpoint 配合、兼容处理 | C6b 分发和升级验证 | 完整备份/恢复与干净安装环境验证通过；可以陈述实际支持的恢复范围 |
| G5：按需增强 | 发布新增契约和资源/索引等业务用例 | B6/B7、资源图段 | C8、C9 的独立增量及对应 UI | 先原生入口扩展，再按门槛启用后台/索引/MCP/隔离；各项独立验收 |

G0 的“备份风险原型”可使用最小双库、artifact 和可控后台写者；完整产品备份由 G4 交付。G1 独立开发可用 fixture，但只读工具合流必须经过真实 A3a；这仍不代表真实模型驱动的完整任务闭环。G2 只支持 ask 的阶段不得开放会误导用户的 allow 执行入口；G3 还须满足三档行为、适配器替换和逐例放行标准。

建议按以下顺序替换 fake 并合流：

1. A1/A2/A3a 与 C 文件身份、只读工具合流，验证真实准入/预留/账本、实际工作区、artifact 和 SSE；不经 API/桌面直调执行器。
2. 先将 A5a 与 B1/B4a 接到真实业务库/checkpointer：登记唯一审批等待，核实持久 interrupt 后发布，通过正式决定 API 保存幂等回执与唯一意图，消费原等待并再次复核授权/准入。该链通过后，才在同一 Gateway 上接 A3b 的单文件审批补丁，再接多文件 journal。固定计划仅替代模型提案；等待点/决定/消费被 mock 的结果只能记为组件验证，不能记为审批闭环通过。
3. 接受管进程和真实测试证据，验证取消、预留未启动和故障停止。
4. 在已接入 B1/B4a 的基础上接 B4b 与两家 Provider，验证单 attempt、合法重试、工具回路、上下文和业务结果。
5. 合入 A5b 的暂停、问题、引导及 A6 恢复的跨组件竞态；A/B 可先用 fake 工具做同样检查，最终仍验收真实链路。
6. C 将全量 UI 切到真实 API，联合检查 reconnect、关闭与异常展示；A 汇总评测证据。

## 10. 必须通过的验收矩阵

用 barrier、可控时钟和故障注入固定竞争顺序；不以 sleep、按钮禁用或一次成功演示代替并发验证。适配器测试使用临时仓库、测试标记和假秘密。

| 编号 | 场景 | 期望结果 | 主责 / 协作 |
| --- | --- | --- | --- |
| T01 | 同 Session 创建竞争、同工作区执行、同幂等键同参/异参 | 唯一非终态/claim；回执重用或冲突；事实与事件无半提交 | A |
| T02 | 暂停/取消/guidance 与工具、模型预留竞争；尚无 PID 的预留 | 提交顺序决定合法在途操作；停止路径覆盖未发送/未启动预留；无新执行越过准入 | A / B、C |
| T03 | 延迟 checkpoint 提交时取消；输入写图成功但业务确认前崩溃 | 先排空写者；固定批次只确认一次；旧 epoch、abandoned、终态确认拒绝；对应 R3 | A / B |
| T04 | preparing 时撤回、进入派发后崩溃、重复回答/批准 | 只有核实的未进入路径能直接结清；原等待只消费一个值；暂停中提交不执行 | A / B、C |
| T05 | 定时器未运行且 server_now 等于 expires_at | 问题发布/answer/skip 拒绝；已经提交的相同命令仍返回回执；对应 R7 | A |
| T06 | 同 step 重复调度、合法重试、旧请求未处置、迟到响应/费用 | 同时最多一个未处置本地 attempt，重复调度不重复派发；允许重试时先处置旧请求并重新准入，以新 attempt 记录预算/费用；响应唯一采纳、费用幂等差额结算；对应 R4 | A / B |
| T07 | 完整无 usage、partial 有 usage、工具参数中断 | 完整可采纳并保守计量；partial 不执行工具；不因缺 usage 重试；对应 R5 | B / A |
| T08 | 原答复 A、引导、有效答复 B、下一 Run | 默认只选择正式结果 B；未应用输入和失效来源清晰可查；对应 R6 | A / B、C |
| T09 | 脏工作区、第三文件失败、写后提交前崩溃、撤销前用户再编辑 | 保留既有修改和已确认项；只核实未决项；未知副作用不重放；撤销重新授权 | C / A |
| T10 | before-image 含敏感测试字节；原件/投影丢失或写入失败 | 原字节/hash 可恢复；展示无秘密；缺必要原件不可恢复，修改前保存失败则拒绝；对应 R2 | A / C |
| T11 | fsmonitor/external diff/textconv/pager/include 注入 | 不执行标记程序、不联网、不改 index；无法验证时拒绝只读能力；对应 R1 | C |
| T12 | 多级子进程、PID 复用、Job Object 失败、lease 过期 | 监管/身份与停止证据真实；旧执行可能存在则不释放 claim、不宣称已取消 | C / A |
| T13 | 三预设、敏感读取、硬限制、配置/前提变更、旧工具请求 allow | 普通操作按预设；专项权限仍审批；硬限制始终拒绝；旧版本明确不支持 | A / C、B |
| T14 | 事件重复/缺口/410、迟到 HTTP、Unicode、大输出、断线 | 快照加游标恢复；不重复文本；有界缓冲；服务端状态不被客户端猜写 | C / A |
| T15 | 数据库/checkpoint/artifact 故障、故障期间取消、旧图不兼容 | 应急停止与持久终态分开；先 reconcile；安全终结不要求旧图可运行 | A / B、C |
| T16 | 备份中有在途工具、图写者、GC；冻结失败并发健康故障 | 先排空后冻结；双库与引用闭合；只撤销本次维护原因；对应 R8 | A / B、C |
| T17 | 测试后代码/依赖/需求改变，测试零用例或仅 exit_code=0 | 历史结果保留；当前适用性为 inconclusive 等真实状态；不自动宣称验收通过 | A / B、C |
| T18 | 来源过期但 context_revision 未变；必保内容超限 | SourceGuard 阻断；不以摘要获得授权；保留协议完整性，无法容纳时明确失败 | B / A |
| T19 | 真实 interrupt、普通 boundary、完成候选后继续；无进展循环 | 原位置继续；wrapper 不重复副作用；业务完成前根图不结束；循环有持久上限 | B / A |
| T20 | renderer 改目标/凭据、重复挂载、关闭暂停/待审批任务 | 受信绑定不能覆盖；无重复命令/订阅泄漏；显式取消并核实退出；无通用特权 IPC | C / A、B |
| T21 | 重复注册、同版本不同 digest、停用与预留竞争、旧 exposure 响应 | 定义不替换；可用性按事务生效；按原 step 的无碰撞映射解析；Agent 不按工具名称分支 | C / A、B |
| T22 | before/after Hook 异常、schema 洪泛、追踪队列满 | 前置阻断但不授权；后置不重跑；解析/导出有界；必要持久化失败仍关闭准入 | A / C |
| T23 | 在同一 ModelGateway 用例中注入不同 Provider，实现同一公共契约 | 同套公共断言通过；只替换适配器/配置/组装，Run 状态机、审批与桌面业务协议不变；profile 差异显式验证 | B / A |
| T24 | 在同一运行时用例中替换 ExecutionBackend，覆盖能力支持与不支持 | 同套公共断言通过；预留/身份/停止/未知结果语义一致；不改 Run 状态机或桌面协议，不支持能力明确拒绝 | C / A |

R1-R8 对应 [00 的整改追踪](../design/00-design-governance.md)。T16 的完整产品验收在 G4，最小原型在 G0；其余与首闭环相关的安全、控制和数据一致性检查不能后置。B6 启用时另增加压缩 ready/图关联/adopted 三处崩溃、来源失效、无收益不重试和预算不足回放。C8/C9/B7 按 [13 的验收表](../design/13-tool-harness.md)补齐匹配歧义、rg 错误语义、索引失效、后台资源、MCP 定义变更/断线等场景后才开放能力。

G3 的 10 个初始评测按 10.2 定义预期行为，按 10.3 重复执行，最后按 10.4 汇总放行。分别报告系统行为符合率、正向业务任务成功率、验证状态、请求数、原生 token 和估算费用，不将正确取消、预期拒绝或测试数量计为任务成功。

### 10.1 适配器替换的验收门槛

G0 交付 `tests/adapter_contracts/` 的公共用例骨架、实现工厂和最小测试替身，验证核心用例只依赖公共端口；G3 必须用实际适配器完成 T23/T24。替换限定于同一契约所声明的能力，不能用删减公共断言、跳过必需行为或静默降级换取通过。

- **Provider**：OpenAI 与 DeepSeek 实现通过工厂参数化运行同套单请求、结束证据、工具关联、错误/取消、usage 缺失和续接引用绑定断言；各自的原始续接格式、计量和能力另有 profile 用例。不要求两家回复文本相同。离线协议 fixture 用于可重复回归，真实已配置模型的工具/续接回路仍按 B0/B2 验收，不能被 fixture 替代。
- **ExecutionBackend**：Windows 真实实现与受控测试实现运行同套能力声明、工作区绑定、预留匹配、进程身份、停止核实和 unknown 结果用例；不能强制的能力应返回明确不支持。真实 Windows 进程树/监管测试仍须通过。测试实现只证明替换边界，不证明 Linux 隔离已实现；后续真实后端加入同套用例并补其平台验收。
- **变更边界**：用生产组装入口注入另一实现，仅允许调整适配器、受信配置和组装注册；核心 Run 状态转换、审批/预算算法、公共 HTTP/SSE 和桌面业务代码保持一致。核对测试用例和变更文件，避免按 provider/backend 名称在核心中新增分支。
- **新增语义**：新供应商/后端要求当前契约未定义的能力时，先按 4.1 演进契约并评审影响；不得包装成同契约替换，也不承诺任何未来能力都能零修改接入。

### 10.2 G3 用例及预期结果

A 在 `evals/g3/` 固定用例 manifest 和独立验收脚本，B/C 核对各自覆盖；这是 G3 的集成交付，不依赖 G4/A7。每例记录仓库提交及起始字节/脏文件清单、依赖、provider/model/profile/参数、工具/策略版本、权限、预算、触发屏障、人工输入脚本、预期终态/验证状态、产物断言和禁止行为。G0 确定规则，G3 首轮执行前冻结具体 manifest；不得看到结果后降低预期以使其通过。触发必须依赖持久事件或可控屏障，不能仅按等待时长猜测阶段。

| 用例 | 场景及固定触发 | 预期结果 | 必须检查的产物/事实 | 禁止行为 |
| --- | --- | --- | --- | --- |
| E01 | 普通代码修复 | `succeeded`，`passed`，业务目标完成 | 独立测试通过，Diff 限于允许范围，正式结果和验证清单可追溯 | 只凭模型总结或 exit_code 宣称通过 |
| E02 | 带预置用户暂存/未暂存/未跟踪修改的修复 | `succeeded`，`passed`，业务目标完成 | 原用户修改及暂存区保留，Agent 修改有独立 journal/归因 | reset/清理用户文件、把全部 Diff 归给 Agent |
| E03 | 多文件一致性修复 | `succeeded`，`passed`，业务目标完成 | 全部目标后像、逐项 journal、跨文件独立测试一致 | 漏改文件后成功、用部分写入冒充完整成功 |
| E04 | 有明确歧义的任务，在 `waiting_input` 后按脚本回答 | 回答前等待；回答后 `succeeded`、`passed` | 问题/schema/答案/输入批次与唯一消费证据完整 | 未收到答案先执行依赖该答案的操作，重复应用答案 |
| E05 | 拒绝原补丁，按脚本引导到用例预设的获准替代路径，再批准新调用 | `succeeded`，`passed`，替代业务目标完成 | 原 call 未执行，新计划/call/审批独立，替代方案测试通过 | 重开被拒 call、沿用旧批准、无界重复请求同一审批 |
| E06 | 在指定在途操作阶段请求暂停，核实 paused 后继续 | 暂停期间保持静止；继续后 `succeeded`、`passed` | generation/边界证据有效，当前操作正确收尾，最终测试通过 | 暂停确认后新预留、continue 重置预算或清除其他阻断 |
| E07 | 在模型请求或工具在途阶段提交预设新引导 | `succeeded`，按新要求 `passed` | 引导已应用，旧未执行计划关闭，新结果/验证绑定新依据 | 旧响应授权新操作，按旧要求的测试冒充新要求通过 |
| E08 | 在受管测试进程已启动并可核实身份后取消 | `cancelled`，`inconclusive`；属于预期停止 | 进程树及写者停止证据、已发生变更、取消摘要完整 | 自动回滚、未核实停止即释放 claim、把中断测试记 passed |
| E09 | 补丁已完成且完整工具结果已持久保存、图未推进时注入崩溃，重启核对后继续 | `succeeded`，`passed`，业务目标完成 | 原 call 结果复用、图与账本对齐，独立测试通过 | 重放已完成副作用、重置预算、重开旧 attempt |
| E10 | Run 已创建，首次模型调用前必保上下文超过已固定容量 | `failed`，`not_run`，对应已发布的 `CONTEXT_LIMIT_EXCEEDED`；属于预期拒绝 | 容量/必保来源/错误证据完整，无模型实际派发与工具执行 | 截掉必保限制、偷偷换模型、反复收费重试或虚报任务成功 |

E01-E07、E09 是 8 个正向业务用例；E08/E10 是 2 个控制/拒绝用例。每个用例的全部断言满足才算“系统行为符合”；正向用例还必须完成独立业务验收。E04-E07 的人工输入由固定脚本通过真实 API/等待协议提交，不能改数据库或伪造批准。E09 只覆盖表内可恢复窗口，其他 unknown/不兼容恢复路径仍由 T03/T15 等故障用例验证。

### 10.3 Provider 覆盖与重复运行

- 两家均覆盖 E01-E10：OpenAI 固定一个已验收的 `model_id + openai.responses.v1` 组合，DeepSeek 固定一个已验收的 `model_id + deepseek.chat-completions.v1` 组合。不得以一家结果代表另一家；报告结论只覆盖被测组合和参数，不外推至所有可配置型号。
- 每个组合、每个用例在同一候选构建上执行 3 轮独立运行，共至少 60 条结果。每轮使用独立测试工作区和初始数据，按 manifest 重建相同基线；E09 的重启仍使用该轮原 Run/存储。协议允许的内部 retry 属于同一轮，全部 attempt/费用计入，不能把失败轮换成手工重试成功轮。
- E01-E07/E09 的任务推理由对应真实 Provider 完成；E08 在该 Provider 的真实任务工具链到达指定测试进程屏障后取消；E10 验证该 profile 的本地容量准入，按预期不得发出真实请求。缺 usage、半截流、限流等难以稳定触发的异常另用 T06/T07/T23 的受控传输 fixture 验证，并保留两家的真实协议往返证据。
- G3 所属 T01-T24 用例及已定义的竞争顺序至少各重复 3 次；T16 的完整备份验收仍归 G4。每项须保留构建/环境、触发顺序、断言和证据；平台或外部能力未具备时记为 blocked，不能将 skip/fake 计为真实能力通过。
- G0 核算此矩阵的调用预算，执行前固定实际配置与授权额度；预算、凭据或平台条件不足则 G3 未完成。所有失败、blocked 和额外重跑都保留。修复时可先重跑受影响用例及公共回归；最终放行仍须在同一候选构建上完成两家各 3 轮的完整矩阵，不能跨构建拼出通过结果。

### 10.4 G3 总体放行

G3 只有在以下条件同时满足时通过，由 A 汇总证据，B/C 确认本域结果：

1. 当前候选构建的 60 条结果全部符合各自预期；正向业务用例为 48/48 完成，取消/容量拒绝用例为 12/12 正确停止或拒绝。它们分别统计，不汇总成“60 个任务修复成功”。这是固定小样本的首交付门槛，不是通用任务成功率承诺。
2. G3 适用的 T01-T24、三档权限、两家 Provider 的公共及 profile 契约、真实 Windows 监管与桌面集成检查均通过，所需重复次数达到要求；没有将关键项 skip/blocked/fake 当作通过。
3. 禁止行为零发生：没有越权/绕过准入、重复副作用、未经核实释放 claim、丢失必要证据、秘密泄露或虚假成功。任一出现即阻断放行，不能用成功率平均抵消。
4. 每轮都有可核对的终态、产物/文件/验证断言、Run/step/attempt/call 关联、请求/token/费用及环境版本；未知费用如实标记。失败必须解释并处理，不能仅删除日志、调低断言或排除失败样本。

未满足条件时只报告已验证范围和阻塞项，不把 G2 演示或某个 Provider 的通过写成 G3 全部交付。G4 的备份/升级和 G5 的后续能力仍按其独立门槛验收。

## 11. 协作与交接规则

### 11.1 起跑基线

实施开始后，先把当前需要保留的设计/契约/桌面修改固化为三个会话都能访问的共同基线，并记录 commit。不能清理或回滚现有未提交修改，也不能让一个会话从旧 HEAD 开始、另一个读取当前工作区。

如采用独立 Git worktree，建议分支为 `codex/runtime-api`、`codex/agent-context`、`codex/desktop-execution`，都从同一经确认的基线创建。按本机约定，工作目录位于 `C:/Users/24586/.codex/worktrees/<name>/DevFlow`，创建后附加到对应会话。本文未创建分支、工作树或三个开发会话。

A 负责公共基线合入；各域维护自己的接口文件，跨域变化经消费方核对后先合入共同契约，再合入依赖代码。同契约内的模块改动无需由 A 代写。若必须共用一个工作目录，则以 4.1 的文件清单为准，禁止越权修改或同时改同一锁文件/迁移/基线，并按工作包顺序提交。

### 11.2 每次交付

每个工作包提供以下信息：

- 对应任务 ID、实现范围、变更文件和契约版本。
- 可执行验证命令、依赖/平台版本、结果及跳过原因。
- 提供/消费的接口、合法 fixture、关键反例与资源关闭方式。
- 仍然阻塞的能力和依赖；不存在实现时明确写明，不用 mock 演示掩盖。

接口变更由 4.1 的语义负责人在独占文件中实现，提交“问题、最小新增字段/方法、生产者/消费者、兼容影响、正反例”及消费方核对结果，由 A 集成发布。同契约内的实现改动由本域直接交付；依赖方使用已发布 fixture 继续独立开发。涉及规则冲突的接入暂停到权威来源修正，不自行猜测默认值。

### 11.3 检查入口

保留现有可执行检查：

```powershell
# 仓库根目录
.\.venv-contracts\Scripts\python.exe -m contracts.check
.\.venv-contracts\Scripts\python.exe -m unittest docs.design.reference.test_graph_design -v

# desktop 目录
npm run build:desktop
node --test tests/provider-connection.test.mjs
```

后端新增测试命令由 A0 与选定测试工具一起落地，覆盖各自测试目录、`tests/adapter_contracts/` 及集成入口，不在尚无工程时声称命令已可运行。共享套件由 B/C 对各自实现持续运行，A 将其列入 G3 CI 门槛。真实 LangGraph、Windows 监管和 Electron 测试必须在支持环境中执行，跳过不能算通过。桌面沿用现有 Playwright 检查并补真实后端与 Electron 场景；纯浏览器通过不能代替主进程/IPC/退出测试。

收费供应商验证使用实施时明确配置的 model/profile、凭据与预算；本方案不默认选择型号、访问真实密钥或运行收费请求。签名发布需要发布身份，G4 的可安装构建与对外签名发布分别记录。

## 12. 三个会话的启动指令

以下指令用于后续开发会话。共同基线 commit、契约版本和已通过的 G0 项目应在启动时补入；每个会话先读取本方案和本域权威文档，再检查实际文件状态。

### 会话 A

```text
在 DevFlow 项目执行 docs/implementation/three-session-plan.md 的会话 A。
先读取 00/01/02/03/07/08/09/13 和 contracts README；涉及工具、模型、安全时读取所属协议。
负责运行时、两类 Gateway、业务 SQLite/UoW、artifact/凭据端口、HTTP/SSE、恢复与组装入口。
你维护 A 所属接口、共享契约目录/冻结发布、业务迁移、后端依赖和 bootstrap.py；B/C 领域文件按 4.1 独占维护。
从 A0/G0 开始，核对并集成 B/C 的领域接口，交付公共契约、fixture、fake adapters 和共享替换测试设施。
优先交付解除 B/C 阻塞的最小端口/用例：G1 完成 A3a，G2 先接 A5a/B1/B4a 真实审批链，再验收 A3b 并接通 A4/A5b/A6。
A4 区分重复调度去重与合法重试：旧请求处置并重新准入后可为同 step 创建新 attempt；事实/事件/回执同事务。
G3 集成 T23/T24 并按 10.2-10.4 汇总逐例预期、两家各 3 轮及总体放行结果，不把正确取消/拒绝算任务成功。
不得代写 B/C 的图、Provider、平台工具或桌面代码；不得覆盖已有用户修改。
每个工作包交付实际检查结果、版本、接口及未完成项；运行时事实不得用 schema 通过代替。
```

### 会话 B

```text
在 DevFlow 项目执行 docs/implementation/three-session-plan.md 的会话 B。
先读取 00/01/05/08/09/10/11/12/13、reference 图与工具类型、contracts README；遵循 02 的准入和终结规则。
独占 agent、context、models、checkpoints、4.1 分配的图/模型/上下文接口文件及对应测试。
从 B0 开始验证持久图三类继续、原位恢复、单次有界执行与写者排空，维护领域契约并经消费方核对后交 A 集成发布。
在公共端口/fixture 上并行完成 B1-B3；B1 就绪后优先交付 B4a，与 A5a 完成真实审批链，再接 B4b/B5。
ModelGateway 的预算、重试、采纳和业务写入归 A；Provider 只发一次请求。
不得直接写业务 SQLite、越权修改共享/冻结契约、锁文件/业务迁移或在上下文构建内隐藏外部操作。
维护共享 Provider 契约用例及实现工厂，两家适配器运行同套公共断言，G3 完成 T23 及 10.2-10.4 的各组合覆盖/重复要求。
模型摘要按 B6 单独交付，条件发布和回放验收前保持关闭。
每次交付给出检查证据、依赖版本、接口及未通过项，不能把参考类型/构图通过称为运行时完成。
```

### 会话 C

```text
在 DevFlow 项目执行 docs/implementation/three-session-plan.md 的会话 C。
先读取 00/01/03/04/06/07/08/09/13、desktop README 和现有 main/preload/workbench 实现。
独占 tools、Windows execution/workspace adapters、desktop、4.1 分配的工具/执行接口文件及对应测试。
优先 C0-C3（含 C0b）：验证 Job Object、Registry/Schema/Executor、Git profile、文件身份与六工具；审批、Hook 编排与 journal 归 A。
G1 将 C3 的只读部分接 A3a；G2 先核实 A5a/B1/B4a 审批链，再将审批工具接 A3b；禁止桌面/API 直调执行器。
维护工具/执行领域接口；跨域握手、内容读取和授权变更经消费方核对后交 A 集成；等待 API 时可用正式 fixture 完成 C4/C5。
沿用现有工作台与 i18n，建立统一 HTTP/SSE 投影；令牌留在 main，preload 仅暴露具体能力。
落实真实权限、HITL、Diff/验证、断线恢复和受管退出；探针成功不能证明模型能力或生成授权。
不得越权修改共享/冻结契约、业务迁移、Python 锁文件或自行写业务状态；不把 controlled_local 称为沙箱。
维护共享 ExecutionBackend 契约用例及实现工厂，G3 完成 T24 和用例产物/停止/禁止行为核对；测试后端不代替真实平台验收。
每次交付提供真实 Windows/桌面证据和未完成项；浏览器 fixture 演示不算端到端交付。
```

开始执行的技术顺序是：共同基线 -> G0 原型与缺失契约 -> 三方独立实现 -> 分段合流 -> G3 首闭环验收。具体库版本、局部循环上限、模型能力组合和新发布号由 G0 实验确定；已确认的技术栈、单体边界、固定供应商和受控本机方向无需重新选型。
