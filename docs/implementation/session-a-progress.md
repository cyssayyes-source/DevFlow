# A 会话实施进度

目标：完成 `three-session-plan.md` 中 A 的全部职责，包括 G0 集成、A0-A7、G3 固定评测及 G4 生命周期验收。每轮验证后独立提交，不以组件通过代替集成完成。

## 轮次记录

### 第一轮：存储缺陷与 CI 修复

提交：`45da52a`。游标取数失败纳入 UoW 失败保护；WAL 前只读检查兼容性，写事务内再次核验；CI 加入 tools/execution/workspace。SQLite 20 项在 Python 3.12/3.13 通过；当时完整后端 212 项，211 通过，1 项因 Windows symlink 权限跳过；mypy 通过。

### 第二轮：基础实体、artifact 登记与供应商配置

业务 schema 由 1 升至 4，原迁移校验和保持不变：

- `0002_entity_identity.sql` 固定 Workspace 身份和 Session 所属工作区。
- `0003_artifact_registry.sql` 保存不可变登记，同 Run 原件/投影关系由外键和触发器约束。
- `0004_provider_configurations.sql` 保存非秘密配置版本、CAS 当前指针、撤销和审计。
- `WorkspaceService` 使用注入的可信根身份观察，事务内拒绝重复身份与重叠根；真实 Windows 适配器集成测试验证注册路径。执行前仍须重验根身份。
- `ConversationService.create_session` 使用已有 v2 契约保存 Session，不新增未定义的重命名/归档 API。
- `SqliteArtifactRegistry` 在调用方业务 UoW 内登记；只有提交后才可通过现有 ArtifactStore 读取。文件发布仍在事务外，未登记字节不能作为可读业务事实。
- `SqliteProviderConfigurations` 保留不可变历史，以预期版本控制替换与撤销；`PersistentCredentialResolver` 在读取秘密前后复核当前绑定，外部秘密读取不持有数据库事务。秘密值不入库。

验证命令：`uv run --no-sync python -m devflow.check`、`uv run --no-sync mypy`、`uv lock --check`、`uv build`。存储回归额外在 Python 3.13 执行。支持的数据库升级包括从 A0 迁移，保留已有 Run、事件与回执；尚不代表完整产品升级/恢复验收。

本轮结果：默认 A 检查 77 项，76 通过、1 项因 Windows symlink 权限跳过；存储 49 项在 Python 3.12/3.13 均为 48 通过、同一项跳过；mypy strict 17 个生产文件通过；锁校验、sdist/wheel 构建通过；冻结契约 125 项及两份发布基线通过。共享工作区的 B/C 仍在开发，本轮只提交上述 A 文件，不把其新增候选代码列为本轮交付。

### 第三轮：消息、工具管理与本机实例锁

业务 schema 升至 6：`MessageRepository` 在调用方 UoW 内保存消息、Unicode 码点增量、CAS、收尾/用途事件与不可变来源；正式结果独立创建，不能提升旧响应。真实 model/input 来源账本未接入前显式拒绝，A4/A5 后续以真实归属约束替换临时拒绝守卫。

`SqliteToolMetadata` 先在事务外使用 C Registry 验证定义及字节，再在事务内保存不可变定义、默认 disabled、availability CAS、不可逆撤销和审计。应用 catalog 使用独立归属，未伪造 Run；共享 ArtifactStore 的 catalog 读写和 Gateway 事务内可用性重核仍待接入。

`DataDirectoryLease` 使用实际 OS 文件锁，覆盖同进程/跨进程排斥、异常/进程终止释放和硬链接拒绝。锁文件残留不表示占用；启动协调尚须将此锁包围双库及 worker 生命周期。加入 `unidiff==0.7.5`、开发期 `types-jsonschema==4.26.0.20261006`，wheel 收录独立领域 schema。

验证：`python -m devflow.check` 共 111 项，110 通过、1 项主机 symlink 权限跳过；工具 79 项通过；根 strict mypy 20 文件通过；消息 13 项和工具管理 17 项分别在 Python 3.12/3.13 通过；`uv lock --check`、`uv build` 和 wheel 新 schema/迁移资源检查通过。C 的 `validation.py` 类型修复由 C 独立提交。

G0 新领域契约尚在消费评审，完整 `contracts.check` 的未发布基线门槛保持，不将单域测试通过视为 2.1.0 已冻结。

### 第四轮：K6/K7 桌面协议组件

独立 `desktop-v1` schema/codec、`api/desktop.py` 和 `api/content.py` 已提供有界私有管道帧、launch/instance/版本的 HMAC 绑定、临时令牌鉴权、实际启动证据的 ready 守卫、全非终态 Run 的受管退出接口，以及同 Run 展示投影的 hash/Unicode 分页读取。协议交接见 `session-a-desktop-protocol.md`，已交 C 消费评审。

API 12 项（实际 SQLite/ArtifactStore 内容测试，生命周期使用注入协调器）与独立契约 4 项通过；根 mypy 22 文件通过。默认 `devflow.check` 现包含 api，避免新增套件再次遗漏。完整契约检查当前明确报新契约尚无 release baseline，冻结前保持此检查。

本轮是可接入组件，真实私有管道、HTTP 路由、双库/监管启动、Run reconcile 与 drain 仍由 A2/A6/bootstrap 接通，未提供假 ready 或假停止结果。

## 职责与剩余门槛

### 第五轮：目录产物、Run 创建与有界图段

共享 ArtifactStore 现支持应用归属的 catalog 原件、store-issued 发布证明、事务登记和提交后读取；Run/catalog 双重归属及跨 owner 读取均拒绝。Run 创建将可信 provider 版本、目录/availability、根身份、只读 ask 策略、预算/绝对截止时间、初始消息和来源快照固定在同一业务事务，幂等重放先返回原回执。历史 A0 缺配置记录保持不可调度。

`0007_run_configuration.sql` 和 `0008_graph_dispatch.sql` 增加上述快照及图段账本。调度在事务内取得 Workspace claim/epoch；单段预留后才调用图，明确 stop_and_drain 后结算。同 epoch 新 driver 恢复原位置，稳定段重复请求复用已提交结果。未知执行保留槽和 claim；租约过期不转移所有权。queued 暂停/continue generation 已落地，运行中的暂停仍只登记 requested，后续 A5/A6 核实完整边界后确认 paused。

验证：runtime 43、storage 97、integration 12，共 152 项，151 通过，1 项主机 symlink 权限跳过；其中真实 LangGraph/SQLite 双库覆盖逐段停止与复用，重复取消保留清理任务。Python 3.13 的 Run/catalog/SQLite 共 53 项通过。相关 11 个生产模块 strict mypy 通过。新增 ALTER TABLE 迁移回归允许 SQLite 内部只读 quick_check，仍拒绝 journal/user_version/writable_schema 及提交逃逸。

并行开发中的下一轮 HTTP/管道测试不计入本轮通过数；完整默认检查曾捕获其尚在修复的三项问题。K7 真实入口、A3/A4/A5/A6 仍在实施，图段组件通过不表示完整 Agent 闭环。

| 工作包 | 当前证据 | 尚须完成 |
| --- | --- | --- |
| A0 | 工程、依赖锁、A 端口、共享适配器测试入口、CI、SQLite 竞争测试 | G0 全部领域契约/schema 双向 fixture、消费方核对、冻结发布、风险原型 |
| A1 | Workspace/Session、消息流/CAS/事件、工具定义/availability CAS/审计、Run/catalog ArtifactStore 与持久登记、供应商非秘密配置 | model/input 真实来源、完整来源/引用关系 |
| A2 | 纯准入守卫、健康门、Run 创建/固定快照、claim/epoch/图段预留与停止结算 | 本机启动协调、恢复接管、完整边界暂停、只读 API/SSE |
| A3a | 真实只读 ToolGateway、目录绑定、Hooks/审计、启动预留和结果提交；双页目录及暂停/输入竞态通过 | 生产目录/结果 envelope、角色调用来源映射、G1 完整组装 |
| A3b | 尚未交付 | 真实审批链之后接写入授权、逐文件 journal、变更归因与验证 |
| A4 | 稳定 step、单 attempt CAS、预算预留/结算、持久退避、唯一采纳和迟到 usage；真实 ContextBuilder/角色解析联调通过 | 生产来源/checkpoint/角色组装、共享 active-time 计量与故障恢复；B 两家实际适配器离线联调正在验证 |
| A5a | 业务等待槽、审批发布/CAS 决定、唯一 resume intent、真实双库原位消费核实 | 写工具前提与权限接入、公开 API 装配和停止/恢复联调 |
| A5b | 暂停候选端口和纯守卫 | pause generation 用例、问题/到期、引导/答案、输入应用账本及竞态 |
| A6 | 存储快照和健康门基础 | reconcile、停止证据、unknown 处置、安全终结、正式结果、19 个 API 和 G0 补充接口 |
| A7 | 尚未交付 | 双库/原件备份屏障、恢复校验、GC、升级协调、故障注入与 G4 证据 |
| G3 | 组件测试入口存在 | T01-T24、两家真实 Provider 的 E01-E10 各三轮、固定 manifest/预算/产物验证、总体放行 |
| G4 | 尚未交付 | 生命周期验收及与 C 分发/干净安装联调 |

## G0 检查点

| 项目 | 当前状态与下一证据 |
| --- | --- |
| K1 | 精确 Python/SDK 锁和职责路径已登记；支持矩阵和原型仍需汇总 |
| K2-K4 | B 候选图/决策/上下文端口；A 消费核对、独立 schema/fixture 和冻结尚未完成 |
| K5 | 三档权限、执行策略和目录新契约待集成 |
| K6 | 鉴权正文读取及有界分页契约待实现 |
| K7 | C 启停提案，后端握手/单实例/ready/退出待实现 |
| K8 | 非秘密配置持久绑定与撤销已具组件证据；OS 凭据入口、Run 固定和真实 Provider 消费仍待接入 |
| K9 | 基础实体、artifact 和配置表已落地；模型/计划/观察/等待/写者账本及双库版本 manifest 待补齐 |
| K10 | 以 C 的功能对照为依据，A API 能力逐项接入 |
| K11 | C Registry/Executor 组件存在；A 管理 CAS、固定目录、Hooks 编排与审计待接入 |

下一轮并行推进真实 K7 HTTP/管道、A3a 只读 Gateway 和 A4 attempt 账本，根会话接启动协调；随后 A5a、A3b/A5b/A6，最后完成 G3 与 A7/G4。G5 后续增强按原方案的独立启用门槛推进；当前不得声称已具备完整 Agent 闭环。

### 第六轮：独立领域冻结与模型 attempt 账本

`84b13cb` 冻结 2.1.0 的八个独立领域文件。发布检查验证 19 个 schema、三份基线和 132 项契约测试；另有 68 项领域 codec/角色测试通过。旧 v1/v2 未改写。后续 B 的 model-v2 已迁回公共独立目录，未发布检查继续阻断，等待下一版消费评审。

`0009_model_ledger.sql` 与 `runtime/models.py` 保存稳定输入、单次请求预留、独立处置证据、唯一采纳、重试退避和迟到 usage。旧请求未核实本地关闭时保留预算及请求名额；重启不自动重发。手动暂停不丢弃已预留请求的结算，新输入或过期来源阻止旧结果采纳。凭据、来源、checkpoint 和工具目录必须由受信端口提供，未接生产组装的检查没有默认放行实现。

消费评审修正了 canonical RunContext 摘要与整个 ModelInputBundle 摘要混用，并固定角色对应的正式输出 schema。真实 ContextBuilder -> A 采纳来源 -> B 角色解析及产物登记/绑定通过。模型 28 项在 Python 3.12/3.13 均通过，根 strict mypy 33 文件通过；本轮 A 默认检查通过，存储一项 Windows symlink 权限跳过仍如实保留。模型源码导入不加载供应商 SDK。本轮不发付费请求，不代表 G3 验收。

### 第七轮：真实只读 ToolGateway

`0010_tool_ledger.sql` 与 `runtime/tools.py` 接入 C Registry/Executor/Windows 原生 list/read/search 及共享 ArtifactStore；调用、精确目录绑定、预留、Hook 审计、结果、观察和事件持久保存。真实双页目录游标通过。未启动调用有独立内部处置记录，不伪造适配器成功输出；unknown 保留名额，不自动重放。

预留后暂停、新输入及维护允许当前操作收尾，新输入使旧观察失去采纳资格；健康、期限、等待槽和归属在采纳时重验。前置 veto 不授权，后置失败不重跑。Python 3.12/3.13 各 26 项无跳过通过；根联合工具/HITL/调度 52 项通过，strict mypy 34 文件通过。原生失败正文当前不符合成功 schema 时诚实保留 unknown；已与 C 确认下一步固定 `data/error_code` envelope，无须放宽公共 schema。生产原生目录和角色调用映射尚待装配。

### 第八轮：真实桌面入口与受管退出

`python -m devflow --desktop --data-dir <trusted-existing-directory>` 现取得单实例锁，初始化真实双库/ArtifactStore/Windows supervisor，reconcile 后建立已冻结私有管道及有界 HTTP 服务。仅声明 `desktop.lifecycle`、`projection.read`。已开始 Run 重启进入待核实并保留 claim、epoch、暂停；从未派发的 queued Run 可取消并原子保存正式结果、`run.finished` 和退出证据。活动执行的完整安全终结仍属 A6，未伪造停止。

消费评审修复：退出 intent/stop/evidence 任一首次失败后，同一 ID 可串行重试，成功保持幂等；checkpoint 初始化前核对锁定 saver 的完整 DDL、主键、类型/default/nullability/索引，拒绝同列无主键、附加 CHECK/冲突策略/trigger 等外来结构且不修改 WAL。API 28 项、生命周期/真实入口 7 项通过；锁校验与 wheel/sdist 构建通过。C 已用锁定 hash 依赖和实际 wheel 安装目录跑通真实 CPython 固定 argv、私有 pipe EOF、ready、404、重复实例、safe 后退出和重启，未借用测试 sys.path 注入。

默认桌面主进程绑定继续等待父进程崩溃监管验收。C 的实际 Node/Electron 原型证明 fd3 私有 pipe 可映射 Windows CRT/PIPE，并发现 libuv Job 可直接结束子进程；进程退出不代表持久安全终态，A/C 正核对独立 owner-watch 与下次 reconcile 的协议。

### 第九轮：持久审批与原位 resume

`0012_human_wait.sql`、`HumanWaitService` 与 `GraphCoordinator` 接通真实业务 prepare/entry/confirm/decision/consume 协议。审批发布必须核实实际 interrupt 的根/子 checkpoint、namespace/task 和停止证据；decision 与原始 resume 意图同事务，暂停期间可保存决定但不派发。消费确认失败保留已结算图段，重试只检查原 checkpoint，不重跑节点；确认完成前禁止下一次 advance。新输入失效和未进入路径保留等待槽直至有确切核实。

11 项事务用例与 6 项真实 LangGraph/SQLite 双库集成通过，和只读/调度合并的 52 项无跳过通过；根 strict mypy 34 文件通过，正常跟随 contracts 导入，不使用 skip/ignore。未将审批决定当作工具执行授权；A5b 问题/输入、A3b 写入和 A6 跨 epoch 恢复仍待后续实现。

### 第十轮：生产只读目录与可确认失败结算

`NativeReadCatalog.install` 经共享 CatalogArtifactManagement/ArtifactStore 和 C Registry 登记三个精确原生工具定义，初始均为 disabled；重复安装复用全部已提交引用并保留 availability/CAS 审计。处理器版本和受信实现摘要固定在不可变定义中，安装不赋予执行权限。

原生读取统一发布闭合 `data/error_code` envelope，缺失文件、前提变化及可证明取消通过真实 Executor 的 output_schema 验证后正常结算；未知/损坏输出保留名额且不重跑。Python 3.12/3.13 各 38 项（目录 7、Gateway 24、真实 Windows 集成 7）无跳过通过，两生产模块 strict mypy 通过。生产 bootstrap/角色调用来源仍须后续组装。

### 第十一轮：桌面 owner 管道与崩溃监管接入

独立 desktop-v2 启动协议固定 `--owner-fd 3`，验证真实 Windows PIPE、与标准句柄无别名、禁止后续继承；整个后端生命周期轮询原管道，EOF、意外数据或读取失败关闭准入并尝试取消/排空。stdin/stdout 的单帧及 EOF 规则保持不变，v2 HMAC 独立域绑定 owner 证据；HTTP 继续使用 desktop-v1。

提交前 42 项协议、管道、HTTP、真实 CPython 启动回归无跳过通过，6 个生产模块 strict mypy 通过。含 owner 失联时数据库写锁、已开始 Run 保留 claim 和下次启动核实。C 消费提交 `38280fd` 已通过安装 wheel、Node/Electron 原进程强杀及创建时间绑定 HANDLE 核实；强杀后的进程退出仍不构成安全终态证据。已核实原后端异常退出且无 safe 响应时，桌面可明确显示崩溃后关闭，保留业务事实供下次 reconcile，不能宣称安全完成。

此轮不声明 Run 观察/控制能力；新 desktop-v2 与 B 的新领域等待统一消费评审和下一版冻结。

### 第十二轮：问题输入、原位恢复与观察端口

`0013_human_inputs.sql` 增加问题/回答、真实输入来源、不可变应用批次和未进入等待退休证据。回答/指导与消息、失效、事件和幂等回执同事务；图 apply_inputs 经过实际 checkpoint/stop/drain 后确认，确认失败只重试业务确认。消费 B `e6a86a6` 的严格直接后继证明后，保留原 entry 并经真实 receipt 节点和后续停止核实释放等待槽；跨 epoch 重新准入仍属 A6。

审阅修复了旧 planned call 未取消、终态后答案/审批回执无法重放、旧批次冒充当前确认及 queued 取消遗留输入。旧 call 在输入事务内保存未启动取消事实，不能伪造工具输出；已预留调用继续收尾。原生目录升为版本2以保留既有实现绑定。

`RunQueries` 和 `ObservationApi` 提供冻结 getRun/listInputs/listMessages/streamRunEvents 的只读实现：统一读快照、字节和数量双限分页、快照绑定游标、持久事件连续性检查、有界 SSE 与保留生命周期连接容量。只展示已登记投影；写入和验证摘要等待对应真实账本。共享预算投影消除事件与查询的重复实现。当前未绑定 bootstrap 或声明 run.observe。

验证：64 项输入/生命周期/存储/调度组合通过；审阅修复后的40项 HITL/双库通过；28项工具/输入失效/观察及1项参数投影竞态通过；35项查询/HTTP/目录/生命周期通过，均无跳过；根 strict mypy40入口通过。早期并行0014迁移的语法错误已修复后重跑，失败记录保留。新公共领域仍待消费评审冻结，未放宽发布检查。

### 第十三轮：来源事实与上下文条件登记

`0014_context_sources.sql` 和 `ContextSourceService` 保存来源内容/有效性版本、原消息及已应用输入的真实归属，以及显式选择的同 Session 正式历史结果。来源撤销采用不可逆 CAS 记录；上下文原件在事务外发布，输入/manifest/assembly/exposure 在事务内统一核验登记，ModelGateway 在派发与采纳时读取当前事实。

A/B 消费评审修复了裸历史原文被当作新指令、普通工具原件可升级 system 和计量工具列表未绑定三项问题。历史结果使用 B 的明确历史表示保留原 Run 终态与消息身份；原文 hash 和表示 hash 分开。工具原件仅作为明确标记的数据，未知登记类型拒绝；当前 context-v1 路径拒绝未绑定计量的非空工具请求，通用工具链待 model-v2/context-v2 接入。`prepare_unit` 构造与登记使用同一来源规则。ModelGateway 的 counter_version 改为消费正式 context-v1 版本字符串约束，支持实际计量器的冒号版本。

28 项来源测试、29 项 ModelGateway 测试及新增实际计量版本反例通过，来源模块严格类型检查通过。真实来源在请求开始后撤销仍保存 27 tokens 用量并释放预留，不采纳旧响应。B 正补两家实际 SDK 的离线来源消费测试；未发付费请求，不代表完整角色/计划/工具来源或 G3 验收。

### 第十四轮：审批补丁、逐文件证据与观察装配

`0015_patch_journal.sql` 在同一 tool_calls 账本增加 apply_patch，重建时保留已有调用、观察、审计和输入失效记录。RunService 仅接受构造时指定的精确 ToolRef 写入能力；统一 Gateway 在原审批实际 resume 消费并确认后预留整次调用。逐文件先持久化 before/after 原件、计划和 intent，再经 C Windows 身份/内容守卫写入，保存实际结果后才能进入下一文件。未知结果或存储故障保留槽，不自动重试或回滚。

NativePatchCatalog 安装精确 bounded schema/处理器/策略定义，默认 disabled，重启复用原件且不重新启用。原生只读目录升为版本3，保留旧绑定；共用 catalog 原件发布校验。输入导致未派发补丁作废时，取消事实和全部逐文件未派发记录同事务。变更集摘要查询使用真实状态/完整文件数和独立游标，不暴露 before/after raw 引用。

独立审阅未发现可复现新增缺陷，22 项真实 Windows/双库审批及迁移测试、4 项生产目录/实际写入测试均通过。根43入口 strict mypy通过；19项目录/迁移/查询联合测试通过。旧只读/输入/Run组合70项中69项通过，旧目录版本断言更新后定向重跑通过，保留首次失败记录。types-unidiff精确固定并纳入lock，C据此修复解析器可空坐标处理。

bootstrap 接入 ObservationApi/RunQueries 并声明 `run.observe`，使用原鉴权会话和有界 HTTP/SSE；真实CPython启动测试核实该能力、三条缺对象404、鉴权401及原受管退出，共3项通过。未开放 run.control 或模型/工具执行入口。完整仓库基线/Git、undo、进程验证、可信审批脱敏生产者、逐文件展示接口和A6恢复仍待完成。

桌面安装消费随后发现观察路由遗漏冻结 OpenAPI 的 `/api/v2` 前缀。本轮修正 HTTP 分派及文档，测试直接读取正式 `servers[0].url`，覆盖有界 SSE、鉴权、缺对象、未知路径和真实 CPython 入口。联合9项通过；首次重跑发现测试辅助函数也给 desktop readiness 加了前缀，修正后全部通过。原无前缀地址不作为业务 API 别名。

### 第十五轮：通用上下文与精确发送配置

`0016_generic_context.sql`、`GenericContextSourceService` 将真实 C Registry/B 工具投影登记为 Run 内不可变暴露，绑定原目录及 availability。上下文准备强制提供 `FrozenModelDispatchSpec`，使用真实 Provider projector/meter 在事务外重测完整 InputMeasurement，并持久保存完整 ModelBinding、输出上限、timeout、thinking/streaming、容量和估算策略。9 到100及等位数4096到4095的输出替换均拒绝。

ModelGateway 显式选择 model.v2，同时复用既有 step/attempt/预算/处置账本；旧新文档不可混读。GenericModelDispatch 的 factory/check 成对核对实际 Provider、原 attempt 和精确配置，重启从持久 spec 重建。HTTP 资源在纯校验后分配，通过构造时注入的受管 wrapper 接入 B `10fc9a3` 的幂等关闭；拒绝前未发送不遗留 transport。

最终36项通用来源/Gateway联合回归通过，无skip；此前28项旧来源、29项旧Gateway通过；根 strict mypy46入口通过。B两家实际SDK/双库消费者8项及首次发送前重建2项通过，曾捕获SDK关闭owner并行改动的2项失败，正式构造注入修正后重跑通过。没有付费模型调用。计划/证据来源、已采纳模型与工具续接仍明确拒绝，生产AgentRuntime和bootstrap执行能力尚未装配。

### 第十六轮：完整审批展示生产者

ApprovalDisplayService 从已登记的同Run restricted tool_arguments读取原canonical参数，绑定原摘要并生成完整typed叶字段。可信构造策略对已知秘密、分类路径和标准凭据字段整项脱敏；秘密键名隐藏其父对象，空容器/超长字段转为完整managed reference，不截断原补丁。私有发布证明和事务来源重核保护登记，展示从不转回执行参数。

独立approval-display-v1 schema/codec/fixture保留结构、父子计数和连续数组索引。C消费复现的裸换行无slash指针及浮点词法损失均已修正并增加正反例，合法换行键与等值十进制拼写保留。6项生产者、3项契约及1项真实Windows长补丁→双库审批→原位消费→原参数写入通过；独立审阅额外11项边界通过，2模块strict通过。随后313f97a冻结2.2.0六个新增领域，25个schema和138项契约检查通过；C12e6021消费96项及真实生产者/K6页/主进程证明链通过。生产策略装配仍待完成，未开放run.control。

### 第十七轮：计划、验收与循环事务账本

0017与AgentLedger保存固定要求/循环策略、实际已采纳决定、不可变计划、步骤语义验收、重规划失效、事件幂等计数和完成候选。原计划始终保留planner来源；后续evaluator/reporter各自assembly及当前证据分别核实。完成候选不提交Run终态或释放claim，机器/人工验收与工具组证据尚未装配时明确拒绝。

独立审阅发现业务计划已提交而图未保存时，loader错误比较新head和原basis；现精确核对原decision/artifact/document后复用，重复不改变计划或head。14项A测试与2项B实际节点消费者联合通过（16项，35.861秒，无skip）；根strict47入口通过，最终loader变更另行类型复核。B继续修图计数和checkpoint故障回归。测试来源/candidate回调仍为明确fixture，0018及实际来源组装正在实施，不计为完整Agent闭环。

### 第十八轮：采纳角色候选与原工具调用映射

0018和RoleCandidateService从真实已采纳、已结算和本机处置完成的model.v2响应生成角色候选。固定角色/schema及可信原上下文，登记完整provider-call到服务端call/group的顺序映射，保留原ToolRef、参数、catalog和exposure；重复读取复用原ID。有效重试按实际预留attempt版本核对，不错拒后续采纳。

已登记decision/group的不可变回读与新执行授权分离：来源撤销、暂停、新输入或计划head变化后仍可核实读取原事实，新登记及fresh检查继续拒绝。original_group的语义拒绝不污染实际结果结算事务，底层SQL执行/取数失败仍禁止提交。

完整双供应商43项回归及最终4项读取回归通过，strict mypy通过；独立只读审阅未发现0018剩余具体缺陷。真实SDK/业务库/checkpoint用于采纳和映射验证，角色要求与来源组合仍由显式fixture提供；0021生产组装、0020执行闭环和A6恢复另外验收。本轮不开放公共执行能力。

### 第十九轮：前台进程与精确审批执行

0019与ProcessJournal复用统一调用账本，登记精确ExecutionSpec、环境摘要、原审批消费和实际进程停止证据。Run配置只接受受信构造的精确process ToolRef，明确controlled_local不隔离主机文件与网络；进程和补丁均需原审批确认消费后预留。unknown保留执行名额及claim，不自动重放。原生读取/补丁定义因实现变更分别升至4/2，原版本保持可读。

独立评审复现的准备环境泄漏已修复：初次计划失败仅在数据库成功证明该精确环境未登记时释放；持久计划、活动执行及存储不确定时保留。独立计划锁覆盖竞争、回滚和不同准备对象冲突，同一活动对象不会被重复调用误释放。

56项共享Gateway回归、修复后20项真实Windows进程/schema/迁移及5项读取/补丁回归通过，无skip，生产模块strict通过。C另完成8项双执行工厂实际运行时替换用例，待本轮提交后独立提交其证据。本轮仍未开放公共执行能力，完整角色组装和A6恢复另行验收。

### 第二十轮：原模型调用组与真实工具执行

0020和ToolCycleService将0018原provider-call映射接入实际Gateway事务、审批等待和完整展示。预留/派发/采纳分别核实原映射与当前权限，图直接重入execute节点也先读既有结果；unknown/started不重放。仅可识别来源失效且已核实未预留时返回stale，保留非法映射与存储故障。已预留操作允许收尾，失效结果保留物理事实并拒绝当前采纳。

未执行的原组成员保存不可变关闭事实。独立审阅发现的首审批过期不能关闭其他成员、关闭成员可再次计划两项均已修复并增加真实双调用回归；verifier与SQL触发器共同拒绝关闭成员重启。7项实际映射回归和2项SDK/嵌套Human/补丁批准拒绝合计9项通过，最终过期组反例及独立复验通过，无skip。B另有6项原checkpoint恢复消费者通过。本轮仍不宣称完整AgentRuntime、续接来源或A6恢复完成。

### 第二十一轮：真实角色来源与分步证据适用性

0021和AgentSourceService登记精确assembly到原计划、当前步骤、固定要求、证据和问题身份的不可变关联；当前派发范围与原计划来源读取分开校验。初始图和真实输入确认后通过实际Builder/Meter生成control上下文再检查计划，控制刷新不发模型请求。四角色使用真实Gateway采纳、RoleCandidateService和AgentLedger，不依赖允许全部来源的fixture回调。

独立双步骤评审复现全局证据增长误使前一步验收失效。新增明确acceptance_check，在原来源仍有效、原证据逐项一致且未新增同一步候选时保留既有验收；其他步骤追加证据可以正常推进。原来源撤销、输入/计划变化及依赖检查仍会失效，派发完整fresh检查保持不变。11项来源和14项Ledger回归通过，最终双依赖步骤回归通过；B实际根图单步骤/双步骤2项共176.040秒通过，无skip，分别4/6次离线SDK请求，全部图段结算且Run仍running/claim保留。生产两模块strict通过。

当前current_basis依赖串行角色准备，生产facade必须维持该约束；完整模型工具续接、机器验证、正式终结和恢复分别继续实施，不将语义完成候选视作G3成功。

### 第二十二轮：核实完成边界后的正式结果

RunFinalizer消费B29b3d5c实际停止driver的completion核验。提交前两次检查同一最新settled图段、完整drain、当前角色来源、原计划和逐步骤验收，并拒绝未结算模型、工具、进程、逐文件和人工等待；事务外读取原report并按受信策略生成展示投影，事务内原子保存正式消息、终态、事件、终结证据和claim释放。原请求回执重放不再调用图或Provider。

三项实际RunGraph/双SQLite集成通过（172.193秒，无skip），包含提交失败全回滚、精确边界、来源撤销、暂停和输入竞争；B只读消费审阅未发现具体缺陷。其指出原输入反例可能被暂停遮蔽，已改为恢复active后在graph核验窗口单独收到guidance，定向通过（62.379秒）。五个相关生产模块strict通过，新增终结模块纳入根类型入口。

本路径仅支持已验证的semantic完成；机器/人工验收、取消/失败终结、跨epoch恢复和公共执行装配继续实施，不据此宣称G3或完整A6完成。

### 第二十三轮：原模型与完整工具组续接来源

0022和ReplaySourceService把已采纳且已处置的响应、完整原provider-call映射和每个真实工具结果登记为不可拆分的上下文单元。unknown/未结算组拒绝；未执行和失去当前采纳资格的真实结果保留原处置事实，不获得新执行权限。原continuation及streaming raw材料仅从同Run已授权引用加载，有独立数量/总字节上限，并进入实际Provider计量、重建和派发检查。

B公开API反例发现仅核直接来源会遗漏planner祖先撤销，现递归核实原plan/evidence lineage；真实guidance应用后仍可读取原历史，但旧basis不再具当前执行权限。来源服务同时增加供问题等待消费的独立当前范围检查，保持普通模型/工具派发门不变。

22项既有generic来源、4项两家SDK streaming/非streaming实际续接、4项历史定向回归和B祖先撤销/输入正例均通过，无skip；四模块nonincremental strict通过。完整输出保留原字节和hash，过大组明确拒绝；嵌套stdout/stderr仍只作为引用元数据，不宣称已检查日志正文。未发付费请求，完整Agent根图工具循环另行验收。

### 第二十四轮：真实工具观察的稳定进展计数

ToolCycleService为AgentLedger提供完整原映射、角色决定、当前来源和已登记组结果的事务内核验。进展比较另取原生语义摘要，排除新assembly、call/group/provider ID与明确时间字段，保留文件身份、内容、状态、错误、截断及执行安全事实。修复B已复现的相同文件重复读取始终被判为有进展的问题；文件内容实际变化仍重置无进展计数。

progress_prepare在事务外有界读取不可变原件，progress_check在计数事务内重新核实原引用、字节摘要和完整账本，不在UoW内做文件I/O。固定group_ref加`:observation`作为事件身份，已提交事件先幂等读取；来源撤销后不能新计数，也不重写既有计数。生产图必须使用明确的新graph_version，旧图不能静默替换算法。

12项真实SDK/Windows读取、审批补丁、受管进程及故障边界测试全部通过；14项Ledger回归通过，无skip。根strict55入口、两项架构测试及契约138项通过。本轮未发付费请求，不开放公共执行能力；完整facade/终结组装和A6接管仍分别验证。详情见tool-progress-status.md。

### 第二十五轮：持久角色运行时与来源绑定问答

0023至0025连续迁移及AgentRuntimeService接通四角色固定指令/发送配置、原图位置到请求和assembly/model-step的不可变绑定、完整工具组续接、问题来源和已应用输入后的control刷新。原请求/已提交assembly先读取复用；重建不会为同一图位置创建第二份请求。历史用户消息使用显式historical_user数据包装，保留原选择顺序和创建快照，不能升级为新输入或system指令。

模型提出的问题绑定原已采纳角色候选，并在登记、等待准备、进入确认及接收回答的业务事务内重核真实来源。暂停仍可回答；既有成功回执在后续来源撤销后保持可重放。独立评审未发现具体缺陷，额外真实SQLite故障核实撤回、事件、意图和回执完整回滚，重试原请求可提交。

10项facade运行时、6项问题来源、5项历史来源/迁移测试通过；28项旧来源、26项旧等待/输入及14项真实双库等待/输入回归通过，无skip。实际四角色图、问答恢复、确认输入后重新规划均通过。最终Windows读取、原Provider调用续接、语义验收到RunFinalizer正式终结的完整集成通过（388.048秒），原子结果/终态/claim释放和回执复用均核实；validation仍为not_run，5次离线SDK调用和1次物理读取无重复。

facade独立评审另验证真实guidance应用后第二次planner请求（21.697秒）；根strict55入口、架构2项和契约138项通过。仍由实际active driver提供checkpoint gate；未激活bootstrap执行或公共控制，不将fixture语义闭环称为机器验证、A6恢复或G3验收。下一步补齐同Run执行监管、可核实取消/失败终结和生命周期屏障。

### 第二十六轮：重复问题的稳定内容比较

AgentRuntime 的问题循环现使用 B `cbc2954` 的 `devflow.question-comparison.v1` 内容摘要，事件身份仍为原 `model_step_id:question`。A Ledger 在计数事务内从已登记的原角色候选重新读取并验证 prompt、response schema、allow_skip，再计算同一摘要；缺少该受信校验器或摘要不是小写64位十六进制时拒绝，不回退到 question_key。

相同正文和 schema 即使来自不同 step/key 共享重复问题上限；正文或 schema 改变仍允许后续问题。原 question key、source binding、等待 revision 和已提交回执保持独立事实。B 6 项问题节点/恢复/反例测试及 A 16 项运行时、22 项图回归均通过，无skip；根两模块 strict mypy 通过。生产图需固定包含该比较算法的新 graph_version，旧图不得静默替换。

B后续91c843c的三项实际问题消费者通过80.577秒：原问题回答/输入确认后，不同key的相同正文触限，重建仍阻断第三请求；正文/schema变化可继续；伪造摘要在事务内拒绝。B的1ed08b2记录一次DeepSeek真实只读任务成功及此前失败，合计8个物理请求/26862原生tokens，完整失败证据保留；成功Run原子正式终结且validation=not_run，不计G3、机器验证或A6恢复。

### 第二十七轮：原执行对象的停止与排空

GraphCoordinator、ModelGateway、ReadOnlyToolGateway增加精确Run/epoch的永久本机停止门、bounded drain和事务内retirement_check。只有实际持有的原任务、driver、清理对象及完整持久图段/attempt/call事实可以证明退休；超时和取消等待者不丢失原对象。新建空对象不能证明历史执行，unknown工具/未结算图段继续保留claim。

工具侧cancel_planned对原owned且无reservation的调用写真实not_started处置；补丁保留逐文件证据，进程准备环境处置失败保留本机清理门，同call重试仅处置不启动。原协调器另保留checkpoint已成功而业务确认尚未成功的WaitEvidence/AppliedInputs，停止后只补原确认，不新增图操作。

Gateway新增16项和既有60项回归通过，无skip；图所有权/原派发12项及等待/输入14项通过。两个Gateway及图模块strict通过，根集成另核实真实已保存输入确认及9项图所有权回归。取消服务和原子终态正在独立下一轮集成；本轮不是跨进程恢复、A6完成或public run.control启用。

### 第二十八轮：同一执行所有者的安全取消

RunCancellationService以当前实际coordinator/Gateway接受版本化取消意图、立即关闭本机门，排空原对象并处置原未启动工具。业务库失败仍触发停止但不伪造accepted；暂停和待处理输入不阻止安全收尾。原graph已保存的输入/等待证据先补业务确认，不为清空等待而执行新图段。

终结前核实完整owner/图段/模型退休和费用/工具/进程处置/逐文件/claim，准备受限原件及展示后再核实同一basis。最终事务共同提交等待与输入处置、唯一正式消息、cancelled/事件、claim释放及回执；未知或未退休对象保留claim。已回答/跳过问题和原审批决定保留，未消费intent不标settled；只有实际保存的原证据可以完成确认。

14项实际取消集成和2项架构检查最终全部通过（69.396秒，无skip），包括实际streaming SDK在途取消、真实Windows未启动进程的审批和处置失败重试、原输入确认故障窗口、暂停/问答、事务回滚、第二屏障竞争、外来owner拒绝及回执幂等。根strict57入口通过。B只读review发现的已保存输入误abandon窗口已修复，其input/consumed-question两个实际消费者通过15.802秒；最终无其他具体发现。

初次验证中projection源登记顺序和recovery_required直接到cancelled事件均被测试拒绝，修复后已完整复验。当前仍要求本进程保有原执行对象及图段；未派首段、旧owner/epoch、未知副作用处置、确定失败/截止时间、受管退出装配和public API继续下一轮，不宣称完整A6或G3。

### 第二十九轮：取得claim后尚未派发的取消

关闭的原coordinator在本机无operation/driver/segment，且同事务核实持久完整图段历史也为空时，可提供明确零driver/零segment事实。取消无需构造图驱动即可释放已取得但尚未执行的claim；存在任何历史/预留/unknown图段时仍按原owner规则核实，空实例不能替代历史退休证明。

新增实际service反例/正例及首段停止、历史他属、reserve到factory窗口4项定向通过，strict dispatch通过。首次新测试传入非法初始state，被既有identity校验先拒绝；改为合法identity后核实永久本机停止门。没有放宽任何执行或旧图恢复权限。

### 第三十轮：确定容量失败与终结专用图退场

RunFailureService仅接受原coordinator从实际图操作捕获的CONTEXT_LIMIT_EXCEEDED，先持久stop_reason并关闭原执行门；不接受调用者错误字符串，不写用户cancel_requested_at。原owner排空、费用/工具/文件/进程证据和两次basis校验后，原子提交failed、唯一正式结果、输入等待处置、事件和claim释放。取消与失败共用终结屏障/提交实现，晚到取消优先阻断failed。

GraphCoordinator新增terminal-only drain/事务核验/原回执确认。unknown图段保持原状；0026追加绑定原epoch/worker/segment/request和正式终态消息的不可变退场证明，释放全局图容量及生命周期账本屏障。严格退休和重放仍拒绝unknown，未知工具/文件/进程效果仍保留claim。checkpoint已保存但图回执丢失的输入保留APPLICATION_UNCONFIRMED，不伪造应用或新增图写入。

7项真实图退场通过；39项扩大回归中37通过、2项首段前取消旧消费者暴露strict标记兼容问题，修复后原2断言与7图边界共9项13.721秒通过。8项失败/23项SQLite/2架构共33项30.727秒通过，另晚到取消和真实input丢回执2项5.852秒通过；root strict60入口通过。独立review复现补偿事务存储失败未关health，现真实SQL反例及独立复验均通过，无剩余具体发现。详细边界和初始失败记录见failure-status.md。

仍未开放public控制/生产Agent调度；quiescent暂停确认、旧owner/epoch恢复、截止时间/预算等失败原因、验证采集与A7继续实施。本轮不计完整A6/G3或active desktop shutdown。

### 第三十一轮：原执行边界的暂停确认

RunPauseService复用原coordinator/model/tool owners，被动等待当前有界操作及其真实清理，不关闭永久执行门。最终事务重核原epoch/worker/generation、claim、完整settled图段和原模型退休/费用、工具/文件/进程事实及预算占用，0027共同提交不可变证明、paused和事件；确认不增加generation，旧确认不能覆盖continue或新暂停。

未预留进程计划保持原准备环境与审批，不因暂停start/dispose；已进入问题可接收回答但不恢复图。timeout或取消等待者不取消实际请求。unknown图/外来owner/未完成业务确认拒绝宣告paused。取消及确定失败意图后拒绝新pause/continue，但原幂等回执仍可读。

8项root/实际streaming SDK含继承回归66.465秒通过，实际Windows未预留进程1项3.151秒通过，新增unknown图/取消控制1项2.405秒通过。最后用例初次注入不存在的方法，修正为真实refresh_control后通过。扩大执行/图退休/失败/架构37项110.290秒、scheduler/SQLite29项11.235秒通过，root strict61入口通过。接点与限制见pause-status.md。

B独立review发现首个存储错误等待其他wait超时、故障只停止当前Run两项P1。现FIRST_EXCEPTION立即处理，HealthGate弱登记实际执行方并同步广播全体停止；取消的仅是passive waits，原任务和清理仍受持有。一个停止回调失败仍通知其余执行方且保留异常；健康恢复不重开原owner永久门。8项health/admission加真实SDK首fault共9项9.135秒通过，B复审无剩余具体项。扩大52项中51通过，1项旧取消测试假定可提交新pause；现明确断言拒绝并改用合法第二cancel命令保留终态第二屏障竞争覆盖。

修正的取消竞争与全部11项pause最终联合12项91.867秒通过；root strict61入口再次通过。B共享SQLite/HealthGate的OpenAI/DeepSeek双Run实际SDK两方向消费9.047秒通过，保留延迟close原任务、费用与双claim，healthy后原owner仍拒绝执行；来源/checkpoint为其明确fixture，不算完整root/G3。

公共控制仍未开放；旧owner恢复、截止时间/预算失败、生产调度与受管退出、验证采集和A7继续实施。暂停确认不补充尚未实现的active-time计时，不计完整A6/G3。

### 第三十二轮：绝对截止时间的原执行方安全失败

RunFailureService新增request_deadline_failure，读取固定run_configurations.deadline_at与受信时钟，保存原截止及首次observed_at；已有同scope容量原因不可替换，原回执重放不刷新时间。到期后关闭原执行方，保留暂停/问答/输入与费用事实，经既有两道屏障原子failed/not_run/正式结果/claim释放；取消优先。未到期、naive clock、错误epoch不写意图，不支持queued策略或自动计时调度。

12项真实双库/问答/回滚/身份用例64.062秒及1项实际在途SDK12.734秒通过，旧10项失败回归36.905秒通过。独立review实际复现迟到答案或等待协调已先写相同deadline stop_reason时失败意图被拒绝；现只允许相同原因接管并重核固定截止/可信时间，两个实际问题回归26.062秒通过，原model/checkpoint数不变。normal-import nonincremental strict通过。详细接点与残余范围见deadline-status.md。

本轮不提供旧owner/epoch退休证明，不开放public控制/自动Agent调度，也不代替预算计时及A7。下一步继续持久Retry-After消费与零派发历史的旧owner恢复接点。

### 第三十三轮：原请求绑定的 Retry-After 持久退避

ModelGateway 消费 B7807b71 的独立有界重试原件。仅对明确 codec 且同 Run 登记/hash/size/原 request/attempt/profile 全部吻合的提示计算退避，原件读取在 UoW 外、结算事务重核引用与原请求；Provider 返回值先断开可变别名，防止验证后替换证据。普通旧失败/partial 原件仍保持原行为，非法明确提示不能创建重试。

首次结算固定 retry_at=max(结算时间+jitter,受信接收时间+delay)，清理已消耗的等待不重新计满，原有效剩余等待仍进入现有保守 active_seconds。重建读取同一时间/引用；暂停、来源、取消、健康、退休和预算门不变，unknown 晚清理不重开派发。

18项新消费者51.507秒、52项旧Gateway/双Provider/codec/集成67.820秒通过，无skip。四个实际SDK用例初次从已停止driver直调被正确拒绝，改为真实GraphCoordinator/RunGraph路径后通过。A独立复核及四项关键复跑21.167秒通过，normal-import nonincremental strict通过。详情见retry-consumer-status.md。无付费请求、公共能力或全局计时扩展；新schema发布仍单独处理。

随后冻结2.3.0，仅新增model-retry-v1独立域；B确认schema稳定，A已完成生产消费。contracts.check以bd9db41核旧基线不可变，26份schema/OpenAPI/5份基线及138项测试全部通过。共享manifest记录当前已提交业务版本27；在制0028不计入本次发布。旧桌面/HTTP/事件版本不变。

### 第三十四轮：零派发历史的原 owner 死亡后接管

0028保存可信进程自捕获的不可变backend/worker身份及调度事务内的Run/epoch绑定。A消费C74ca5dd原root退出事实与B327bf0c实际图库路径和hold_absent_thread；持有同thread空历史门时重核真实数据目录/图库/业务库身份、原owner、claim、Run版本、控制及全部业务执行历史，CAS增加epoch并原子保存新绑定和回执。租约过期、空新实例或PID单独事实均不代替原身份核验；任何图/model/tool/wait/input-application历史、非零消费/预留及暂停/取消/截止仍拒绝该继续路径。

真实CPython子进程完成capture/register/schedule后被kill/join，新进程取得实际两个锁并恢复，保留原Run/thread/claim/输入/预算；通过实际GraphCoordinator/LangGraph启动新epoch，旧回调拒绝。19项全矩阵53.350秒通过，根独立接管/引导竞争/回滚三项8.041秒通过；补第二进程真实接管后再崩溃，epoch1→2→3及两回执不改，联合三项10.277秒通过。严格拒绝bool/float身份2.458秒通过，SQLite/实例27项、调度6项、架构2项均通过，root63入口strict通过。初始fixture/命令错误与精确边界记录见unstarted-recovery-status.md。

独立只读review无具体缺陷。旧未登记worker不能回填猜PID；复制/替换的数据文件、已有checkpoint的迁移、进程树未知效果、已暂停/取消旧Run收尾仍需后续协议。当前只是零派发内部恢复，不开放bootstrap执行/public控制，不计完整A6/G3/G4。预算计时、验证采集、受管退出和A7继续实施。

### 第三十五轮：原 owner 已退出且零执行历史的取消

UnstartedRunCancellation消费已有持久取消意图、可信原进程退出及原双库空历史。实际checkpoint absence hold覆盖原件发布和两次业务屏障；每次重核原owner、epoch/version、claim、控制和全部执行记录，原子提交输入处置、正式结果、cancelled事件及claim释放。不分配新epoch，不构造driver，不写合成图退休事实；原暂停/截止/输入和owner绑定保留。回执重放不重新探测或发布原件。

7项真实Windows子进程测试18.677秒通过，包括未取消/仍存活拒绝、暂停和guidance、截止后取消优先、真实graph reservation及孤立writes拒绝、实际Message写入后回滚及health恢复重试、原件I/O期间版本竞争。20项既有零历史恢复加2架构64.649秒、25项原owner取消/失败回归111.943秒通过，无skip；root64入口nonincremental strict通过。B独立只读审阅无具体阻断项，确认两个原件await至最终commit均持有实际空历史门、各业务屏障重新核实原绑定；取消await不释放claim，重试重新核证。具体证据见unstarted-cancellation-status.md。

该能力仅处置原本从未执行的已认领Run；任何已有执行历史和未知副作用仍保留claim。跨epoch既有checkpoint迁移、active计时、validation producer、生命周期组装与A7仍继续，不开放public控制或自动Agent调度。

### 第三十六轮：统一活跃时间及真实执行边界

0029新增显式monotonic.v1模式和每Run单一原owner计时区间，仅允许零执行/零消费历史加入。首个真实graph/model/tool reservation同事务开始，普通bounded段及实际retry等待持续计费；嵌套SDK/工具不另加一次elapsed，未来退避不预收。原纳秒高水位与budget投影原子更新，回滚不丢delta，重建不能以新时钟重置尚未关闭区间。已核实原等待checkpoint及三owner联合静止、同generation暂停或正式终结才关闭；answer/continue本身不开始新计时。

B独立评审复现工具已预留至物理claim间过限仍执行、重复begin回滚无限留anchor两项P2。本轮均已修复：物理claim/process start重核限额，not_started保留原预留；实际完成但超限保存success物理事实却不采纳，原结果不重放。每Run只保原事务锚及候选锚，close/rebegin整事务回滚仍恢复原open锚。核心24项36.349秒、两工具反例17.173秒、B六项独立复验31.775秒通过。

六项实际根图/SDK/问答/暂停/取消45.750秒、既有88项调度模型恢复回归262.576秒通过；最终新旧读取与全部边界15项114.305秒通过，无skip。根strict69入口通过；budget.updated仅在真实计量版本变化时发布。详细构造与失败记录见active-time-status.md。

本轮提供内部显式计量，不提供周期监管或在途预算自动失败；旧模式不静默换算，production调度/public control仍关闭。下一轮接自动唤醒、专用耗尽意图及原owner安全failed，再继续机器验证和A7。

### 第三十七轮：独立备份包只读校验

新增verify_backup内部能力，固定双SQLite和完整Run/catalog原件清单，校验closed manifest、实际业务DDL/迁移链、固定saver布局、integrity/FK、Run事件边界、graph位置及父/write闭合、每份raw/projection归属和hash/size。使用mode=ro&immutable=1且拒绝sidecar/unlisted/link/reparse/hardlink，核对检查前后内容与文件身份；不执行initialize、不反序列化任意checkpoint载荷。

真实SQLite backup/WAL及原件fixtures共32项27.897秒通过，无skip。根review补业务trigger删除而迁移记录完整反例，独立review补父链自环/双节点环与事件版本越界/倒退反例，均已修复。六项旧迁移回归及六模块normal-import strict通过；初始WAL/stat/authorizer失败与修正完整记入backup-status.md。

此结果只证明观察到的包内一致性，不证明可信在线捕获、私有ACL、原执行停止或可继续运行。导出写屏障、双库冻结/复制、恢复staging、升级与GC未开放；不会用该校验结果自动释放claim或执行旧图。原目录和用户数据没有恢复覆盖。

### 第三十八轮：原计时所有者的自动监管和耗尽终结

RunFailureService.request_active_failure仅从同一RunActivityService取得原monotonic区间，事务内测量并固定首次耗尽原因，不接受调用者时间。精确到限才写意图并停止原执行方；cleanup尾部继续累计但不替换原原因。现有双屏障提交唯一failed/not_run/正式结果并释放claim；取消优先，存储失败保留原执行对象和claim，回执复用不读新时钟。

RunSupervisor持有原loop上的后台task，按剩余active预算和固定deadline唤醒，独立于图是否继续派发。另持有settlement任务，清理等待不阻塞周期计量；取消被动wait不取消实际任务，drain超时重试原收尾，不重派模型或工具。首段前仅监听，不开始计时；真实reservation唤醒，已核实暂停/人工空闲不计active但绝对deadline仍适用。显式stop_and_drain只提供本机排空事实，不伪造终态或恢复许可。

新失败/监管13项50.085秒以及首段前/取消teardown等待2项12.663秒通过；旧失败/截止25项123.193秒通过，无skip。root70入口nonincremental strict通过。B独立cause实测验证精确限额、清理608秒与原600秒原因、篡改拒绝和无时钟重放；双SDK实际root消费者2项18.066秒通过。

B最终生命周期review复现显式teardown吞存储异常、共享health仍healthy的P1。现FIRST_EXCEPTION首故障先广播全部owner，再回收passive waits，原SDK清理继续持有。真实root/延迟SDK/第二coordinator/SQL错误反例9.458秒及B独立12.432秒通过；全部9项监管46.164秒和三个模块strict通过，B窄复审无剩余具体项。普通teardown取消/超时另经B8.766秒验证。初次测试command_id遗漏及该P1均记录在active-budget-failure-status.md。

本轮为内部实际监管能力，未激活bootstrap自动Agent调度、public控制或桌面active shutdown。既有checkpoint跨epoch恢复、验证producer/适用性和A7继续实施，不称完整A6/G3/G4。

### 第三十九轮：业务与原件存储写屏障

SqliteDatabase和LocalArtifactStore提供同进程canonical path共享写门。hold先拒绝新writer，再有界等待原writer退出；事务在取得门后才开连接，范围包含BEGIN排队/commit或rollback/实际close，预先构造的UoW不绕过冻结。原件raw/projection/catalog统一覆盖临时文件、fsync、发布、验证和清理。只读snapshot改为mode=ro，缺失库不因读取创建。超时/异常只释放本次hold，过期proof拒绝，其他owner的维护原因不受影响。

原7新+50旧存储测试共57项13.272秒，其中56通过、1项宿主不允许symlink而跳过；备份只读验证与计时回滚56项51.979秒全部通过。root review补连接close失败不能解除writer登记，真实wrong-thread关闭反例及B独立复验通过。B进一步核实已排队BEGIN的第二writer不会在第一writer提交后漏出屏障，已加永久用例；最终9项3.311秒通过，三模块normal-import strict通过，独立review无剩余具体项。

本轮是内部同步存储原语，不是完整备份/执行退休证明。实际执行静止、checkpoint全store屏障、supervisor停写、数据目录独占/ACL、整体导出及原子发布仍需后续Lifecycle组装；不能在事件循环里阻塞等待writer。B已确认下一步独立CheckpointBackupPort签名。具体限制见storage-write-barrier-status.md。

### 第四十轮：真实批准进程的验证采集账本

0030追加不可变验证请求、首采集和结果记录。受信组装在原审批前固定报告nonce/路径/argv；原reservation提交后采集输入与环境，第二事务重核原授权和来源后才允许物理启动。原物理ProcessFacts与处置后的effective结果分开，后采集处于原Gateway任务内且不占用已完成进程的executor期限；取消等待者仍等待原worker退出。

结果与原件在原工具结算事务共同登记，所有验证状态保持inconclusive。unknown树或输出写者不读报告，child环境差异、采样限制和不完整原因保留。单次collector候选及原件发布失败后仅原owner能重试结算，不能重新执行或换nonce。独立限额在启动前预留18份闭合文档容量；同scope重跑同时匹配完整canonical selection，子环境指纹原件单独登记。

15项真实Windows/HITL用例133.826秒、最终4项闭合/scope/候选重试48.107秒和18项原进程回归96.880秒全部通过。root独立再跑15项138.685秒无skip，根strict72入口通过；新迁移下32备份校验及2架构用例24.029秒通过。消费审阅指出的post限额永久卡住、scope同名替换和子环境原件闭合均已修复，详见validation-status.md。

本轮未决定机器passed或当前适用性，未修改Agent验收/公开API/生产调度；必要scope、来源有效性、重跑适用性与验证投影继续下一轮。A7已独立消费B f77ce0a的13项全store冻结用例；首次组合命令误写备份测试模块名，改为实际test_backup_verification后全部通过，不将其称完整导出。

### 第四十一轮：原监管任务的冻结与恢复确认

RunSupervisor.hold_updates只挂起已启动的同loop原watcher。维护准入已关闭后，原loop在真实边界核三owner静止、无外层或实际failure settlement、身份/lease和预算截止未到期，最后一次checkpoint提交后才ack。持有期间无周期写入，原monotonic区间不关闭。释放必须先撤三存储门，再等待原watcher实际补计量/到期处理确认，不改用户pause或移除维护原因。

10项新真实根图/双库和9项旧监管联合67.138秒无skip通过；B独立4项超时/取消、三门冻结5→600秒及paused期间deadline反例12.935秒通过，单watcher范围无剩余具体发现。首次测试用UoW读取冻结中的事实被正确拒绝，已改snapshot。normal-import strict通过，接点详见supervisor-freeze-status.md。

本轮不覆盖全局watcher注册、独立cancel/finalizer/已完成图段确认入口，不能推断整体Lifecycle已冻结。这些入口封门和全体owner枚举、私有staging、捕获及原子发布继续下一轮；production/public能力不变。

### 第四十二轮：私有备份暂存目录的原生创建边界

新增Windows私有目录原语，在原生创建调用中提交受保护DACL，仅授当前token用户和LocalSystem继承权限。逐组件使用原父HANDLE相对遍历、创建和返回句柄核验，拒绝外来身份、reparse、已有路径及额外ACL；不修改现存目录，不自动删除失败产物。

C两次实际FSCTL攻击证明单纯拒write/delete sharing仍可被FILE_WRITE_ATTRIBUTES绕过，现相对HANDLE方案和永久真实攻击回归均拒绝重定向创建。A独立审阅另复现UTF-16长度回绕及token读取失败叶句柄泄漏，已修并加入反例。最终15项真实Windows测试0.122秒无skip，模块strict通过。返回事实只代表当时目录身份/ACL，不是持续目录租约；尚未接bootstrap或整体备份导出，详见private-directory-status.md。

### 第四十三轮：缺失流结束证据的有界重试

B真实SDK消费者发现Provider长期使用MODEL_STREAM_INCOMPLETE，而Gateway白名单只含MODEL_STREAM_INTERRUPTED。现只补前者，沿用旧本地请求退休、原输入、持久退避、来源/暂停/预算重新准入；partial不能采纳或授权工具，非法协议码不扩入白名单。

A原30项中29通过，新断言初次误把保守fallback的unknown当failed，继而误认为重试expected_step_version不递增；修正这两项fixture假设后新回归及非重试错误反例2项2.379秒通过，模块strict通过。B四项真实两SDK/root消费者96.768秒无skip通过，包含真实partial failed、原费用/原件、重建复用和零工具授权；保留此前2失败/2通过记录。此修复不改变公开契约或付费请求授权。

### 第四十四轮：生命周期入口与原任务清单

HealthGate持有共享LifecycleGate，覆盖调度/控制/输入、图派发及旧回执确认、暂停/失败/取消/成功终结、零历史恢复和桌面退出入口。封门先拒绝仍在途操作；实际shield任务和尚未运行的桌面回调在排队前登记，只有实际结束才解除。原supervisor清单固定任务身份，外来子任务不继承维护权限，清单变化使原proof失效。

独立审阅复现零历史取消外层取消后artifact worker继续运行而absence hold已释放，现保留shield内层直到原worker与hold退出。B另复现confirm_retired/confirm_for_termination两个漏口，现已各自封门；两项原回执及一项原watcher嵌套failed消费均通过，关闭时业务/图库不变，释放只补原确认。原图cleanup仍必须由实际owner静止与图库屏障另外核实。

18初始门/根图/冻结、22桌面/监管/零历史、49控制终结和37输入/人工/调度回归均通过；11项7.890秒及B独立11项8.455秒通过。两Run原watcher清单测试首次缺第二Run静止证据而正确拒绝，按三owner实际检查修正后1.939秒通过；最终合并12项12.085秒无skip、根nonincremental strict74入口通过。详见lifecycle-gate-status.md。

这仍是A7入口原语，不是整体捕获或G4。下一步以实际data lease/all-owner清单、三存储门、私有stage和包校验装配；先撤存储门，再等待原watcher补计量确认，最后开放外部入口。未启用新的public控制、生产Agent调度或升级接口。

### 第四十五轮：原执行所有者的整体存储冻结

RuntimeCapture先原子关闭外部入口，再持有完整原执行owner/watch清单及维护原因。全业务库反向核对未知工具、未退休模型/图段、全部Run/claim，不能从空弱引用集合推断历史安全。原watcher确认静止后，由同一保留worker持有业务/原件写门，原loop持有B图库屏障；callback及copy必须等待实际完成，被动取消不会解除原任务。先释放三门，再等待原watcher补计量/截止确认，最后开放入口。

B评审复现获取watcher hold期间恢复失败、同目录错误图库及源存储错误广播过晚三个P1，均已修复。实际driver通过B1aba49c固定原saver路径/instance，捕获参数不能自证；无已核实driver绑定当前明确拒绝。源错误在退出冻结body之前同步广播，重复恢复失败不增加同一fault revision。A独立审阅另复现源原件目录移动的裸OSError漏口，现仅已绑定source路径的访问/身份错误归storage fault，不混淆目的地错误。

12项初次最终捕获23.851秒；补源目录真实rename和目的地正例后，14捕获+3实际图派发共17项30.876秒无skip通过。B三P1独立5.369秒及源/目的地两反例3.948秒通过。根nonincremental strict75入口通过。两扩大命令误列不存在模块导致loader失败，实际16项native/39项gate等通过但不把失败命令称全绿，已记录runtime-capture-status.md。

本轮仅提供可信原owner整体freeze callback和实际图库copy接点。业务copy、原件导出、manifest、持续私有stage/原子发布、restore/upgrade/GC及production lifecycle组装继续实施；不开放public控制或宣称G4。

### 第四十六轮：原生工具不可变版本升级

消费C89e3268/8b67ed5和Ae7e8864最终实现，发布read目录5、patch目录3、process目录2，进程handler_key同步由版本生成。旧五个ToolRef/definition_ref/digest、原catalog、availability/audit和结果读取保留；新版本默认禁用，Gateway执行绑定在查Run和预留前拒绝旧引用，不能以新代码冒充旧实现。旧冻结六工具wire不变，Git没有在本轮新增catalog。

三项升级测试20.810秒通过；包含真实登记/旧定义启用/新旧Registry独立解析、混版拒绝和禁publish的精确重装。16项catalog/真实批准补丁/迁移测试通过；同命令额外误列不存在模块导致loader错误已单列记录。历史migration18 fixture按原slot query和无managed timer构建，生产无降级分支。五生产模块strict通过。完整限制及C实际历史Git源码证据见native-catalog-upgrade-status.md，不重打桌面分发或开启public工具/控制。

### 第四十七轮：完整冻结备份包导出

稳定提交cb20b7f将原owner冻结、实际双SQLite复制、登记原件闭合、私有stage及原子发布接通。确定源故障优先于deadline/目标清理，目标失败不误关源健康；被动取消及原owner取消均保留实际copy和stage至退出。最新实现与失败修复证据见backup-export-status.md。B59 3cbefb4两家SDK/嵌套已回答暂停等待消费者和C51 edf18e2两执行工厂validation原件消费者均通过，未证明restore/升级或G4。

### 第四十八轮：工作台登记与持久发现

复用冻结Workspace/Session两个创建POST和Session列表，独立发布workbench-v1 WorkspacePage及2.4.0基线。真实bootstrap发布workbench.read/create，Windows原目录身份观察、受保护目录拒绝、生命周期与事务健康复核、稳定集合分页均已接通。迁移0031仅加Session最新Run查询索引，当前Run含终态、各页为同一读快照；重启拒旧游标。两个POST没有幂等键，不自动重试未知请求或按同名Session猜测成功。

6真实HTTP、18现server/observation与CLI、31查询/Windows/契约用例通过；最终0031迁移加10查询共11项4.220秒通过。根strict 82入口通过，契约27schema/6基线/145项全过。独立跨模块review无阻断，C确认最小消费形状。实际CLI创建后关闭并重开同库，Workspace/Session不丢失，不产生Run/模型/工具动作；首次测试类名导入错误及终态fixture缺正式结果已记录并修正。细节及交接见workbench-status.md。公开Run创建/控制、生产调度、active desktop shutdown、机器验证适用性、Git catalog、restore/upgrade/GC与G2-G4继续实施，本轮不声明A整体完成。

### 第四十九轮：创建时固定运行配置与精确重建

新增受信FrozenRunProfile/TrustedRunProfiles，创建须显式选择配置引用和精确provider/model/API profile；容量、计量、传输、工具别名/目录、图版本、验收与loop策略、四角色指令版本/hash随原Run配置同事务固定，无新迁移或公共域。原创建回执先于当前预设选择与观察；旧Run缺profile拒绝套用新默认。RunService接同一HealthGate/lifecycle，观察前后及最终提交核准入，真实存储错误广播原owner。

AgentRuntimeService.configure_from_run从原持久profile恢复四角色spec/exposure/instruction，配置中断后复用原exposure；direct configure同样拒绝换max_output/thinking/streaming和策略。真实未发送request_once关闭saver并重建服务后，保原input/step/settings，实际DeepSeek离线SDK只派发一次。独立review复现配置缺末次健康检查与存储异常不广播两项，已补角色/策略事务提交门和共享fault，并验证原件登记回滚、原claim保留、原Gateway关闭。

59项选定测试均通过：既有创建20、创建门5、profile11、排队创建6、既有facade10、新实际消费7。新消费5项93.229秒，root独立113.586秒复验；新增旧profile正常拒绝与策略提交竞态两项分别通过，后者首次断言误用ADMISSION_CLOSED，改核实际BACKEND_NOT_READY后10.015秒通过。根nonincremental strict83入口、最终两个配置模块strict通过。完整边界及初次fixture问题见run-profile-status.md。

profile只是可信配置，不是凭据或执行授权。本轮不启用public Run/生产图泵；下一步继续原owner调度、可信生成配置和活跃退出组装。当前只读/创建Workspace和Session能力保持既有范围，不宣称G2-G4或A整体完成。

### 第五十轮：启动前图库预检不修改源文件

消费B61 998764d的ReadOnlyPreflight，替换bootstrap直接mode=ro读取源库的路径。原图库lease覆盖检查和实际close；无WAL走immutable，有非空WAL只在副本由SQLite解释，hot rollback journal明确拒绝。外来布局/版本拒绝仍先于业务初始化和artifacts创建。所有源main/WAL/SHM/journal核普通私有文件，正常清理后才允许正式saver打开。

close失败强持原inspection、图库lease和DataDirectoryLease，ExitStack不提前释放目录所有权。6新+2旧预检测试6.731秒通过，真实入口握手/单实例/持久登记/安全退出30.286秒通过，模块nonincremental strict通过。B独立核资源边界无阻断，真实close失败/合法存活WAL两项1.659秒复验通过。详见bootstrap-preflight-status.md；无公共协议、新能力、恢复覆盖或安装态升级声明。

### 第五十一轮：原执行所有者的内部 Run 驱动

RunDriver从原持久profile和零执行历史启动唯一保留循环与预算supervisor；每个实际turn进入生命周期门，空闲等待不持维护特权。GraphCoordinator固定同Run原active adapter及最新stopped reader，提供实际prepared-step、停止边界和completion核验；被动取消保留读取任务并纳入capture/drain。真实重试只读原durable due，人工回答保留原intent且不绕过pause，正常完成/原取消/已授权失败复用既有正式终结事务。

独立review复现历史loop取消永久阻断drain，以及取消后原turn异常handler的源SQL错误未广播；现将执行结果与原任务排空分开，存储保护覆盖整个handled turn。A再复现同tick loop取消与已完成源错误竞争时引用被清除，现仅清成功turn；4永久反例52.737秒通过，保原异常、共享健康关闭和claim。原wait仍保留取消结果，不因排空成功改写业务终态。

20个新增用例均已分组通过：7原owner读取125.867秒；完整成功、原retry及被动wait取消3项；5准入/maintenance/输入竞争/原取消边界；4retirement；最后五请求问答链413.556秒通过，无skip。完成候选新输入竞争271.201秒通过。原图派发和lifecycle receipts各3项也通过；根nonincremental strict84入口及最终两模块strict通过。问答最终核实原暂停位置和answer intent、continue后仅一次消费/应用、5个accepted请求、唯一正式succeeded/not_run与claim释放。详见run-driver-status.md，无paid请求。

真实问答consumer先后暴露未启动child、已消费父interrupt及正常human返回误分类，由B67 9c79c0d/B68 dcdd294严格证明原namespace空历史、消费链和原分支写入后修正；A没有跳过读取器。941.276秒四项初跑中3项成功、问答失败；80.741秒、70.312秒两个后续窗口保留。366.076秒运行到reporter后超过300秒测试等待，改480秒后仍超时，总591.162秒；夹具首个drain断言又跳过其余原owner，导致saver活跃/临时目录锁和两个残留测试进程。核对命令后已结束残留进程，夹具改为原drain重试、所有owner清理后统一报错，不凭诊断超时提前释放lease。该问答语义用例现仅在启动前注入固定monotonic；生产模型10秒、原持久active预算600秒、实际asyncio等待和五请求/终态断言不变，真实计时/耗尽另有专项覆盖。

重试期间来源变化、完成候选遇新输入仍明确refused并保留原位置/事实/claim；更深ToolCycle的已完成Human历史传播尚未验收，本轮不声明完整审批工具闭环。公开Run创建/控制、可信生成授权、bootstrap活跃退出、机器适用性、旧执行owner恢复和restore/upgrade仍是后续门。独立架构检查补丁fa701b6已禁止plain ports导入langchain_/deepagents_包族，4项0.981秒通过，无新增依赖或实际违规；见architecture-port-status.md。

### 第五十二轮：已登记展示产物的公开只读列表

真实bootstrap发布独立artifacts.read并显式装配冻结listArtifacts，run.observe不隐含该能力。列表仅返回同Run已提交redacted_projection及原hash/size/source/rule；核source原raw归属、catalog身份隔离和完整元数据，正文继续由既有K6独立校验。HMAC游标绑定Run版本/事件及完整有序集合，未推进Run事件的登记、删除和rowid复用也拒绝旧页。单读快照、1..100条及现1MiB页界；全集合元数据核验有5秒SQL/Python工作上限，不返回超时部分页。

15查询+5真实HTTP新增用例由独立审阅62.260秒全部通过无skip、无阻断；5新HTTP加10既有观察/K6回归29.109秒通过。SQL authorizer真实源故障关闭共享health，查询超时/游标失效不误关门。三个生产模块nonincremental strict及最终增量strict通过。真实后端子进程握手、鉴权路由、单实例、安全退出和重启验证新能力，validation.read/run.control仍不声明。夹具raw登记顺序及重复发现测试类问题已记录，未放宽生产来源规则。

具体构造、fixture与消费边界见artifact-listing-status.md。无新契约、迁移、依赖或分发重建；C的正向安装消费将在稳定提交后独立完成。当前验证适用性、详细Diff语义、生成授权/公开Run、active桌面退出、restore/upgrade与A整体职责继续推进。

### 第五十三轮：原 Agent 执行服务的正式内部组装

AgentExecutionOwner以已登记BackendOwner、原saver/业务库/原件注册表、共享scheduler与HealthGate构造Source/Role/Human/Input/Tool/Model/Graph/Activity全套实际服务。显式start先核原profile、当前provider、精确native read binding及固定devflow-run-graph-v1/state3，再claim并强持原RunDriver；无启动扫描、默认模型、工具enable或提前secret读取。配置中断后保留原claim/epoch/driver并重试，最多64个保留槽只在终态与原清理完成后释放。

AgentRuntimeService可注入精确同对象InputService，解开组装环；Gateway构造时直接绑定原coordinator.verify_prepared_step，不再后置替换。模型原件经RunModelArtifacts同Run登记，凭据经完整原ProviderBinding与PersistentCredentialResolver解析，采用共享UTC时钟与唯一active计时。stop/drain保留原cleanup，区分本地排空与正式终态；源码存储错误立即广播，不丢原handle。RuntimeCapture新增两类精确owner绑定，原静止/全库未结算历史门保留。

8个新增真实组装用例已分组通过，无skip/paid：初五项119.397秒中4项成功；第五项误在同Session创建第二活动Run被正确拒绝，改独立Session后5.943秒通过。配置中断重试和实际模型结果登记/采纳/确认暂停/实际checkpoint备份两项41.396秒通过。末次4项40.428秒覆盖foreign InputService、释放时真实SQL故障和既有双Run/未知历史捕获；既有facade配置与架构5项4.133秒通过，最终真实SDK取消和终态slot释放40.719秒复验通过。首轮4项在新graph ID含点号的前置创建失败29.541秒，现固定合法ID，未放宽冻结契约。三个改变生产模块nonincremental strict正常imports通过；B窄review无剩余阻断并独立复验释放源故障15.567秒。

本轮不装配bootstrap/public Run生成或active桌面shutdown，不以固定profile或连接probe代替授权。用户已直接确定下一授权默认每Run原生确认模型、工作区和预算；C63已提供对应单Run边界评审。后续继续该持久授权与正式启动/API、实际active退出，以及机器适用性、旧owner恢复、restore/upgrade和最小观测接线。详细API/夹具/失败与边界见execution-owner-status.md，A整体目标保持未完成。

### 第五十四轮：原生确认的持久创建意图与原子回执

新增内部RunCreationIntentService与0032迁移，固定原BackendOwner/存储身份/native document scope、原request/key、完整profile/root/tool revision、所选消息有序快照及有效期。准备不读取secret、不派发；确认只接原digest和confirmation ID，重新观察目录后在同一事务核原owner/配置/来源/到期，消费意图并创建唯一queued Run、消息、输入、事件与原receipt。RunService提取不独立commit的创建核心，普通路径不能抢占intent原键或把既有Run事后认领。

resolve仅读原意图及精确receipt/config/input关联，过期、provider撤销和新backend仍可用保留scope/digest查询，缺回执报源完整性故障，不补建或猜current_run。unused revoke与confirm按原SQLite事务序竞争；consumed revoke明确拒绝，尚未冒充在途停止。原创建回执hash随消费固定，重复confirmation不得换ID，单次确认不能用于第二意图。旧数据库升级仅建新账本，不回填授权。

16新用例、31既有创建/profile/健康门、2迁移和4架构用例已分组通过，无skip/SDK/paid。新15项33.690秒，新增损坏document与原文件OS故障两反例均通过；既有31加来源修正一项共32项26.728秒。0031升级原数据无变化/零授权补造0.489秒。独立review复现原owner文件OSError不广播和损坏超限原件误当普通拒绝两项，已窄包装源StorageError并保永久反例。初次state/status同步窗口影响B72共享夹具、两次消息失效fixture假设及迁移graph ID假设均记录，不放宽生产约束；B72已自行改隔离稳定基线消费。

本轮未更改AgentExecutionOwner构造或原fixture，也未发布native dialog、HTTP生成grant、Gateway发送授权或active桌面退出。C67已独立关闭仅凭run.control创建retry Run的路径。接下来继续正式发送/撤销准入与可信main生命周期；B72另反馈unknown图本地drain和capture条件可能混用，需独立核验，不能将unknown改settled。详细API和验证边界见run-creation-intent-status.md；A全部职责及G2-G4仍未完成。

### 第五十五轮：未知图段的本地排空条件修正

B72原工作区嵌入数据目录被正确拒绝，暴露A53末尾误用capture_idle：unknown原driver即使停止也必须保留，不能按成功checkpoint压缩，因此本地shutdown永久false。现coordinator.shutdown_check在关闭后逐个重核全部原identity的既有terminal-only retirement；owner末尾用该检查替代capture条件，原model/tool及实际清理门不变。没有把unknown改settled，也不确认回执、终结、释放claim或授权备份/重放。

两新增真实root/双库/原owner反例与既有空owner、配置中断回归共4项44.659秒无skip通过；验证writer proof不全仍false，原proof完成后可重试true，原unknown事实/claim/handle保持且严格retirement/capture继续拒绝。初次22.694秒两测试误只计一段，实际start settled后advance unknown两段，修正断言，生产无额外放宽。两个生产模块normal-import nonincremental strict通过。详见execution-owner-status.md A55；零SDK/paid/公开能力变化。

### 第五十六轮：已确认 Run 的派发授权与原子撤销

共享授权读取核原配置hash、intent双向标记、consumed状态、原创建回执/输入及已登记backend/storage身份。原调度与图预留、模型最终发送、工具reserved物理claim和结果采纳/重试均核已消费授权；内部start不能绕过标记Run，新增start_confirmed拒绝未标记历史Run。已消费授权不因五分钟确认期限结束而失效，仍受原Run预算限制。

0033新增不可变撤销账本，不回填旧Run。RunAuthorizationService将原cancel receipt、cancelling与撤销同事务保存，提交后停止原owners；原创建意图与回执仍可读。queued且无原执行历史时复用抽出的桌面取消事务，一次写正式cancelled/输入处置，不制造epoch/claim/driver；schedule先赢则沿原cancel流程排空。完整结果/费用/原清理保留，撤销仅阻断新执行和采纳。新backend只能复读原撤销回执，不能借此接管。

20新增用例已分组通过，无skip/paid：11真实授权账本、4实际SDK/Windows Gateway发送与采纳门、3取消事务组合、2真实0032升级。最终既有65调度/桌面/model/tool回归和新增scope/version测试在167.214秒组合全过；该组合额外history反例初次试图降低epoch被原trigger拒绝，改只错标queued后3.846秒通过。16原creation intent回归27.354秒通过；8项损坏回执/事务/架构3.007秒，10改变生产模块normal-import nonincremental strict通过。

B窄审复现原cancel receipt合法JSON为[]时TypeError未广播P1，现统一形状/绑定/字节核对为StorageError，B独立1.255秒复验关闭。初次artifact fixture缺store/目录、同Session创建legacy冲突、完整配置多出Run字段，以及SDK关闭前误当Provider完成、无效JSON注入被SQL拒绝均保留在run-authorization-status.md，未放宽原执行/费用/存储规则。

本轮仍是原native caller的内部接点，不发布对话框、HTTP生成授权、run.control、bootstrap活跃退出或安装态生成能力。后续先按B74 e374a3d锁定显式LangChain adapter与同对象计量，再继续可信main授权/公开生命周期组装；旧Run不静默切换模型适配器。机器适用性、已执行旧owner恢复、restore/upgrade及A整体职责仍未完成。

### 第五十七轮：显式 LangChain 模型适配与同对象计量

消费B74 e374a3d和B76 5e277fd，只有原持久profile精确adapter_version=langchain_models_v1时由GenericModelDispatch选择ChatOpenAI/ChatDeepSeek工厂。旧profile保留原SDK，缺包/版本错误不fallback；准备与最终发送使用同一实际Provider投影器及原请求计量。发送前核原transport类型、流模式、capture和两层HTTP身份；先通过纯校验才分配外部HTTP资源。新增固定原inner的发送与清理所有权，替换后拒绝派发且仍关闭原连接一次，重复关闭加入原cleanup。

agent依赖精确新增langchain-openai1.8.7/deepseek1.2.1，lock仅增加两集成及tiktoken0.14.0/regex2026.12.6，既有版本无变动。CI加入B的61项共享runner，strict入口包含两候选模块；uv lock/sync成功，无新冻结schema/公共能力。共享dirty tree的uv build仅包构建smoke，不作为不可变安装或分发交付。

新增5项runtime和7项实际Gateway消费者，按变更范围分组验证。四个Provider×stream/nonstream组合初验32.568秒；旧SDK选择及多层替换初两项12.889秒。最后原inner清理修正后，5 runtime59.101秒和3 Gateway binding50.355秒无skip通过，覆盖不恢复替换指针、零credential/HTTP发送、原对象一次close且替换对象不被close；四个正常组合最终75.684秒全过，12个新用例均已验证。既有SDK重试/复用与架构5项13.010秒通过；B76当前共享锁环境61项25.346秒及6新增Retry-After7.921秒直接复用，不重复计为A新增。三个生产模块normal-import nonincremental strict通过，B两轮窄review无剩余阻断。

原Gateway测试使用实际来源、嵌套ModelCall图库、角色解析及原续接/20tokens/重建复用；只曝光native tool，没有物理工具执行，不等于完整AgentExecutionOwner或G3。首轮fixture读错role_tool_calls表已改实际role_tool_mappings；初strict缺transport协议类型缩窄已修。独立检查新增inner替换和清理跟随可变指针窗口均有永久反例。具体命令和最终验证见langchain-dispatch-status.md。

本轮没有paid请求、默认模型变更、凭据读取或桌面重打包。用户已确认逐Run原生确认模型、工作区和七项预算，接下来继续可信main授权/公开启动控制及原owner桌面退出；机器验证适用性、执行过的旧owner恢复、restore/upgrade、L接线和A整体目标仍未完成。

### 第五十八轮：原执行所有者的桌面退出桥

新增内部ExecutionShutdown，DesktopLifecycle显式绑定原AgentExecutionOwner、业务库/health/lease和原服务族。一次退出请求先事务保存原GraphIdentity绑定的取消回执，再停止原执行入口、等待原turn/supervisor/settlement，沿既有取消服务完成正式结果与claim释放。未启动queued复用原事务；缺原handle的已执行历史只保存停止意图并拒绝关闭。最终回调之前反向检查全库活跃Run/claim、图和模型退休、工具/文件/进程未知事实、预算预留和open计时，不能用空registry证明安全。

被动超时/取消保留原SDK清理和终态出版；单次POST后的finish持续跟随原pending任务，完成后状态可查询，无需第二次退出请求。计划但未reserved调用先由原Gateway记录not_started，再做最终退休。最终close与退出证据线程另由唯一原task保留，外层重复取消也join，不重复关闭资源。RuntimeCapture接受精确同owner的空闲退出桥，未实际建立图库绑定仍拒绝捕获。

15新真实组装消费者与5既有DesktopLifecycle/8桌面协议共28项最终176.072秒通过，无skip/paid。覆盖实际一请求planner问题、确认暂停、原capture、退出撤回而不resume且checkpoint/writes逐行不变；在途SDK延迟close、partial startup、计划未执行处置、事务回滚、原receipt损坏、原callback/evidence线程取消与历史业务拒绝。三个生产模块normal-import nonincremental strict通过。固定计划用例只隔离proposal verifier以验证取消次序，不冒充完整审批工具链。

独立review修复四项候选缺口：full drain早于planned处置、首次被动超时后状态不能自动完成、外层取消丢最终close/证据worker、历史IdempotencyConflict被误判为storage fault。49.219秒四新增与73.537秒原active/pause已先通过；23.384秒组合中三通过，第四个fixture错误期待零driver也可capture，已改保持拒绝。首question83.822秒已走到正式取消，末尾测试误查resume表run_id列，改精确question_id后最终全过。初次paused排队schedule前置拒绝及类型集合推导错误均留证，未放宽生产门。

交接API、资源顺序、原失败与实际边界见execution-shutdown-status.md。本轮未改bootstrap/public生成与分发；下一活跃组装必须在false/unknown时继续持有原store/probe/目录lease，不能让ExitStack提前退出。C无需重包当前内部桥。每Run原生确认、公开启动/控制、机器适用性、旧执行owner恢复、restore/upgrade、L接线和A整体目标继续实施。

### 第五十九轮：原生确认 Run 的单次内存凭据

新增RunCredentialStore，原scheduler/BackendOwner/意图服务精确绑定。只有已消费且原回执闭合的queued/epoch-zero Run可以一次安装SecretValue；4096 ASCII上限，完整Provider配置核验，最多64个原槽。现有command_receipts只存intent/digest/scope/confirmation、Run/profile hash及随机内存身份，绝无secret值或secret hash。安装失败保留原创建回执，重建内存后持久安装回执阻止迟到重装，resolve/confirm replay不派发。

AgentExecutionOwner显式二选一接收原secret_reader或精确credential_store，不fallback；缺内存时在claim/driver之前拒绝。实际解析仍经BoundModelCredentials与PersistentCredentialResolver前后当前配置核对，并重核原Run授权、完整dispatch profile和安装字节。同credential_ref不同Run持独立秘密；取消/源fault先永久禁新解析，延迟SDK关闭期间保留原引用，实际本地排空/终态handle清理后才释放。释放引用不宣称JS/Python/SDK字符串已物理擦除。

首8个新真实SQLite/注册Windows owner单元与3实际原AgentExecutionOwner消费者整轮11项40.046秒全部通过，无skip/paid。覆盖单次安装/丢内存、scope/confirmation/大小、同ref双Run、profile替换、取值后配置撤销、损坏回执同步fault、安装commit回滚、已schedule拒绝、缺内存零claim及queued撤销。实际一SDK请求在原transport close屏障下取消被动等待，保blocked槽与claim，原close一次后正式cancelled/清空槽；SQL与原件无秘密/秘密hash。旧构造及架构6项12.825秒、两生产模块normal-import nonincremental strict通过。

独立review另以实际SQL合法但语义损坏的provider v2端点复现ValueError未广播（2.162秒）。已在本轮持久配置前/后检查窄转换源StorageError；正常合法版本变化/撤销仍CredentialBindingRejected。补安装前、取值前、取值后三个永久反例，加正常撤销控制4项9.483秒通过；独立原窗口2.948秒复验关闭，无剩余具体发现。本轮共14个新增用例，不改B的通用resolver。

首7项10.824秒通过；初两集成20.497秒中一通过、一处仅误把driver本地stopped当业务cancelled，改分别核原driver与持久Run后两定向26.883秒通过，最终整轮保持生产取消语义。细节和命令见run-credentials-status.md。

C只读核实当前可信本地威胁模型允许复用现main-only认证loopback HTTP，暂不新增fd4；HTTP凭Bearer认证，不误称逐请求HMAC/OS peer binding。本轮先交付不可缺少的原Run凭据能力，仍未发布secret route/独立generation schema或装配bootstrap。后续专用原生确认协调器必须保留实际worker，confirm commit后无论start/回包失败均只读原receipt，不自动重新取env或续跑。公开生成/控制、实际安装态active退出、验证适用性、旧owner恢复、restore/upgrade、L接线与A总体目标未完成。

### 第六十轮：原生生成协调器与独立 HTTP 契约

新增GenerationService与GenerationApi，精确绑定原owner/intents/memory/shutdown/DesktopSession。四个固定POST负责prepare/confirm/resolve/revoke，独立desktop-generation.v1能力；2.5.0只增领域schema，旧冻结文件不变。外层当前桌面实例与原intent的BackendOwner实例分离，摘要固定原来源版本/hash、root/profile/catalog/七预算；main不拿裁剪摘要重算完整intent hash。

确认先登记不含秘密或秘密hash的receive回执，再join原confirm线程、安装原Run内存凭据并start_confirmed。实际任务由owner强持，丢回包或取消被动等待不丢原worker；同意图重复/迟到secret拒绝，重建服务也不能重新安装。状态保留历史创建receipt和顺序观察，started不等于SDK已发送/Run完成；超时后main只resolve且保原attempt latch。撤销未消费意图用null版本，已消费必须当前getRun版本，撤销提交不冒充排空。

owner新增最多8个原控制任务，capture拒忙，退出先封门并在控制排空后重新库存，覆盖确认线程退出时晚提交queued Run。server沿原鉴权/Host/Origin/framing/16KiB限制，秘密1..4096非空格ASCII、响应256KiB；请求repr隐藏body/token，错误固定且不回显。API运行时类仅TYPE_CHECKING导入，元数据server不因此拉入Agent/SDK。真实源fault立即广播，业务冲突仍原分类。

25个新用例已分组通过无skip：首5服务66.989秒；2真实socket+12契约10.679秒；4控制/退出26.961秒。最终回执confirmation一致性4.507秒、真实confirm commit后shutdown保worker且不安装6.309秒；旧desktop/server合并24项56.063秒，相关旧shutdown5项23.387秒。最终六模块normal-import nonincremental strict通过；四架构0.611秒；28schema/7baseline/157契约测试3.875秒通过。初fixture prepared/revoked错误携Run及直接修改consumed intent被原trigger拒绝均记录于generation-status.md，最终改为损坏receive receipt，不放宽业务约束。

C候选静态消费评审确认字段足够，四项客户端解释已纳文档；不计安装验收。本轮无真实secret/paid/新依赖/分发，bootstrap仍不声明generation或run.control。下一交付优先可信Provider配置与main确认/原active组装；验证适用性、旧执行owner恢复、restore/upgrade、L业务提交后接线及A全部职责仍在目标内。

### 第六十一轮：显式桌面执行组装与原资源退出

run_desktop新增显式受信Python DesktopExecutionOptions，核已有持久Provider/profile、固定图版本、workspace_read能力、精确native read定义和binding后，组装原BackendOwner/scheduler/intents/内存凭据/AgentExecutionOwner/ExecutionShutdown并声明desktop-generation.v1。生命周期先reconcile再一次绑定同loop/数据库/health/lease的空闲执行所有者。默认CLI、startup wire和已安装普通入口保持原元数据能力，不从renderer设置推导profile，不自动登记目录或继承Provider环境秘密。

取消外层bootstrap会向原应用任务请求退出并持续join。原确认线程晚提交queued Run纳入第二次退出盘点，禁止退出后的凭据安装和模型发送；原SDK close未完成时持续持有claim/store/双lease。wait_shutdown返回不代表安全，必须核无active Run、全部drain严格true与持久证据；false/unknown保持draining HTTP和原资源，允许同退出ID显式重试。逆序关闭在首失败处停止，实际失败回调和依赖lease强持；失败已结束的close task可重试，已完成本地关闭但证据SQL失败时复用原DrainFacts，不重复关闭。

本轮新增9项永久回归均无skip/paid：3实际bootstrap socket/原SDK用例及原配置损坏1项最终45.738秒；5资源生命周期11.575秒。默认实际CLI/图库预检/架构与初3资源用例合并10项11.279秒，旧桌面运行时及原close/evidence取消7项12.025秒通过；最终4生产模块normal-import nonincremental strict和diff check通过。原配置损坏由B独立7.034秒确认StorageError同步共享fault/slot blocked、零HTTP/handle。

独立review实证两项修复：旧AsyncExitStack在saver拒close后仍释放目录lease（2.735秒），以及原close失败task使同ID永久不能重试（5.990秒）；永久反例均通过。初测试直接导入fixture TestCase导致额外发现8旧owner用例，11项110.972秒全过；已改模块alias并单独复验本轮4项，额外发现不充当新覆盖。未重复长四角色/五请求链。

API/原资源次序/失败记录/fixture见desktop-execution-status.md。C74 3e5d3a5的main生成client/broker可消费该组装，但可信Provider登记、正常安装启动选择和原生对话框实际接线仍待下一轮；本轮不重建分发、不开放run.control/validation或新工具。机器适用性、旧执行owner恢复、restore/upgrade、L提交后事件与A总体职责继续实施。

### 第六十二轮：桌面模型配置与固定 Profile 的持久登记

新增内部DesktopProfileRegistry及0034迁移，将非秘密Provider配置、固定只读profile、当前head/audit和原key回执同事务提交。一config_id对应一model choice，修改产生新不可变version；显式openai/deepseek派生原协议，不按hostname/探针推断。最多64个未撤销选择，历史与撤销记录可独立分页读取，原回执在后续更新/撤销后保持。任何非终态Run引用该配置时拒更新和撤销，普通CAS/容量/in-use为业务拒绝，持久来源损坏同步共享storage fault。

纯preset固定LangChain适配、原三个native read工具及workspace_read能力、四角色原指令hash和有界循环/容量策略；这些是明确的本地估算和上限，不冒充供应商容量承诺或machine passed。snapshot核精确原目录/实际登记/当前Provider和完整profile字节；有效旧策略仍可历史读取，当前策略不匹配明确拒绝，不重写旧Run。RunCreationIntentService增加受信可选loader，仅新prepare读取当前选择，原key先复用；confirm仍只重核意图原版本，已消费回执不调用loader。

首30新增用例已分组通过无skip/SDK/paid：6纯preset19.600秒；10registry首轮9通过48.609秒，缺head反例先被原retention trigger拒绝，修测试故障注入后4.069秒通过；回执/CAS两项9.216秒通过。4真实Registry/IntentService/双库/Windows原owner29.781秒，新增queued引用阻止修改1项6.390秒。9新存储组合/升级与7旧配置测试共16项4.057秒；0033→0034全部旧表行不变、无自动回填。旧profile/创建/原意图/架构37项69.408秒通过，4改变生产模块normal-import nonincremental strict通过。

B独立审阅3.625秒复现P2：snapshot以SQL先排除revoked非空值，让非法时间戳跳过校验且health保持healthy。现snapshot与注册容量计数共用stream原head校验，再排除合法撤销；新增永久实际SQL反例验证源fault/注册零写，三项定向11.900秒通过。最终完整11项registry48.004秒全过，4生产模块normal-import nonincremental strict通过；末次仅补stream重构后的list显式类型注解。A62新增总计31项。

B对原P2独立复验1项3.644秒通过，确认两个入口源fault及register零写，窄review未见剩余具体问题。当时收到整体接续安排，后由用户纠正为A1/A2并行分工；整体停工安排已撤销，当前归属见session-a-parallel-plan.md与superseded交接说明。

初preset测试原件发布方法名与intent fixture service辅助方法遮蔽均只修测试；未放宽生产条件。接口、分页/回执语义、固定策略和失败记录见desktop-profile-status.md。本轮不发布配置HTTP域，不在默认CLI激活generation，不读环境/vault秘密、不编译前端设计会话在制路径或更换共享分发。下一轮继续认证配置交接与安装启动选择，C74原native broker继续按精确ProviderBinding绑定；每Run原生确认、机器适用性、旧owner恢复、restore/upgrade、L接线及A整体目标仍未完成。

### 第六十三轮：配置 HTTP 与显式只读 Agent 正常启动

按已纠正的A1/A2并行分工继续A1主线。新增DesktopProfilesApi和desktop-profiles.v1独立域，2.6.0只增加一个schema、不修改旧公开契约。七个固定POST提供register/revoke/两个原回执resolve/get/list/history，响应区分原历史回执与当次版本状态；请求16KiB、响应256KiB、最多50条按完整记录和最终游标字节分页。响应策略取原持久值；当前注册仍固定原只读preset，新prepare核当前完整profile，历史记录不被升级或当作授权。

普通CLI新增显式--desktop-readonly-agent，必须叠加原--desktop/--data-dir/--owner-fd 3，默认元数据模式不变。只启用打包read@5三工具的初始disabled revision1，后续禁用/撤销不覆盖；证据先提交、三个availability再同事务生效。空注册表也能装配原BackendOwner/AgentExecutionOwner/GenerationService/ExecutionShutdown，声明profiles与generation；main登记配置后原新prepare动态读取，无需重启原owner。动态API工作保留在原spawn_control及真实thread worker内，取消/退出/capture不遗失可能提交的操作；active配置更新/撤销仍原事务拒绝。

新增30项已按变更范围分组验证，无skip/真实secret/paid：14契约；6原API实际SQLite/socket71.673秒；3只读启动策略37.819秒；3实际Node fd3+Python CLI子进程/HTTP20.456秒；1动态完整bootstrap/SDK取消退出23.712秒；后补2分页与1历史HTTP反例。动态用例从空配置开始登记/prepare/confirm(fake)并发真实LangChain离线请求，active更新/撤销均409，重复取消保延迟原close/claim/lease，放行后唯一cancelled/not_run、一次请求关闭。初53.675秒用例仅最后断言误查非SQL validation_status，已改RunQueries；所有原过程及失败保留证据。

C独立发现50条合法长endpoint超256KiB误422，实际HTTP/SQLite 51heads+50versions分页21.426秒通过；其后49条cursor49为262143但null为262145的页尾窗口也补入永久反例，48+1无丢项，0.257秒及C独立0.243秒通过。独立review再复现合法旧timeout59误全health storage_fault（3.507/3.892秒）；响应当前常量改为原值范围，当前snapshot仍拒策略漂移。14契约+历史/页尾16项7.407秒通过；补强当前version2健康且version1历史可读后，历史定向9.907秒通过。其余独立ownership/CLI审阅无确定剩余项。

旧server/architecture/desktop资源20项16.424秒，六生产normal-import nonincremental strict通过；最终29schema/8baseline/171契约5.358秒全过。初availability证据未提交、CLI测试CRLF/自管道/503/列名和bulk placeholder错误均记录并修正，未放宽生产门。接口/命令/完整范围见desktop-profile-api-status.md。A1已给A2保留0035迁移及独立新版目录整合位置，未编辑A2工具/目录代码或依赖锁。

下一由C基于稳定域接main明确Provider选择/精确环境映射、固定启动枚举和C74逐Run原生确认；本轮未改前端在制文件、未重包共享分发，不把Python/CLI证据当installed native dialog验收。公开普通run.control/HITL、机器适用性、旧执行owner恢复、restore/upgrade、L接线与A全部职责仍在目标内。

### 第六十四轮：原生确认 Run 的同身份控制入口

新增DesktopControls与六个冻结v2 POST，显式原执行组装声明run.control，默认元数据启动保持不开放。原生确认/BackendOwner/当前epoch和原handle约束新写入；暂停与取消的完整公共回执在原命令事务中保存，guidance/answer/approval复用原服务回执和同事务准入钩子。HTTP只通知原driver，取消由原owners排空；queued取消不创建driver，202不代表已停止。run.recover与新Run retry不从该能力派生，C76已独立收紧恢复门。

已通过且不重复的验证：adapter/scheduler/human28项25.586秒；原question暂停后回答不resume、取消及终态原回执复用1项88.351秒；正常Node fd3/Python CLI三项56.352秒；实际bootstrap/socket暂停/继续/取消、延迟SDK close保claim与终态旧回执1项53.570秒；server/architecture15项12.949秒；原inputs/authorization25项55.000秒，均无skip。九改变生产模块strict已过，最终修复后的复核待收尾。C77 c84c812静态消费确认六route/header/status兼容，明确HTTP实际16KiB请求/4MiB响应，不以客户端64KiB表单上限承诺后端接收。

用户已要求全部bug修复集中到专门会话。本轮queued epoch、原测试Run筛选、动态答案ContractError与持久回执分类、内部/公共命令键碰撞均由bug修复会话完成，A1保留功能集成与验证。B实测duplicate-member持久JSON被错当422的11.408秒窗口已由永久反例关闭。另新增两生命周期用例首跑22.806秒，因run_result字段猜测与fault后drain成功假设失败，连同cleanup辅助异常一并交修；最终2项33.644秒通过，fault仍false/保claim，不改生产排空条件。

修复后的queued/权限/source三项34.440秒，internal键碰撞10.036秒通过；原question再次82.567秒通过，后补动态错误答案保持healthy的最终版本64.326秒通过。delayed-close SDK单例先在首次HTTP前90秒超时（总115.427秒，原因未定），同代码/原时限串行复验42.104秒通过，实际原Run claim/费用/关闭及历史回执均核。全部8个core用例在对应定向组与未受影响旧组中通过，不宣称最终一次全组合运行。最终9生产strict和scoped diff通过，所有A64命令结束；首失败与精确来源hash保留desktop-controls-status.md。本轮22新增用例，公开approval仅adapter和既有Human账本证据，不冒充新patch端到端。

不改旧graph/profile、A2工具目录或冻结契约，不读真实密钥、不付费、不重建共享分发。B89 ccca184组合图仍是显式候选，后续需原retry事务回执与新profile消费；B88观察/暂停缺陷由bug会话独立处理，不能把本轮API通过记作修复。A全部职责仍未完成。

### 第六十五轮：原重试决策账本与显式受控图组装

新增ModelRetryService，复用command_receipts保存wait/ready/superseded原决策，绑定完整identity/prepared/outcome、原reserved checkpoint、attempt请求/结果和local retirement。相同位置重入复用原决定，后续checkpoint重核旧回执；等待只读轮询，不重复写wait。明确来源失效同事务标记旧step并保存superseded，沿原ModelCall返回input_sync；ready不预留/发送，最终Gateway仍独立重核。暂停、停止、撤销、预算不足或无法证明的来源不被当作失效。

AgentExecutionOwner仅在不可变profile明确选择devflow-run-graph-controlled-v1/state5时组装B89 ccca184，原runtime/source/model/saver/driver全部复用。原active coordinator与adapter核retry_gate完整持久step/outcome、dispatch origin、无pending/failure并在读取后再次核原owner，事务再比对reserved位置；旧request_once共享读取helper但保持原语义。默认desktop只读preset、旧Run/图/profile、工具目录、迁移与依赖均不变。

修复方已释放文件和全部命令，A1核对九个最终源码/测试SHA256一致并接收24个不同定向用例：九receipt17.014秒；两实际Windows BackendOwner/AgentExecutionOwner/双库/离线HTTP125.986秒；两registered source用例分次通过；三active retry gate与八旧prepared gate全部通过。最后source-plan与due-owner两项96.092秒，补原saver读取后owner变化拒绝。实际owner覆盖有界wait、同step到期重试、pause/guidance未到期失效、确认输入后fresh planner与原取消。最终五修复生产模块normal-import nonincremental strict通过；A1兼容两owner16.591秒、四architecture1.230秒、四Gateway7.628秒通过。没有把含source失败的首次组合声称为整组通过。

原Session占用/tuple codec/PauseCommand测试错误，以及193.664秒实际owner两失败、source combined超时和SQL故障注入违反约束均保留。owner夹具曾与retained poller争用stopped reader，现观察原driver已完成读取，90秒等待与SDK时限未增加。source注入仅在rollback事务内移除守卫，生产trigger未改。正向plan/evidence失效证明、严格原回执和active leaf缺口由既有专门修复任务闭合；B最终窄静态review无确定新增阻断，不冒充全量独立审阅。完整命令/原失败/hash见model-retry-resolution-status.md与bugfix-a1-a2-results.md。

用户最新规则已写bug-list-a1-a2.md：简单局部bug直接修，复杂bug入清单，后续不直接发给bug修复聊天。A-BUG-006至010及关联B-BUG-002按证据关闭；A2独立34fce81的B88修复不计本轮覆盖。无真实密钥/paid/新public或G3声明。下一仍需显式正常profile发布、A2工具/验证接点整合、旧执行owner恢复、restore/upgrade及L事务后接线；A总体目标继续。

### 第六十六轮：正常只读入口发布版本化受控图

新register与显式CAS配置更新生成desktop-readonly-v2/policy1，采用A65 e0d9278的controlled-v1/state5；原三个read@5、workspace_read、LangChain及原容量/输出/计时策略保持。内部builder只接受精确v1/v2，snapshot从原持久policy重建并逐字核验；旧v1继续原图/state3，原receipt/intent/Run不迁移。原配置更新仍受非终态Run引用阻止，新版本不替换旧确认里的profile。DesktopExecution原受信组合同时接受精确两种graph/state，不扩大工具能力。

25项preset/registry/intent192.038秒，五项真实profile HTTP、Node fd3/CLI注册准备重开与动态bootstrap/offline SDK103.477秒全过，无skip/失败测试尝试。三个新永久用例覆盖旧policy及unknown拒绝、旧登记重开零写到显式CAS升级、旧意图服务重建后仍确认原profile。动态组装核实际Run为controlled/state5，一次原SDK发送，active配置变更拒绝，反复cancel下原close阻塞保claim/双lease，释放后唯一cancelled。三个生产模块normal-import nonincremental strict通过，A65长retry矩阵直接复用未重复。无独立外部全审阅、安装Electron或paid声明；详desktop-controlled-profile-status.md。

本轮收尾时核对用户在bug修复BC中的原始新要求：点击发送直接启动，不再逐Run原生弹窗；人工审批在输入框上方；生产不设七预算，仅最大loop次数可手动配置；复用现有多供应商和API Key。此要求覆盖旧确认UI与生产预算方向。A66仅交付当前旧预算契约的版本化图发布，不冒充loop-only；下一A1负责新的真实执行限制/创建与观察wire，C负责send/UI/vault，B提供图计数与明确Provider支持。不能以隐藏表单、示例额度、极大值或假deadline宣称无限预算；旧Run仍保历史模式。其余A职责继续。

### 第六十七轮：显式执行限制共享接口

用户直接选择最大loop按逻辑推理轮次，原step失败重试不重计；B97 baea127提供typed准备/limit静态门设计。新增run_limits.py，schema1精确保七预算和deadline，schema2以execution_limits={mode:loop_only.v1,max_loops}、budget字段缺省、deadline_at/SQL累计列NULL表达新模式；严格类型、原config hash/Run ID/SQL投影一致性检查，混合/缺失不视为无限。新RunLimits不发执行授权，require_time/deadline_exceeded与invocation_deadline供原owner使用；新调用按技术timeout固定deadline，旧调用仍原deadline字节。scheduler三处读取已消费，旧创建仍仅schema1，因此本轮未开放loop-only Run或变更冻结wire。

初7项13.622秒、接scheduler后33项28.962秒全部通过无skip/失败测试；2生产normal-import nonincremental strict过，helper纳正常检查列表。实际SQLite旧Run读取零写、源hash/JSON/投影损坏、严格数值、调用timeout及原调度/创建并发回滚均覆盖。SQLite单行探针初因PowerShell引号失败，修正内存probe后仅证明可保FK/rowid的drop/readd方向，不冒充迁移验收。subagent两次正文为空未工作，不计独立review。精确接点/后续7项在loop-only-execution-status.md；0036留A1，0035保A2。无真实密钥/模型/新public/分发。下一需生产存储迁移、无上限active accounting/attempt序号、原step计数receipt和typed图limit、创建观察wire及A2/C接线，旧Run不迁移语义。

### 第六十八轮：保留历史的显式执行限制存储

集成A2 cd4a0ea的0035原SQL及其真实升级消费者，SQL blob精确为bb3b071e7d7b69468a8f3aebc5f2e4bac9ec9211；只导入存储，不启用observe目录或复制A2生产Gateway。消费者固定34到35范围，原精确DDL断言不受后续迁移影响。新增0036以原事务内TEMP保存、DROP COLUMN/re-add恢复最后列及原守卫，保父键/FK启用、原顺序/rowid/配置字节/计时总量。budget/deadline空值对只允许显式schema2及精确loop-only字段；active limit为空也需原有效新模式和claimed running身份。没有使用writable_schema、关约束或新ALTER COLUMN语法。

三个新limits升级7.435秒、三个实际Windows读取/审批补丁/进程与验证历史38.089秒、47旧SQLite与活动计时55.960秒，合计53项全过无skip/失败测试。永久反例覆盖全部旧表逐行/rowid、migration history、FK/quick_check/backup布局、原timer升级后继续、重复初始化及列重建中断完整回滚。显式SQL新模式夹具仅验证存储/调度，不冒充生产创建或完整无限计时。scoped diff通过；本轮无production Python改变、不计独立review。所有命令结束，无真实secret/paid/用户数据迁移/分发。下一继续active accounting及deadline消费者，再交原step计数receipt、typed图和版本化创建观察wire；A总体目标未完成。

### 第六十九轮：无累计时间上限的原计时账本

RunActiveTime从原config hash/SQL一致性核验后的RunLimits登记，loop-only的limit_ns为SQL NULL；读取持续核原策略，旧模式保精确纳秒上限。原owner/monotonic high-water、回滚、暂停/人工等待排除、原关闭证据及整数溢出保护均保留。RunFailureService对新模式的active/deadline失败入口在测量或写回执前明确NOT_CONFIGURED，不能把移除的时间预算重新变成停止原因；原配置损坏仍同步StorageError和共享owner封门。旧到限及终态回执重入保持。

6新真实SQLite反例11.631秒、28旧计时与选定实际图失败/到期结算66.741秒全过，无skip/失败测试；2生产normal-import nonincremental strict和scoped diff通过。新夹具插入独立schema2记录，不修改旧Run冒充新模式，不能计生产创建或原生执行验收。实际空闲Graph/Model/Tool owner用于核零调度/零回执/健康保持及source fault，所有factory禁用。子审阅消息为空且已停止，不计独立审阅。

本轮保留公开契约边界：activity仍产生旧Budget事件、supervisor仍消费旧时间字段，后续先补版本化计量表示再启新模式；未虚构七预算/远期deadline、未启生产loop-only。命令全部结束，无paid/secret/分发，下一继续真实step计数/typed limit与创建观察wire及A2工具消费者。

### 第七十轮：逻辑轮次与原 step 同事务登记

消费B98 038e885普通端口，AgentRuntimeService增加prepare_logical_model_step，ModelGateway增加显式register_logical_step并复用原输入/来源/目录/step插入链。LogicalModelSteps以原Run保留的model_steps计数，完整role request、identity、原role行hash和config_hash绑定原command_receipt；step与prepared receipt同一BEGIN IMMEDIATE事务提交。最后一个轮次并发只可有一个新step，同原请求重放复用原ordinal；cancelled/superseded不退还，插入或commit回滚计零。到限先核当前role/source/Provider/catalog/控制，仅写typed limit，不构造新context/step/attempt/outcome；旧入口明确拒绝新模式绕过。原receipt可读不等于新发送或终态授权。

11新真实SQLite/source/ContextBuilder/Gateway/facade用例最终与1旧真实准备组合12项70.427秒全过；此前含2新+38旧的模型/上下文/计时组合40项62.723秒全过，共49不同用例、无skip。三个生产模块normal-import nonincremental strict通过，helper已纳正常检查列表。永久反例覆盖最后名额三线程竞争、原回执重建、源码冲突、暂停/配置撤销、新旧入口、取消不退费、回执缺失/错误类型，以及保持FK启用的真实deferred COMMIT失败后step/receipt全回滚并广播storage_fault。新测试零HTTP/secret/provider构造。

首轮8项8.053秒均在setup因复用占用Session失败，现独立Session修正；初strict一处union窄化错误已修，随后8项52.490秒通过，最终补强后上述12项通过。夹具是独立schema2 Run/role-request存储记录及真实trigger，不修改旧Run，也不冒充生产创建/原GraphCoordinator角色来源或模型执行。subagent正文为空、无代码/测试工作，不计独立审阅。所有命令已结束，明确路径提交，无push/用户数据迁移/paid/分发。

下一继续attempt序号/同step无累计retry上限、版本化计量与创建观察wire、实际profile/pump及typed limit终态barrier；A2技术调用deadline与目录版本尚需统一接线。当前不宣称生产loop-only已可用，完整边界见loop-only-execution-status.md A70，A全部职责目标仍继续。

### 第七十一轮：独立请求尝试协议

发布2.7.0，新增model-attempt.v1外层Request/Result与contracts.model_attempt_v1纯codec，attempt_no保真实正safe整数含101，不把同step重试改号或冒充旧model.v2。嵌套step、input/output/continuation继续原model.v2；schema复用原属性与三个结果条件，语义层核原hash/epoch/context/profile/目录暴露/用量/续接以及完整原请求关联。原budget_reservation_id仅保同次实际请求的计量预留身份，不恢复新模式七预算。文档有界8MiB，拒float/bool混用、重复键、未知字段、非法UTF-8，错误不回显正文。

首11用例3.559秒通过；最终完整contracts.check --base-ref ba8e8e6共183项（12新）10.327秒全过无skip，30schema/OpenAPI/9发布baseline均核；旧冻结契约和100上限未改。初strict一处Any返回标注已补验证后cast，最终strict1过并纳正常检查列表；没有失败测试。新增合法foreign result对自身请求可过、对原请求拒绝，保完整身份而非仅测畸形输入。子agent正文为空已停止，不计独立review；所有命令结束。

B已只读确认可复用SDK/ChatModels和同对象meter，后续显式Provider候选独立结果envelope、旧输出与新原请求绑定及Retry-After全请求hash接线由B负责。B100 00aef20两实际图消费者30.882秒证明A70准备来源/原receipt/limit reader，明确request_once为unsent替身，不当发送证据。本轮无存储迁移/SDK/secret/paid/分发；下一A继续attempt存储及真实计量/创建观察wire，生产loop-only尚未启用，A全部职责目标继续。

### 第七十二轮：新协议 attempt 序号存储及旧历史原子升级

新增0037，attempt_no存储扩至协议正safe整数，新增mode trigger只接受显式schema2/loop_only.v1和model-attempt.v1完整原Run/step/epoch/request/attempt关联；旧配置仍最多100且拒新envelope。原20个相互依赖表经事务内TEMP保存全部rowid/列，暂解step/attempt环后按原DDL重建并恢复55个原trigger；旧DDL仅attempt CHECK变化。保持FK启用，不改migration runner、不关约束或用writable_schema，不把unknown改退休。原adoption/replay触发器继续原协议限制，后续新模式仍需显式接线。

6新用例加3旧limits迁移最终9项55.168秒，SQLite23项18.047秒全部通过无skip。实际原Gateway retry/adoption/用量修正、显式unknown存储行、计划/采纳/完成候选、工具关闭与实际Windows read后的回放均核逐表rowid/事实/原迁移历史/DDL完全保持；artifact hash、结果复用、FK/integrity/backup schema及重复初始化通过。三个DDL中断点完整回滚，不宣称每种历史子类型均有非空数据。旧0036测试固定原升级窗口，避免把后续合法migration当失败。

首轮直接导入TestCase误收集旧用例共49项112.807秒，48通过/1新断言失败：guidance已按原结果关闭调用，不再额外生成closure。随后19.268秒定向原Provider撤销确有closure，但测试未acquire回放却要求replay行；最终拆为真实关闭历史和执行后原服务acquire回放两个用例，均通过，没有为断言改生产语义。子agent正文仍空已停止，不计独立review。scoped diff通过，所有A72命令已结束；只提交本轮5路径，无push/用户数据迁移/真实secret/paid/共享分发。

B101 46ec60c已交显式langchain_attempt_v1工厂/transport和同对象meter，不重跑其38 Provider与61 LC矩阵。下一继续精确factory选择、真实无累计上限计量/event与Gateway原retry/settlement、新创建/观察wire及loop-limit终结，尚未启生产loop-only；A全部职责目标保持进行。

### 第七十三轮：原分发服务显式选择新 attempt Provider

消费B101 46ec60c，在GenericModelDispatch精确选择langchain_attempt_v1及AttemptLangChainTransport，原source load核hash验证后的Run limits与model-attempt.v1匹配；旧预算禁止登记新adapter，旧SDK/LC保原协议和分支。同Provider给原GenericRequestMeter，原capture/HTTP inner身份与最终发送检查保留，替换后拒发送但仍只关原对象一次；缺固定依赖不fallback、不先分配HTTP。

5新用例用真实SQLite/source/artifact/分发和实际ChatModels，OpenAI非流式、DeepSeek流式均原attempt101、同对象计量与实际HTTP字节一致，重建source后原身份/输出可核，一次离线请求/credential/close。Run与reserved attempt为明确SQL夹具；Provider返回后仍原reserved/无retirement/无adoption，本轮不声称Gateway新预留发送准入或结算。旧LC5项、selected SDK原retry/source两重核及架构7项通过；合计17不同用例在最终分组/修正后定向运行中通过、无skip，2生产strict过。新文件由既有runtime discovery覆盖。

首5项48.518秒为4过/DeepSeek timeout，定向16.252秒及完整SSE buffer16.680秒仍timeout。独立ChatModels冷导入4.507秒，夹具改测试准备阶段加载包，仍原5秒请求门、不改生产。随后10项94.065秒9过/1失败暴露SSE漏model/object，严格parser正确拒绝；补真实字段后单项17.844秒通过。末7项34.356秒通过，不声称最终一次全组合绿或冷启动性能验收，不重复B长Provider矩阵。无独立review；scoped diff通过，命令全部结束，无真实secret/paid/目录或正常profile切换/分发。

下一先完成真实loop-only计量/事件表示，再接Gateway reserve/send/settle/retry与正式创建、原graph limit终结。当前仅准备/存储/分发接点稳定，生产无限同step重试和完整loop-only尚未启用；A全部职责继续。

### 第七十四轮：独立真实计量投影

发布2.8.0独立run-accounting.v1，16KiB纯codec严格校验原Run/config hash、唯一max_loops及逻辑step/attempt/token/graph segment/活动秒与未退休预留。计数精确安全整数，秒可有限非负小数；不伪造七预算或deadline，不把attempt序号或已预留attempt数说成HTTP发送次数。原冻结Budget/事件/RunSnapshot和已有release指纹保持。

新增read_loop_accounting要求原snapshot/UoW、核原RunLimits及account对实际attempt计数/charge/预留一致，原active投影对纳秒总量及null limit一致。保取消/失效step计数，读取不采样时钟、不写回。6实际SQLite测试覆盖A70原准备receipt重放、失效不退款、N+1无attempt、queued零值、原Budget保持、计时回滚、损坏ledger拒绝及并发提交下旧快照。retry/retirement/晚usage使用明确SQL存储夹具，不冒充新Gateway执行；ordinal1/101计2次attempt、1次逻辑轮。

最终contracts.check --base-ref 64ed944共190项（7新）9.858秒，31schema/OpenAPI/10baseline通过；runtime6项11.452秒无skip，2生产strict通过。初13项10.426秒10过/3测试夹具误读ArtifactRecord.id，改原reference字段后3项3.009秒通过；最终runtime复验含计时投影损坏和精确预留核对。无独立review，子agent再收空正文未工作。所有命令结束，正常discovery/strict已纳新文件，只提交本轮路径，无push/模型/secret/paid/目录或共享分发。

事件表仍限定schema2，公开快照仍要求旧Budget，所以下一需显式事件存储/codec与观察协商后再接activity和Gateway生产者。本轮不绕过旧验证器，不声称公开loop-only可用；新预留发送/结算/重试及正式创建/limit终态接线继续，A全部职责目标保持进行。

### 第七十五轮：原事务内版本化计量事件

发布2.9.0独立accounting-events.v1，仅schema3 accounting.updated携带原run-accounting.v1；单事件32KiB、批次256KiB/100项，严格Run/版本/连续游标/数值。0038只重建run_events并保原rowid/历史，新增原loop-only配置/hash/max_loops守卫，不关闭FK或修改迁移runner。UoW新append_accounting_events复用原staging，旧append_events继续拒新事件；第二事件SQL失败亦毒化整事务，捕获后不能半提交。

原activity的begin/tick/close和逻辑step准备同事务产生实际计量；原receipt重放/N+1 limit不重复计数或事件。ModelGateway仅事件hook按原配置选择，旧Run仍budget.updated，新Gateway预留/发送/结算未声称接通。schema2生命周期与schema3计量可共存于原序列；公开v2 reader仍拒新事件，未提前声明能力。

15新方法首跑19.118秒11过/4夹具方法失败：两存储方法误用sessions.name，另两activity遗漏原enrollment trigger的零时长事件。只修夹具后4项3.980秒通过，新增第二事件SQL失败断言后该方法5.255秒通过。41旧SQLite/逻辑准备/Gateway/实际计时回归94.560秒全过；6生产模块strict过；完整contracts.check --base-ref cc47307共195项10.404秒、32schema/OpenAPI/11baseline通过，无skip。精确命令/迁移原子回滚/backup核验与证据边界见loop-only-execution-status.md A75，不冒称一次最终全组合绿。

无独立review、真实secret/paid/用户数据迁移/共享分发，全部命令结束，仅本轮路径提交。B104 13dbc5f独立attempt角色解析接点已记录，后续A须核完整原request/result才采纳。下一继续新attempt Gateway原预留/退休/重试/采纳、观察及创建wire和typed limit终态，生产loop-only仍未启用，A全部职责目标继续。

### 第七十六轮：新 attempt Gateway 原预留与结算

新增显式ModelProtocol.ATTEMPT_V1，仅接受model-attempt.v1及精确langchain_attempt_v1，嵌套step/input/output仍原model.v2。完整原request/result及B101 output helper绑定输出/续接，不改号、不由输出摘要推采纳。新预留/发送/ready核原loop-only配置和A70完整逻辑准备receipt；同step retry复用原input、原退休和退避，真实attempt递增不增加逻辑轮。移除新模式累计attempt/token/time/deadline门，保表示容量、技术单次时限和旧模式七预算；复用原唯一预留/CAS/send/cleanup/计费/事件事务链。

9新方法分组通过：成功重建18.661秒；101→真实429/Retry-After→到期102、取消清理、缺usage晚账单及协议/receipt拒绝五项59.702秒；事件SQL失败回滚和双线程预留/撤销发送两项27.657秒；旧epoch晚结果结算+receipt拒绝复验28.305秒。实际SQLite/A70/context/GenericModelDispatch/LangChain离线HTTP，Run/role来源与前100退休记录为明确存储夹具，checkpoint为固定prepared验证，非生产完整图；旧epoch晚到只退休计费不采纳。原46模型/逻辑准备/source/架构109.142秒与2旧generic实际SDK27.863秒全过无skip，最终生产strict1通过。

首六项53.524秒全部因夹具缺角色配置FK在setup失败，补精确原instruction/spec及父记录后通过，未改FK。本地审阅将当前逻辑receipt验证留在新准入，避免旧epoch原结算受阻，并新增实际屏障反例；未把静态发现称为动态失败。子agent正文仍为空已停止，不计独立review。完整命令及范围在loop-only-execution-status.md A76，命令全结束，仅四路径提交，无paid/secret/迁移/依赖/分发或public变化。

AgentRuntime/Owner尚未选择新Gateway，角色候选SQL/回放、ModelRetryService新图门、创建观察wire及loop-limit终态仍待接线。本轮不宣称完整loop-only或桌面发送可用；下一消费B104完整原request/result角色采纳，并继续生产组装与公开入口，A全部职责目标继续。

### 第七十七轮：新 attempt 角色采纳

RoleCandidateService按原model-attempt.v1请求与hash核验的loop-only配置选择B104独立解析/绑定，完整核原request/result、实际attempt编号/request ID/epoch、原accepted step/retirement/response。原发布proof与事务内再次准入/来源核验保持，既有候选重读不重新解析/发布；来源撤销后只读原记录，不授予新工具权限。model.v2输出/agent.v2候选/原工具映射不改格式。0039仅替换角色采纳触发器，按原Run模式允许新envelope，不重建表、不改旧行/rowid/FK。

7新增方法最终分组通过：5项73.820秒；SQL直接拒混版/无退休19.733秒；旧candidate/mapping真实升级和禁止原件读取18.260秒。另11项联合110.258秒中10过，包含迁移复验、5旧OpenAI/DeepSeek采纳消费者与4架构；唯一失败为新增SQL反例先触已存在CHECK，改原retirement引用后上述定向通过。生产strict1、scoped diff通过，无skip。初五项73.791秒4方法失败包含未发布SQL误检查result.request_id及夹具trigger/参数错误，已修；旧升级首18.764秒失败为复用helper写额外receipt，改直接读回后通过。完整命令与边界见loop-only-execution-status.md A77。

新模式用真实A76 Gateway/源/SQLite及离线ChatModels；role origin/prepared checkpoint和前100历史均为明确夹具，不称全图或工具执行。子agent仍收空正文已停止，不计独立review；所有命令结束，仅五路径提交，无push/paid/secret/依赖/分发/公开能力。回放源和生产owner选择尚未接，下一轮接完整原请求的历史回放，不把本轮当完整loop-only发布；A总目标继续。

### 第七十八轮：新 attempt 完整历史回放

ReplaySourceService按原envelope和hash核验Run模式选择request/result codec，核实际attempt编号/request ID/epoch/accepted step，B101完整request绑定原model.v2 output；工具group scope仍精确对应原v2输出，不混外层model-attempt.v1。缓存重读仍核输出/原绑定。完整组/原件/续接/来源撤销门保持，未完成组拒绝；原ToolCycle可在guidance后关闭尚未预留的原组，再登记完整not_executed历史。

4新增方法分组通过：首65.372秒3过/1计量夹具缺续接材料失败，补材料后22.215秒仍缺历史tool exposure，最终用回放服务返回的两类原件定向23.884秒通过。101真实Gateway响应进入原候选/回放/重建source及下一实际计量登记上下文，前100/role origin/checkpoint仍为明确夹具；工具组使用原close/verify，物理调用为零。8旧Windows读取/unknown/来源撤销及架构79.828秒全过，无skip，生产strict1/scoped diff过。

无独立review、不重复全矩阵，所有命令结束，仅四路径提交，无依赖/paid/secret/迁移/公开/分发变化。真实生产Owner/新compiler选择、retry limits、typed loop limit终态与新创建观察域仍待接，继续A总体目标，不宣称完整生产loop-only。

### 第七十九轮：实际逻辑图连接新请求运行时

AgentRuntimeService允许显式ATTEMPT_V1 Gateway，原scheduler/source/role/tool/input同对象检查保持，旧Generic默认和生产Owner选择未切换。共享测试fixture仅增加默认不变的protocol选择，新消费者用真实B98图/GraphCoordinator/saver/角色origin与原active prepared verifier，连接A76 Gateway、实际离线ChatModels、A77角色采纳及A78原回放。

2新用例47.093秒通过：原planner准备后关闭/重开saver和facade，原context/receipt/checkpoint逐项不变；随后planner/actor各实际一次请求、退休、角色登记，actor上下文消费原planner回放；第3个evaluator返回typed limit，无第3 step/attempt/HTTP。计量2逻辑轮/2attempt/40tokens/0预留，所有段settled，limit重放不增加原件/事件/回执。初始Run为独立SQL夹具，Run仍running/claim保留/无formal result，不称生产创建、retry或终态闭环。

8旧配置/来源撤销/B100准备/架构用例50.307秒全部通过，生产strict1/scoped diff通过，无失败/skip。旧LoopPolicy读取被新消费者明确禁止，重试不在本轮范围。子审阅再收到空正文，仅读状态与文档，无代码结论，不计独立review；所有命令结束，仅五路径提交，不动他人model_retry修改，无paid/secret/迁移/依赖/public/分发。下一继续新模式原retry、supervisor/driver/Owner及typed limit终态与创建观察接线，A全部职责目标保持进行。

### 第八十轮：无累计时间上限的原 supervisor

RunSupervisor从原hash核验RunLimits读取可选deadline，仅在原ledger limit_ns非空时判断活动时间耗尽。loop-only继续原周期计量、被动wait取消隔离、冻结ack与释放补计，不伪造时间预算；旧模式精确到期/结算保持，配置损坏仍立即storage_fault并关闭共享owner。

4新实际SQLite/saver/GraphCoordinator初始化/原activity与三owner用例15.495秒全过：10000活动秒及2040墙钟不生成失败；被动等待取消保原task；暂停后百万秒不计；三存储门内完整业务dump和图库行零写，释放前同interval补至10005秒；原config hash损坏保claim/无formal result。零model/tool请求，初始Run仍明确SQL夹具，不称完整原Driver或桌面启用。

8旧原owner监督/到期/冻结恢复/延迟SDK清理故障广播47.805秒全过，生产strict1/scoped diff通过，无失败/skip。无独立review，所有命令结束，仅四路径提交，无迁移/依赖/paid/secret/public/分发；生产profile未切换。下一继续原loop-limit终态证明与Driver接线，新模式retry及公开创建观察仍待完成，A总目标继续。

### 第八十一轮：原 typed loop limit 终态结算

GraphCoordinator显式注入绑定原stopped driver的窄reader，前后核原saver/owner/最新settled位置和静止。RunFailureService.request_loop_failure在原图证明后，同事务再核完整逻辑准备receipt与原segment/drain，记录MODEL_LOOP_LIMIT_REACHED才停原三owner；重复请求保原position/cause。终态复用原retained drain/activity/terminal barrier，只有原任务排空后才唯一failed/not_run和claim释放；cancel仍优先。原失败receipt解码/hash/status损坏统一源StorageError，在settlement task创建前也广播并停原owner。

6新方法首167.406秒5过/1测试误查询runs.validation_status，实际终态已成功；改核run.finished后该用例45.355秒通过。完整正例用真实A79图/离线ChatModels/Gateway/role，2请求后typed limit，formal Message写后真实SQL缺表回滚保claim，同原owner重试唯一终态；2step/2attempt/40tokens不变，同interval闭合4秒，重放零新请求/计费/图库/原件。另5路径原准备/图真实，request_once明确unsent stale替身，核错位置/无reader/原receipt缺失或损坏/cancel优先/被动取消留原task。

9旧capacity/deadline/active结算与架构23.693秒全过、2生产strict/scoped diff通过，无skip。子agent正文空未工作，不计独立review；命令全结束，仅5路径提交，无迁移/依赖/paid/secret/public/profile或分发变化。下一接原RunDriver限额停靠和可选deadline，new-mode retry/Owner与公开创建观察仍待完成，A总目标继续。

### 第八十二轮：原 RunDriver 限额停靠

RunDriver从原hash核验RunLimits读可选deadline；仅精确logical graph/state7的loop_limit_gate调用A81原件核验，随后原turn复用失败排空/终态，不先advance。暂停/继续/cancel/旧图路径次序保持，无reader明确refused并保claim。

3新retained测试113.530秒全过：实际离线ChatModels两请求及原Gateway/角色/图→唯一failed/not_run，2step/2attempt/40tokens、原loop/watch不换；限额返回时提交真实pause，原checkpoint静止无失败intent，2040墙钟及idle推进后continue原位结算；无reader拒绝。后两例request_once为明确unsent stale替身。初始Run仍SQL夹具，start配置hook只核已登记四角色，未冒称生产FrozenRunProfile/Owner选择接通。真实driver.start/turn/supervisor/cleanup均保留。

首10.219秒/10.843秒均3项setup失败，实际原因是复用RunService未共享原HealthGate；首次verifier顺序判断错误，已记录。仅修fixture后全过，生产约束未放宽。4旧原profile拒绝/maintenance/取消与原turn排空47.684秒全过，生产strict1/scoped diff通过、无skip。命令全结束，只提交4路径，保留他人model_retry在制修改；无独立review/paid/secret/迁移/依赖/public/分发。下一继续原retry新模式和Owner/profile、创建观察接线，A总目标保持进行。

### 第八十三轮：接收原重试存储故障修复

接收bug修复A1A2已完成但未提交的A65-FOLLOWUP-002/003：内部receipt原request hash损坏转MODEL_RETRY_RECEIPT_CORRUPT，持久step JSON与非object attempt文档正确转源StorageError；普通调用参数拒绝仍不污染健康。原作者最后一轮已结束，源码及测试SHA256分别为529C00B905FAE0F2CB5667661D0C8F82A0EECACDF97FD8808795D5A0150B2F63、CBC3A390CA30A1A4E24F8A810FF5D3BA78C22BD98A55E2DEB17D554660465116，与当前文件完全一致。

复用原作者17项30.218秒/no skip及strict1证据，不重复未受影响集成矩阵；A1只读核对最新完成记录、精确diff/hash及scoped diff check，不把接收当独立动态review。原失败5项9.453秒/2fail+9errors和测试范围保留在bugfix-a1-a2-results.md。仅提交这两实现/测试路径、原修复报告与本进度，其他会话文件保持。下一在此稳定基线上接logical模式retry，不变更旧Run策略，A总目标继续。

### 第八十四轮：逻辑轮次原重试决策与 retained driver

ModelRetryService显式接logical graph/state7与ATTEMPT_V1，保原active checkpoint proof/完整step与outcome。读取及重放retry receipt前复用Gateway原RunLimits/逻辑准备receipt核验；同step原退休/退避/来源与控制保持。旧预算门仍在，仅loop-only去累计attempt/token/time/deadline限制，保安全整数表示与单次技术时限。RunDriver对该新图使用持久resolver轮询，ready后仍原Gateway最终准入；不重prepare、不增loop、不伪造新attempt。

4新定向64.246秒通过，actual离线101→wait→原receipt重放→ready→102仍同step/1loop；前100与图位置为明确存储/单元夹具。缺原preparation、缺计量账户、混图/协议及表示容量反例通过。2真实driver111.605秒通过：原图/AgentSourceService/Gateway/角色/active proof，退避到期同step重试后2loop/3attempt；另一真实pause+guidance在到期前supersede旧step、新planner计第二轮且不退款，两者N+1由原owner唯一failed/not_run/claim释放。初始Run及start配置hook仍A82夹具，不称production profile选择。

21旧retry/架构随23组合84.860秒全过；该组合2新失败是测试额外checkpoint读取与原driver竞争GRAPH_OWNER_ACCESS_BUSY，改观察原driver读取后上述2项通过。4定向首64.355秒均setup失败，通用source缺scheduler facade，按既有focused fixture补齐后通过；生产约束未放宽。2生产strict/scoped diff过，无skip，未重复B111最后report消费者或旧长SDK链。无独立review（子agent任务正文为空未工作），命令全结束，只提交6路径，无迁移/依赖/paid/secret/public/分发。下一接production profile/Owner及创建观察，A总目标继续。
## A85 - Real Logical Run Creation

Added logical-run.v1 / contract release2.10.0 and FrozenRunProfile schema2.
Explicit loop_policy=None requires logical graph/state7 and langchain_attempt_v1;
no legacy LoopPolicy or fabricated budgets are stored. RunService reuses its
original preflight/transaction to create schema2 configuration and execution
policy with max_loops only, NULL SQL budget/deadline, original source/profile
hashes and a durable queued receipt. Old version1 creation/profile semantics
remain explicit. Replays precede current profile/provider lookup; changed
limits conflict; source/storage failure rolls back all creation facts.

Final focused+legacy+architecture: 54 tests123.401s/no skip; contract check:
200 tests10.850s, 33 schemas/OpenAPI/12 baselines; scoped production strict3
and diff check pass. Initial smoke18/27.549s passed but included six imported
old TestCases; module import now avoids duplicate discovery. The subagent task
was again empty, so no independent review is claimed. Full commands and exact
API/limits are in loop-only-execution-status.md A85.

Only two runtime modules, new schema/codec/tests/baseline, contract README,
strict entry and two A evidence documents are included. No new migration,
tool version, dependency, secret, paid request, HTTP capability or packaging.
Actual creation is now covered without SQL-inserting the Run/configuration;
Owner/configure_from_run and desktop send/observation still need explicit
new-mode composition. The overall A objective continues; this is not full
loop-only/public execution acceptance. All this round's commands have ended.

## A86 - Original Owner Executes Real Logical Profiles

AgentRuntime/AgentLedger now configure profile2 from the immutable Run without
legacy LoopPolicy or agent_loop_states. The explicit ATTEMPT_V1 Owner fixes the
original Gateway, logical compiler and exact-saver limit reader at construction;
the default retains profile1/GENERIC_V2. Mixed profiles and logical native tools
are refused before claim/request. Actual A85 creation replaces the earlier
SQL-created Run and configure hook in this consumer.

Six new integration cases passed in three final groups: three refusal/replay
cases29.773s, original two-request limit and delayed-close cancellation136.170s,
last-allowed-report303.945s. The report case exercises four actual offline
ChatOpenAI requests through the real Owner/Driver, unique succeeded/not_run,
registered result projection and claim release without a fifth step. Its first
336.144s invocation reached terminal success then failed in a test-only SQL
query on command_receipts.run_id; corrected to the original receipt scope,
with the 360s wait unchanged. Eight selected old ledger/owner/architecture cases
28.624s and final production strict3 passed; no skips or new timing claim.

Only agent_ledger.py, agent_runtime.py, execution_owner.py, the new integration
test and these two A documents are committed. Independent review is not claimed
because the subagent received an empty task and did no work. All commands have
ended. No migration/catalog/dependency/paid/credential/public/packaging change.
Tool integration remains explicitly closed; A2's helper, real-creation fixture
and fresh read8/patch6/process5 candidate versions are specified in
loop-only-execution-status.md. B114 owns human.py/inputs.py's narrow deadline
compatibility fix; A1 does not edit those paths concurrently.

Next is the independent logical generation wire using the original intent,
credential, start and revoke flow. Public observation/CLI/profile activation
and actual tool exposure remain separate integration work. A's goal is active.

## A87 - Logical Generation Protocol And Original Send Lifecycle

Released desktop-generation.v2/contract2.11.0 with explicit logical-run.v1
prepare/summary and langchain_attempt_v1 profile. Existing intent/status/
confirm/resolve/revoke documents and original request16KiB/response256KiB/
secret4096 limits are reused. The service constructor fixes v2 to the original
ATTEMPT_V1 Owner; only its authenticated v2 route/capability may dispatch it.
Legacy service/routes/schema remain explicit, mixed original intents refuse.
Confirmation means the trusted main's exact user send identity; a separate
per-Run dialog is not required or invoked by this backend path.

First22 contract+actual socket tests61.378s pass. Two strengthened mixed-version/
lost-memory cases plus ten old HTTP/intent/shutdown/architecture consumers pass
87.529s. The actual offline attempt owner starts via the authenticated socket,
retains credential/claim through delayed close, and cancels uniquely on original
shutdown. Commit-lost-reply is resolved without resend; receipt/revoke survive,
reinstallation after memory loss refuses; fake secret and hash stay out of DB/
artifacts/responses. Final strict4 and full207 contracts10.777s pass, no skips.

Exact commands/API/limits are in loop-only-execution-status.md A87. All commands
ended, scoped diff clean, no independent review claim. No migration/lock/tool/
paid/real-secret/desktop packaging changes. Normal CLI does not yet declare v2;
logical observation/SSE, profile activation and tools remain next. No full
desktop or G3 acceptance is claimed; A's goal remains active.

## A88 - Logical Run Observation Without Synthetic Budgets

Independent logical-observation.v1/contract2.12.0 snapshot and SSE routes now
read actual logical Runs. Snapshots share the original transaction/provenance/
cursor code, with real run-accounting.v1 in place of budget. Event streams keep
every original schema2 lifecycle and schema3 accounting event on the same seq;
unknown/misbound events refuse rather than disappear. Both domains explicitly
reject opposite-mode Runs, including empty event pages. New HTTP API is bound
to the original session/capability and health, while default bootstrap remains
unchanged. Existing server connection/stream/worker ownership is reused.

Final14 contract/new-old HTTP tests22.397s plus new live-corruption1/6.302s,
original Owner/Driver/offline request/held close1/37.884s and30 shared old query/
server/artifact/architecture53.093s all pass, no skips. Strict6 passes. The real
owner consumer observes original reservations until cleanup, then unique
cancelled/not_run and every original event, with no additional model request.
Initial fixture errors and the invalid active whole-DB comparison are recorded
in loop-only-execution-status.md A88, not hidden or counted as passing.

No independent review claim (empty delegated task), no migration/lock/tool/
credential/paid/desktop packaging changes. B1142379af5 Human/Input optional
deadline fix is consumed as stable without replaying its full question chain.
Logical preset/normal CLI activation and A2 native tool integration remain
next. This is an explicit backend read protocol, not complete A/G3 acceptance.
Full contracts check against5d6306c passes210 tests10.759s,35 schemas and14
immutable release baselines;2.12.0 is frozen. All commands ended and scoped diff
check passed. Only15 exact A88 paths are committed; no other chat files staged.

## A89 - Logical Desktop Profiles And Original History

Released desktop-profiles.v2/contract2.13.0 with explicit logical=True registry
and matching API/capability. New registrations pin schema2 logical graph/state7
and langchain_attempt_v1 without LoopPolicy/budget/deadline. Original catalog,
technical call/context bounds and immutable source hashes remain exact. Old
key/body returns its original receipt across modes; only explicit CAS changes
the next version. Current snapshots validate all source records then select
their own mode, never upgrade old profiles. Invalid stored profile shape is a
shared source fault, not a filtered-out or ordinary admission failure.

The seven POST operations reuse original request/receipt/worker ownership.
Responses expose registration_mode plus per-record limits_mode and preserve
mixed history. v1 refuses logical records with409 without storage fault; the
256KiB paginator counts the final versioned envelope including null cursor.
Normal CLI/bootstrap and native activation are not changed in this round.

24 runtime/preset/registry tests192.705s pass. Initial10 new contract/HTTP cases
had9 passes and one test-only body-bearing GET expecting405 instead of the
correct framing400. Empty GET correction plus added source SQL case and old
API/intent regressions:17 tests172.379s pass. Architecture4/1.276s, strict4 and
full215 contracts11.131s pass;36 schemas/15 immutable baselines, no skips.
Real registered profile creation has SQL NULL budget/deadline and blocks active
replacement, without model/tool dispatch. Retained HTTP worker, original
receipt replay, rollback and exact pagination are covered; commands ended.

Only13 owned paths; no migration/native version/dependency/credential/paid or
desktop package change. No independent review claim (empty task delivery).
Exact API/commands and limits are in loop-only-execution-status.md A89. A2 is
working separately on read8/patch6/process5 deadlines; next A1 round consumes
that stable catalog and performs explicit normal CLI/owner activation. Full A
and installed/native-tool/G3 acceptance remain incomplete.

## A90 - Last Logical Model Loop Completes Its Native Read

Integrated A2 ba1e70e as c073b90 (13 exact A2 paths): original Gateway/journals
use hash-checked limits, with read8/patch6/process5 and technical invocation
deadlines. No observation/text candidate, old-profile replacement or user-data
migration was included. A1 now admits explicitly bound native reads in the
logical Owner and uses read_run_limits at completed-group observation. Exact
ToolRef/handler/digest/availability and original source/claim checks remain.

Actual create_profiled/registered Windows owner/dual SQLite/RunDriver/logical
graph plus two offline LangChain OpenAI requests complete a native file read in
the last allowed actor step. Original group/evidence are retained in checkpoint;
N+1 stops before a third request. Unique failed/not_run/result/claim release,
two retired attempts40tokens/zero reservations, NULL budget/deadline and
no-write replay pass. Legacy loop counters stay absent; budget_accounts remains
the original measured-accounting table. No logical clock or business stub was
substituted. Patch/process Owner composition and normal CLI remain subsequent.

Final native consumer1/117.890s; four targeted old/new binding, invocation and
paused-observation cases78.220s; strict2 all pass, no skips. Two initial test
assertion errors (legacy event expectation132.493s, accounting-table absence
113.499s) are retained in loop-only-execution-status.md. Production code did not
change between those runs. Main/A2 run_limits resource hashes differ only by
LF/CRLF; actual main definitions were tested and no installed definition was
overwritten. Do not claim byte-identical packages across those checkouts.

All commands ended, scoped diff clean; no independent review claim because the
delegated task arrived empty. Six follow-up A1 paths only, preserving concurrent
work. No paid/network-provider call, real secret, contract/dependency change or
desktop packaging. Next is explicit logical normal CLI and bootstrap activation;
the full A goal remains active.

## A91 - Normal Logical Desktop Startup

The explicit --desktop-logical-agent source CLI now composes read8, the current
logical profile loader, model-attempt.v1 Owner and original shutdown. It declares
desktop-profiles.v2, desktop-generation.v2, logical-observation.v1 and run.control.
It requires the original owner fd3 and is mutually exclusive with the old budget
flag. Default metadata startup and old profiles/receipts remain explicit. Only
pristine tool entries are enabled; operator disable/revoke is retained. The
original main send authorizes the Run without a separate native dialog.

Actual Node/Python CLI/HMAC/fd3 registration, logical prepare, unused revoke,
safe exit and exact restart pass. A separate actual root/socket/one offline
LangChain request passes logical snapshot/SSE, pause/continue/guidance, active
profile protection, cancel and historical resolve. Held SDK close plus repeated
bootstrap cancellation retains original claim/lease and no formal result; after
close, unique cancelled/not_run releases the claim and reservation. No real
secret/provider network or paid call was used. Secret/hash absence is checked.

New policy/CLI plus old policy: 8 tests,111.180s; actual socket: 2 tests,48.511s;
old CLI/generation/architecture: 8 tests,82.773s, all pass without skips. Four production modules
pass nonincremental strict mypy. Existing CI discovery includes these modules.
Exact commands and capabilities are in loop-only-execution-status.md A91.

All commands/resources ended; eleven owned paths only. No independent review
claim, migration/contract/dependency or shared desktop package changes. C's
normal main selection and installed end-to-end run remain separate consumers;
broader tools/recovery/telemetry/G3/G4 and the full A goal remain unfinished.

## A92 - Original Logical Owner With An Explicit Patch Journal

AgentExecutionOwner adds optional patch_binding for logical/ATTEMPT_V1 only.
It must match the original RunService allowlist and remain distinct from read
bindings; profile/ToolRef/availability/handler/digest checks still precede claim.
The Owner constructs one original PatchJournal shared by Gateway and ToolCycle.
No new writer, approval, reservation or cleanup mechanism is introduced.
Normal A91 CLI/desktop composition remains read-only; native patch6 is unchanged.

Actual create_profiled/Windows owner/dual SQLite/logical Driver plus two offline
ChatOpenAI requests now finish a patch in the last allowed actor step. Original
approval consumption followed by pause leaves no write/reservation; continue
on the same driver/watcher applies the exact original patch once. Before/after
raw bytes, adopted call and group verify before N+1's typed limit finalization.
One failed/not_run result, released claim/reservations, two steps/attempts and
40 measured tokens remain. Original approval/mapping/attempt and receipt replay
are unchanged; no third request or legacy loop gate occurs.

Three binding/allowlist/refusal cases32.690s and the actual approval/write case
179.808s pass without skips; seven old Owner/architecture checks29.357s also
pass. Nonincremental strict passes the one changed
production module. Exact commands and scope are in loop-only-execution-status.md
A92. No independent review claim: the delegated task again arrived empty.
No A2 source, catalog version, migration, dependency, public capability, paid
request or desktop package changes are included. Full A remains active.
All commands/resources ended and the scoped diff check passed. This round
contains four owned paths only; concurrent work is preserved.

## A93 - Original Logical Process Owner And Retained Close

Optional process_binding selects the exact original process5 definition only
for ATTEMPT_V1 and the original RunService allowlist. The Owner composes one
ProcessJournal/WindowsExecutionBackend with the real reservation verifier and
the existing Gateway/ToolCycle approval path. Failed construction closes its
unused backend. Original task retirement precedes retained backend close;
timeout/repeated cancellation cannot abandon the physical worker, failed close
retains the same backend, capture refuses it, and shutdown follows that task.

Actual logical Owner/Driver/two offline ChatOpenAI requests finish the last
actor's approved process through pause/continue, then N+1 typed limit. One real
Job, exact stdout, stopped/drained/disposed facts,40tokens and unique formal
result/claim release pass. A separate actual Job shutdown holds the original
output collector after tree stop: no early result/claim release/backend close;
after release, unique cancelled/not_run and original backend close pass.

Eight new methods pass (five initial58.207s, construction10.170s, final native
process193.320s, actual shutdown159.546s). Final two close cases plus four
architecture checks22.160s and three old shutdown cases30.462s pass; strict2
passes. First positive149.197s failed on the test's stale pause generation and
nonterminal cleanup; exact failure/correction and commands are retained in
loop-only-execution-status.md A93. No weakened admission or paid request.

All commands/resources ended and scoped diff passed. Five A1 paths only; no A2
source/catalog/migration/dependency/public CLI or packaging change. Independent
review is not claimed because task delivery was unreadable. Next is explicit
combined tooling/profile activation; the normal CLI remains read-only and the
full A goal remains active.

## A94 - Explicit Combined Catalog And Desktop Owner Composition

NativeAgentCatalog publishes devflow_native_agent@1 with read9/patch7/process6
references. All definition resources belong to that owner; executable handlers,
schema bytes and implementation digests remain those of original read8/patch6/
process5. Component versions are pinned. Old definitions remain exact and all
new entries default disabled; reopen retains operator disable/revoke. Installation
uses the existing multiple transactions and may retain disabled artifacts after
failure, not an atomic whole-install claim.

build_desktop_agent_profile freezes a distinct logical-only policy and five
tools. DesktopExecutionOptions.agent_catalog explicitly selects original
combined metadata, exact patch/process RunService allowlists and A92/A93 Owner
journals. Dynamic read registries and mixed modes/catalogs are refused. Existing
read presets and normal CLI behavior are unchanged; public write activation and
installed delivery remain subsequent work.

The actual compose/prepare/confirm/credential/Windows Owner/dual-SQLite/logical
Driver consumer passes in223.977s: two offline ChatOpenAI requests; final actor
reads, receives two independent approvals, patches once and runs one actual
Windows Job over the new bytes. Three original calls succeed/adopt; stop/drain/
disposal and stdout are verified before N+1 limit, unique failed/not_run result
and claim release. Result replay adds no write or request. No paid/provider call.

Seven new distinct cases plus fourteen old preset/policy/architecture cases pass
across the recorded runs, without skips. Final nine-case group86.179s and strict
three modules pass. The first startup33.410s correctly refused the new preset's
noncanonical tool order; the new builder now matches freeze_tool_exposure order.
Two fixture assertion/setup mistakes and three initial typing issues are recorded
in loop-only-execution-status.md A94, not counted as passing evidence. Independent
narrow static review and follow-up found no remaining concrete blocker; it did
not run tests or validate installation. Existing A92/A93 lifecycle evidence is
reused without a repeated long matrix.

All commands/resources ended, scoped diff passed; eight owned paths only, no A2
implementation, migration, dependency version, public wire or shared package
change. Full A remains active. Next is explicit combined profile/normal startup
activation while preserving old selections and revocation.

## A95 - Combined Dynamic Profile Domain And Python Bootstrap

DesktopProfileRegistry now accepts the exact A94 combined catalog for logical
mode, checks all five executable bindings and selects only the matching policy.
Old key replay/history remains original; new policy requires explicit key/CAS.
prepare_desktop_agent activates only pristine combined entries and preserves
later disable/revoke. Dynamic compose retains the original registry/lease/data/
health/catalog and profile loader, with original patch/process journals.

Release2.14.0 adds independent desktop-profiles.v3. Frozen v2 stays unchanged;
v3 reads original budget/read/combined history, and old v2 refuses combined
records with protocol409 instead of a source fault. Only explicit trusted Python
run_desktop(logical_tools_agent=True) composes this API with generation.v2,
logical observation and same-Run controls. No normal CLI switch is published.

Four new runtime cases and three original policy cases pass; final three v3 plus
five v2 codec/one original binding check pass24.359s. Two new actual HTTP plus
five original HTTP regressions pass86.262s. Real combined bootstrap/socket send,
controls, delayed SDK close and retained claim/shutdown pass two cases72.771s.
Strict7 and full contracts218 tests12.467s pass. Initial test classification and
the accidental old-TestCase discovery were corrected; exact commands and scope
are retained in loop-only-execution-status.md A95.

The planned normal combined CLI failed the unchanged20-second Listening gate
twice, including isolated retry. Profiling found22.712s helper time, dominated by
1464 SQLite opens/committed source checks. This complex startup optimization is
recorded as A-BUG-012; candidate CLI edits were removed. No timeout, source check
or readiness evidence was weakened. This is an explicit delivery blocker, not a
passing installed/normal-startup claim. Existing read-only CLI remains unchanged.

Final original read-only CLI/restart and architecture six cases36.199s pass with
the original20s gate. Independent final static review reports no concrete new
blocker within the narrowed Python scope. All commands/test resources ended;
19 A1 paths are scoped for this round, concurrent changes preserved. Full A
remains active; no push, A2 source edit or shared package rebuild.

## A96 - Original Compaction Source Selection Receipts

CompactionSelectionService now retains one original role/assembly selection of
contiguous selected optional formal-result units. Exact Workspace/Session,
config/basis/SourceVersion and failed/cancelled terminal origin facts are bound
in the existing command receipt. All four context documents and full original
texts are checked outside transactions, then original control/sources are
rechecked before committing. Concurrent same-key readers converge; changed
selection conflicts. Sources, steps, attempts, events, claims and inputs remain
unchanged, and no model or credential call occurs.

The first boundary is deliberately a source observation, not removable-history,
summary ready/adopted or send permission. It excludes current instructions,
in-Run protocol replay and file/validation facts. It requires an already
registered context; pre-registration overflow and the full successor send
barrier remain later work. Full A and B6 remain open. Exact interface/limits and
next producer requirements are in session-a-compaction-selection.md.

Thirteen distinct source cases pass across the final12-pass group149.832s and
corrected scheduler-fixture single9.531s; architecture4/3.042s and strict2 pass,
no skips. Initial tuple serialization and AdmissionDenied classification bugs
were fixed; two test setup errors and the read-only review's explicit corruption
finding are retained in the detailed evidence. The real corruption, two-reader
race, source-owner/wrong-byte and rollback counterexamples pass. No old schema,
profile/compiler, migration, A2 code, dependency or public capability changes.

## A97 - Original Context And Bound Compaction Material

CompactionPreparationService registers the original role context before a model
step is counted, reuses its input and typed logical-limit receipt, and rechecks
original sources/control/count after I/O. Existing graphs do not invoke the new
pre-model boundary. Its material producer consumes only A96's original selected
formal results and B125's complete-data/metadata checks: failed/cancelled status,
Run/message/Session/SourceVersion and exact prose stay bound. The final UoW
rechecks the original selection; the receipt stores hashes/lengths/references,
not duplicated prose. Material preparation adds no step, attempt, artifact,
source or graph write; original context registration retains its normal artifacts.

Migration40 extends only model_steps and agent_role_configurations preparation
role CHECKs. Its22-table FK rebuild preserves original rowids, all rows/indexes
and62 triggers; candidate/decision/context-snapshot tables stay four-role and
old runtime/Gateway still refuse compactor. No profile/compiler/public selection
changes, SDK calls or user-data migrations occur in this round.

All7 migration and14 preparation cases pass across the recorded final groups
and corrected fixture reruns, without skips. Latest material5 cases pass in the
41.958s group; the legal multibyte capacity case and actual pre-model origin pass
14.088s. A96 reentry/concurrency/corrupt receipt plus architecture7 pass33.050s;
existing SQLite/architecture27 pass20.343s, disabled-compactor3 pass2.674s, and
strict3 passes. Initial fixture failures are preserved in
session-a-compaction-preparation.md; no checks or constraints were weakened.
Independent migration review found no blocker and compared an empty-memory
schema/FK closure, without repeating populated histories or claiming crash proof.
Follow-up read-only service/material review likewise found no concrete blocker;
it did not independently execute the tests or broaden the delivery scope.

This is source/material preparation, not compactor dispatch or ready/adopted.
Next requires a separate compaction-context binding, trusted logical request,
explicit profile/graph/active verifier, and real accepted-result ready before
successor linkage/publication. Initial overflow before context registration also
remains unsupported. Full A/B6 stay active; combined installed startup remains
blocked by A-BUG-012, with the unchanged20-second gate.

## A98 - Independent Compaction Context Registration

CompactionContextService now registers actual fixed instruction plus complete
A97 data as two mandatory messages, derives exact original Provider settings,
measures their original projection and binds the separate input to its original
selection/material/basis. Empty exposure and instruction IDs have an immutable
seed receipt; concurrent callers return the same final original publication.
Reentry validates original artifact bytes and remeasures, with final source,
configuration, control and count checks. It adds no model step/attempt or graph
write and does not fabricate an ordinary role context snapshot.

Migration41 adds the separate immutable/retained same-Run context binding only.
Generic assembly and binding register atomically. Durable seeds and unpublished
files can remain after later failure under the existing artifact-store policy;
no all-or-nothing filesystem claim is made. Dispatch version2 is explicitly
preparation-only: normal registration, load_dispatch, check_step, factory and
owned Provider checks refuse sending; version1 four-role behavior is retained.

All14 distinct new cases passed across the corrected groups, without skips:
initial11 in118.290s had one test-only error-code/text assertion failure, then
capacity/data/migration plus23 existing SQLite cases passed27 in33.544s.
The public registration/material/architecture regression group passed14
in92.984s. Strict4 production modules passed. Final read-only review found no
remaining concrete blocker; it found the initial material-overflow exception
classification, now fixed and covered by actual multibyte >64KiB refusal.
Precise commands, intermediate failure and fixture limitations are in
session-a-compaction-context.md. All owned commands and review reads ended.

B127 independently owns the next pre-model graph boundary/proof. Actual trusted
compactor request/count/dispatch, ready, replacement measurement, successor link,
adopted transaction and send barrier remain open. This increment is not B6 or
public compaction. Full A stays active, and A-BUG-012 remains unchanged.

## A99 - Original Role Boundary And Retained Preparation

Consumed B127's explicit state8 stopped-role proof through the original
GraphCoordinator. New StoppedCompactionPreparation binds original segment
request/hash/worker/position, complete role identity/origin/purpose/step/cursor,
current admission and no prepared task. The source worker plus both B proof
reads remain owned across passive or repeated actual-owner cancellation; graph
advance/capture/maintenance refuse busy work. Stop joins before drain succeeds
and refuses a post-stop successful result. Original source failure outranks
pending cancellation, while a changed selection's business conflict preserves
healthy original reentry.

LogicalModelSteps now accepts the explicit role-preparation graph/state pair
in its existing prior/limit/prepared operations. The new preparation scope
itself does not count a model step and returns the real N+1 limit receipt before
new context/material work. Production profile/owner/compiler selection has not
changed; A98's compactor dispatch remains preparation-only and unsendable.

Ten new actual dual-store/source/graph cases passed122.714s, final changed-unit
business conflict versus real SQL fault pair passed32.929s, and21 existing
graph/lifecycle/logical receipt/architecture regressions passed94.439s, no skips.
The initial8-case group had2 test-only count assumptions about an existing
control context, corrected and passed18.527s. Early fixture/representation
failures and exact commands are preserved in session-a-stopped-compaction.md.
Independent static review found proof-read cancellation outside the first join;
fixed both stages and added actual aiosqlite query barriers. Final narrow static
review found no remaining concrete blocker; it did not repeat dynamic tests.
Final strict3 passes. All owned commands and reviewer reads ended; this round
commits only8 A paths, preserving concurrent files and staging. No paid request,
secret, migration, dependency, public contract or distribution change occurs.

This is preparation at the actual original boundary, not compactor execution,
ready/link/adopted or public B6. Next remains the actual compactor request/count
and active source/graph binding, then validated result and measured replacement
publication. Full A stays active; A-BUG-012 and its20-second gate are unchanged.

## A100 - Durable Original Compactor Request

Added an independent immutable compaction_model_requests table (migration42)
and StoppedCompactionPreparation.prepare_request at the actual state8 original
boundary. The request binds the original task and settled graph facts, exact
whole-source material/context, complete input reference, frozen derived dispatch
and config hash. Its ID is the compaction assembly ID, its purpose is the original
selection ID; a separate decision reference fixes the complete request binding.
Ordinary per-Run role configurations/requests remain unchanged. No model step,
logical count, attempt or send is created. N+1 returns the original typed limit.

The plain CompactionRequest/CompactionRuntime contract was coordinated with B
for a separate new compaction-route graph. The two active methods are protocol
definitions only; A's actual active-origin/source/Gateway implementation is next.
Preparation-only dispatch remains closed. No old profile/compiler is changed.

Eight initial request cases passed145.385s. Static review found material capacity
and invalid caller selection could be misclassified by the storage wrapper;
the material preparation call now precedes that wrapper, matching A98. Final
invalid-selection and actual SQL-abort tests passed in a38.507s group whose third
case failed only while constructing an overlarge inline message. Using actual
registered projection originals fixed that fixture; real whole-material capacity
refusal passed12.900s. Ten distinct new request cases are therefore covered.
Eight migration/architecture cases passed4.674s; two existing retained-boundary
cases passed33.906s. Initial migration/discovery run26.101s accidentally executed
two imported TestCases twice, corrected to module import and not counted as new
coverage. Final strict3 passed. Exact commands, constraints and failed-run history
are in session-a-compaction-requests.md.

All A100 commands and the static review have ended. Only13 explicit A-owned
paths are committed; concurrent B/C/L implementations and staging are preserved.
No SDK/paid request, credential access, public schema, user-data migration,
dependency or desktop distribution change occurs. A-BUG-012 now links C115's
separate installed readonly C-BUG-006 evidence without asserting a common root
cause or weakening its20-second gate. Full A/B6 remains active.

## A101 - Active Original Compactor Preparation

Consumed stable B129 b2f2295 after A100 b535f6c. ActiveCompactionPreparation
implements the optional original request load and logical compactor preparation
under the actual coordinator/driver. Original active route and child proofs
surround the retained source worker, with exact owner/store/position checks.
Passive or repeated owner cancellation does not detach the actual work.

The DB-only record reader validates the complete request/context/selection/
material/seed chain, original ordinary role and dispatch, fixed instruction,
empty exposure, canonical hashes and formal-result metadata. Current sources
are checked separately from new selection admission, allowing the original
active operation without granting generic active-history exceptions. The
summary step, logical count receipt and accounting event commit atomically;
same-request reentry reuses the receipt. Ordinary receipt bytes are unchanged.

Sixteen distinct new cases passed in recorded groups: seven source-record cases
(eight initial new/regression cases116.240s plus the new epoch15.643s), and nine
actual state9/dual-store cases (initial188.334s eight pass/one assertion failure,
corrected cancellation case19.854s). The existing fixture regression passed
23.451s, six architecture/logical/request regressions35.831s, and three closed
send/ordinary atomic/source cases26.952s. Final strict9, compile and whitespace
checks passed. Initial source/adapter fixture setup failures and the graph's
NodeCancelledError assertion correction are recorded in
session-a-compaction-model.md. Final A static review found no concrete blocker
in the inspected ownership/source/send boundary; no independent final review
or repeated Provider matrix is claimed. All owned commands and both
implementation subagents ended.

This round commits15 explicit A paths only. Model request_once still rejects
compactor before reservation, version2 dispatch is unsendable, and all model
attempt/HTTP/credential counters in the new consumers remain zero. No production
profile, CLI, dependency, migration or distribution changes. Actual send/result
validation, ready, replacement measurement, successor link and adopted remain
open. Full A/B6 stays active; A-BUG-012/C-BUG-006 and the20-second startup gate
remain unchanged.

## A102 - Original Compactor Send And Stopped Exchange

Explicit CompactionModelDispatch reuses the original attempt Provider, same
object meter and HTTP close ownership. The Gateway and retry service bind the
original state9 active checkpoint proof, complete preparation/count receipt,
reserved segment and sources. Retrying the same summary preserves its original
logical ordinal; source supersession stops new sending. Ordinary dispatch and
the default Gateway still reject compactor, and production profiles are not
changed.

StoppedCompactionExchange validates the accepted original request/result,
retirement, optional committed retry decision, raw bytes and authoritative
material/formal-result facts under the retained original stopped reader. It
creates no ready, replacement, successor or adopted memory. Semantic summary
failure is a healthy refusal; corrupt persisted envelopes/registrations/receipts
and known source I/O faults seal shared health. Compactor output is excluded
from ordinary role parsing and replay. Pause after an existing reservation does
not invent a new-operation admission gate; original cancel/revoke/source fences
still govern physical sending.

Fourteen new cases passed in recorded groups. Dispatch three cases82.023s and
its strengthened damaged-basis case plus two old regressions58.609s; initial
six actual graph/Gateway cases49.008s,48.789s,128.410s; four additional ownership/
source/pause cases126.739s; one new damaged-result/replay case plus invalid-summary
and four architecture regressions74.076s; old retry/default-closed three cases
27.922s; final strengthened retry-receipt consumer62.009s. Strict8 and focused
follow-up checks passed. Earlier fixture/assertion failures, exact scope and
composition signatures are recorded in session-a-compaction-execution.md.

No paid request, real credential, user-data migration, dependency, public wire,
production profile/CLI selection or distribution change. Temporary real dual
SQLite/Windows/offline ChatOpenAI evidence uses an explicit SQL Run fixture,
not production Owner or desktop acceptance. Business ready/replacement/link/
adopted and full A/B6 remain open; A-BUG-012/C-BUG-006 are unchanged.

## A103 - Original Validated Summary Ready

CompactionReadyService consumes the original retained stopped result and B132's
byte-bound candidate to register candidate/history/evidence and an immutable
ready row/receipt. Migration43 adds an independent table without rewriting old
facts. The final UoW repeats accepted attempt, preparation/count, retirement,
original material/source and current control/owner checks; artifact files stay
outside it. Reentry reads the same three refs without publication or model I/O.
Ready explicitly leaves replacement_evaluation pending and creates no successor,
adopted memory, source permission or production profile selection.

Ten actual state9/dual-SQLite/offline ChatOpenAI cases passed in groups:
final logical slot and replay65.165s, eight rollback/lost-reply/control/cancel/
corruption cases297.911s, direct source invalidation29.576s. Five migration cases
passed7.585s, architecture four5.266s, original invalid-summary inspector37.206s,
nonincremental strict2 and compile/whitespace checks passed. Initial fixture
27.866s and strict tuple receipt57.972s failures and corrections are retained in
session-a-compaction-ready.md. Independent static review found no definite
blocker. Clean detached1bfbfdc with only the eight A103 paths passed final-slot
replay and final SQL rollback together52.183s; imports and candidate Git blobs
were checked, excluding concurrent storage/catalog/agent changes. The private
checkout was removed; all commands and subagent work ended. Only eight owned
paths are committed and all other changes remain intact.

The runtime uses an explicit SQL Run fixture; no production Owner/desktop,
paid/real credential, dependency, public wire, CLI or distribution claim is
made. Full A/B6 remains active. Replacement measurement, successor preparation,
original checkpoint link and adopted/source validity are the next boundaries.

## A104 - Original Ready Replacement Measurement

CompactionReplacementService evaluates the original A103 ready under the same
retained stopped owner. It replaces only the selected whole optional formal
history interval with its original B132 history bytes, preserving every other
message, replay wrapper and original field. One lazy original task Provider
measures both full inputs with fixed parameters/material; the original result
must equal its context manifest. A versioned strict token-and-wire-byte
reduction policy records useful/no_benefit/capacity_exceeded with original
capacity and estimated quality, not semantic equivalence or adoption.

Two restricted audit artifacts and an independent command receipt commit
atomically after current ready, source, dispatch, owner/claim and control
rechecks. Replay remeasures and reads the same refs without publication or
model I/O. No generic context assembly, successor step, source authority,
checkpoint update or adopted receipt is created. No migration is needed.

Seven actual state9/dual-SQLite/offline ChatOpenAI cases passed: positive
final-slot and no-benefit/replay54.871s, five rollback/pause/mandatory-source/
cancel/corrupt-receipt cases144.823s. Four architecture checks1.668s, strict1,
compile and whitespace passed. A clean detached bfe4e39 with only the three
code/config paths passed useful final-slot and final SQL rollback60.291s;
imports and copied SHA256 values were verified. The private checkout was
removed and all commands/agent work ended before the five-path commit.

Initial test-only nonexistent-table30.776s and local type annotation failures
are recorded in session-a-compaction-replacement.md, along with the exact
residual native-replay/capacity-branch coverage. Independent final static
review found no definite blocker. No public wire, Provider matrix, dependency,
profile/CLI activation, paid call or shared distribution changes. Production
Owner/desktop and whole A/B6 are not complete; successor/versioned input,
original checkpoint link and adopted/source validity remain required.

## A105 - Original Pending Successor Context

CompactionSuccessorService registers a distinct immutable successor request and
versioned manifest/assembly from the original A103 ready and useful A104
evaluation. The exact measured input is reused; original role request,
snapshot/question identity, context bindings and all source dependencies remain
unchanged. Migration44 adds only compaction_successors with original relation,
restricted-artifact and immutable/retained checks. Two registrations, the row
and receipt commit together after current source/control/owner revalidation.
Replay reconstructs and reads original bytes under the retained stopped owner.

The new plain CompactionSuccessor DTO is the B graph handoff. Its registration
is pending, not a logical step, checkpoint link, adopted memory or send grant.
Ordinary preparation/source checks continue to reject it, including at the
final logical slot. Both independent complete documents are bounded to 1 MiB;
old context.v2 and existing graph/profile behavior remain unchanged.

Seven runtime cases passed without skips: final-slot/identity/permission/replay
44.629s; six atomicity/control/source/cancellation/corruption/prerequisite cases
196.864s. Three migration cases1.079s and architecture four0.738s passed;
nonincremental strict2 and compile/whitespace checks passed. Independent final
static review found no definite blocker. The initial strict-JSON tuple command
failure36.424s and list-unpacking type error were fixed and recorded in
session-a-compaction-successor.md. Envelope-overflow and retained native-replay
coverage limits are explicit there.

Detached A1049673e45 with only six code/config/test paths passed final-slot and
SQL rollback together74.540s; original imports and matching SHA256 were checked.
Its checkout/attachment were removed and all owned commands/subagents ended.
Eight explicit A paths are committed; concurrent files/staging are preserved.
No paid, real secret, dependency, public wire, production Owner/desktop/profile
or distribution claim. Full A/B6 remains active. Next: reserved successor
preparation/count or typed limit, exact saved graph link, conditional adopted,
and dedicated source/send/retry/role-result consumers with explicit versions.

## A106 - Pending Successor Context Verification

Added the database-only original successor reconstruction and a separate
SuccessorContextVerifier over its registered bytes. The higher layer repeats
the original accepted summary's logical receipt, full attempt/result and
retirement checks, whole-source replacement, complete document reconstruction
and two measurements using the same original lazy Provider. Current control
and every original source are rechecked before/after I/O and in the exposed
transactional check. Returned bytes and recorded proof are bound to original
references; neither layer proves live graph ownership or adopted authority.

The first four real state9/dual-SQLite/offline cases passed: final-slot replay
and continued pending refusal40.617s; three corruption/control/source/artifact
cases124.110s. Strict2, compile/whitespace and architecture4/0.930s passed.
Detached9749245 with only four candidate paths passed ten discovered cases in
485.799s/no skip, including the final four new tests and six old A105 cases
accidentally exposed by an imported TestCase. The final module-alias correction
restores discovery to four; test bodies are unchanged. Production/config hashes
and isolated imports matched. The private checkout/attachment and all owned
commands are cleaned up before this six-path commit. Exact commands and limits
are in session-a-compaction-successor-context.md. Draft-only independent review's
attempt/receipt/measurement gaps are covered by the higher original verifier;
no independent final-reader review is claimed.

The active B state10 port is not yet a stable dependency. This round therefore
publishes the reusable verification prerequisite rather than creating a
preparation/count transaction without the original live proof. Atomic logical
step/limit, saved link, conditional adopted and send/retry remain next. No
migration/public/dependency/profile/CLI/paid/desktop publication change; whole
A/B6 stays active. Concurrent storage/graph/desktop/telemetry changes are not
owned or staged by this round.

## A107a - Historical Logical Preparation Receipts

Extracted the original receipt validator as `LogicalModelSteps.read_receipt`
for historical consumers. Executable `prior` still performs its original
current-owner/identity checks first. Full scope/key/hash/status/preparation,
ordinal/limit and original-step fingerprint checks remain shared; historical
reads cannot recreate a missing receipt or turn a limit into a prepared step.

An isolated b61cba6 checkout with only this change and its new test ran eighteen
cases in 48.884s: three history, eleven existing preparation and four architecture.
Seventeen passed; the new request-hash corruption test incorrectly queried its
already failed UoW after the expected refusal. It now uses SQLite total_changes
to assert zero writes, and the affected case passed in 2.697s. No production
correction was needed, no cases skipped. Strict1 and whitespace passed; normalized
Git blobs match the isolated source/tests. Final independent static review
found no definite issue; no model/credential/paid I/O occurred.

The review's A108 historical logical-receipt gap is fixed in that isolated
candidate, but A107 preparation and A108 adoption still await B137 actual
state10 readers/compiler before positive integration and publication. They
remain in their separate worktrees. Migration45 remains reserved for adoption;
A2's new validation-policy46 allocation does not conflict and must integrate
after45. No candidate migration or public/CLI/profile activation is included.
Full evidence and scope: session-a-logical-receipt-history.md. Four explicit
main paths are committed; concurrent preparation repair, graph, storage,
desktop, indexing and telemetry changes are preserved. Overall A/B6 stays open.

## A108a - Adoption Storage Prerequisite

Published migration45 and its eight isolated storage tests independently from
the pending adoption runtime. They preserve populated version44 rows/rowids and
schema, reject mismatched or already-attempted successors and wrong original
segments, roll back failures, and retain immutable unique adoption records.
All eight passed in 10.564s/no skip on isolated b61cba6, with production foreign
keys/triggers enabled. Positive downstream ledger metadata is explicitly
synthetic; it does not claim live graph/source/artifact/adoption authorization.

A2's reserved workspace-policy46 can now follow the real migration45. No user
database migration, public/profile/CLI activation or successor sending occurs.
A107 has consumed stable B137 and its first actual preparation/saved-link case
passed96.265s; remaining cases are running in its isolated worktree. A108 service
remains unpublished pending that actual chain. State10 remains unsendable; B138
has the agreed independent adopted graph/state11 boundary. Full evidence:
session-a-compaction-adoption-storage.md. This four-path storage round preserves
all concurrent storage, graph, desktop, preparation and telemetry edits.

## A107 - Original Successor Preparation

Consumed stable B137 actual state10 compiler/readers. ActiveSuccessorPreparation
retains the original graph read and synchronous worker, verifies the complete
registered successor/input/measurement/current source, and uses the existing
ModelGateway step/count/receipt transaction. Exact saved-link replay counts once;
the final summary slot yields the original successor typed limit without a
step/link. Pending successors remain refused before any model attempt/send.

Five distinct actual state10 cases pass: positive96.265s; limit/SQL rollback/
source-change in the four-case208.751s run; corrected passive-cancellation case
55.803s. That initial cancellation test wrongly cancelled the advance owner and
then reentered it; the busy refusal was correct, and only the test changed.
Both passive waiters now cancel while the original worker/owner remains held.
Prior seventeen compatibility checks155.155s and explicit state9 refusal51.219s
remain valid. Full commands, failures and boundaries are recorded in
session-a-successor-preparation.md; no duplicate SDK matrix was run.

The fixture uses original services/saver and offline accepted summary with SQL
Run creation. It is not production Owner/desktop or adopted sending acceptance.
A108 adoption remains isolated; state11 sending is a separate B/A increment.
Main's newer historical receipt tests are retained. Only this round's exact
models.py candidate is staged; independent preparation/telemetry changes stay
in its working file, and other shared dirty files remain with their writers.
Final eight-module strict nonincremental mypy on merged main and staged
whitespace checks pass. No real credentials, paid requests or push occurred.

## A108 - Original Saved-Link Adoption

CompactionAdoptionService now consumes only the original stopped position and
retained B reader. Complete successor/step/receipt/input/measurement/dispatch,
original settled segment and current sources/control are checked in the final
UoW. Adoption row and command receipt commit together; post-commit delivery
failure retains them. Historical loading validates original immutable facts
without requiring current ownership, latest segment or an unsent step.

Six actual state10/dual-SQLite/offline-summary consumers passed351.832s/no skip:
original link/zero-write replay and stopped-owner history; retained passive
cancellation; lost delivery after commit; pause/source invalidation; corrupt
logical receipt fault; real row+receipt SQL rollback with claim retained.
Four record checks and four architecture cases passed2.160s; strict3 and final
independent narrow static review passed. After consuming B138's shared graph
changes, only the affected positive case was repeated and passed72.776s.

Initial prerequisite failures74.796s/59.606s/65.771s are preserved. The bounded
test helper now checks its final advancement; later diagnostics showed the
original10s model attempt timing out before a successful retry. Production is
unchanged; complex responsiveness issue A-BUG-013 is recorded in the requested
intake. This new adoption fixture explicitly uses a30s summary dispatch, while
old fixtures retain10s. It proves adoption, not a timeout/responsiveness repair.

Eleven explicit A paths are committed; migration45 was already separately
published. Source/test normalized blobs match the isolated checkout; all test
processes finished. Other preparation/storage/graph/telemetry/desktop edits and
staging are preserved. Full evidence: session-a-compaction-adoption.md. No paid,
real credentials, profile/CLI/public activation, distribution replacement or
push. State10 still cannot send; B138 state11 adoption hook, dedicated active
request/retry/source checks and role-result consumption remain next. A/B6 stays
open; no historical Run/checkpoint is silently migrated.

## A109 - Adopted Successor Execution

Added the actual state11 adopted-successor send and retry path. The retained
active gate rechecks the original adoption receipt, saved link, preparation,
source dependencies and current control before the original Provider can send.
Dispatch reads and verifies the registered successor bundle and its source
artifacts, measures the original request and returns the accepted role result
to the original decision root. Retry retains the same step, logical ordinal,
adoption and original request. State10 remains unsendable.

Four actual graph/SQLite/offline-model consumers passed individually. They
cover one accepted send/role registration and no-write replay, invalidation
before the final send, retained close/drain during cancellation, and a due
retry using the original preparation without counting another logical step.
Two new settlement fault regressions first reproduced missing-table errors
being lost after caller cancellation/late cleanup; after the owner-side health
broadcast fix, 53 model, retry and architecture cases passed in 196.776s with
no skips. Strict nonincremental mypy passed 11 changed production modules.
Exact failures, commands and scope are in
`session-a-successor-execution.md`; the independent narrow static review is in
`a109-review-result.md`.

This round is not production Owner/RunDriver, CLI/bootstrap, desktop or
installed-distribution acceptance. It does not select state11 in production,
introduce credentials, paid calls, public APIs, migrations or dependency
changes. Historical Runs/checkpoints are not rewritten. Production Owner,
retained pump, shutdown and profile wiring remain required before the complete
A6/B6 lifecycle can be claimed. Concurrent A2 indexing/validation/telemetry,
desktop and repair changes are preserved and not included.

## A110 - Retained Compaction Driver

The explicitly bound state11 RunDriver now calls original ready publication,
replacement measurement, successor registration and conditional adoption at
their stopped boundaries. Graph operations still own preparation, logical
counting, send and retry. Pause/cancel/fault priority remains in the original
turn; passive waiter cancellation retains the publication worker and claim.
Only state11 gains compactor/successor typed-limit termination through the
existing original proof/receipt/drain service. State10 stays unsendable.

Six new actual graph/SQLite/offline-model tests passed in targeted runs:
three pump consumers and three compactor-limit/refusal/fault cases. The final
positive pump plus old logical-limit pause test passed88.320s; three other old
failure tests passed96.256s; architecture4 passed1.771s. Strict nonincremental
mypy passed4 production modules. Independent narrow static review found no
definite blocker. Exact timing, prior fixture failures and evidence limits are
recorded in session-a-compaction-driver.md and a110-review-result.md.

The pump starts from empty graph history with its original activity owner;
source selection/offline response content and SQL Run creation remain explicit
fixtures. No production profile/Owner/CLI/desktop selection is claimed. A
non-useful or unavailable summary refuses at the original boundary; original
input fallback requires B144's separate durable decision/version. Automatic
selection and same-source suppression also remain open. No paid request,
credential, migration or dependency change, no historical rewrite or push.
Concurrent A2 product integration and all other writers' changes are preserved.

## A111 - Original-Input Fallback Decision

Migration47 and the internal CompactionFallbackService now retain a positive
decision after an accepted, already evaluated no_benefit/capacity_exceeded
summary. The original stopped reader covers intact exchange/ready/evaluation,
same-Provider measurement, original ordinary input capacity and final current
source/control verification. The immutable row and receipt commit together;
SQL makes fallback and successor mutually exclusive. No task step, refund,
link, adoption or send is inferred from this record.

A Run-local suppression key retains ordered whole-source facts/validity,
configuration and policy while excluding request/assembly/selection IDs.
Both summary registration and the original logical-count transaction check
it; existing preparation/retry receipts retain their prior replay path.
Corrupted persisted scan documents fault, while the explicit same-source
rejection stays a business refusal.

Nine new runtime, four old compatibility, three migration and four architecture
cases passed in focused runs without skips. The final two changed SQL-order
tests passed122.374s; affected suppression plus four compatibility passed
152.867s; final migration/architecture7 passed4.234s. Strict4 passed and narrow
independent static review found no remaining definite blocker. The initial
fixture-capacity and AdmissionDenied-inheritance failures are preserved in
session-a-compaction-fallback.md; reviewer evidence is a111-review-result.md.

This is an internal accepted/non-useful decision, not the new graph fallback
route. Candidate-invalid and final nonretryable failure classifications,
automatic selection, production profile/Owner/CLI and installed compaction
remain open. State9/10/11 checkpoints and ordinary request IDs are unchanged;
A6/B6 and the full A goal remain incomplete. No paid call, real credential,
dependency/distribution change or push. A2 product integration and unrelated
shared worktree changes remain outside this commit.

## A112 - Candidate Rejection Integration

The accepted-exchange candidate-rejection decision is stable in original
`4eeb04c`, integrated by B as main `09c35d1` during the user-authorized worktree
cleanup. The original source blobs match; no duplicate cherry-pick is needed.
It retains exact rejection evidence and original input without granting a
route or send. Final nonretryable failure remains a separate, unimplemented
classification; its explicit requirements are in `a112-failure-evidence.md`.

## A113 - Active Continuation Selection

The explicit state12 active compaction_ready route now selects only an already
registered fallback or successor after original live proof and current
source/control verification. Fallback evidence is read and reconstructed
without invoking stopped-only selection/publication. Full original attempt,
retirement, source bytes, formal metadata, ordinary capacity and same-Provider
replacement measurements are rechecked. Missing decisions and corruption do
not become fallback. A successor is selected before preparation/adoption.

Eight new real graph/SQLite/offline-summary consumers and eleven existing
compatibility/architecture checks passed in focused runs, without skips.
Seven production modules passed strict nonincremental mypy. Narrow independent
review found a persistent receipt conflict classification issue, now fixed and
covered by a real SQLite regression. Initial stopped-registration reuse and
two cancellation-fixture mistakes are retained in
`session-a-compaction-continuation.md`; final cancellation passed49.553s and
preserves unknown while proving only original local termination.

This round does not prepare/count/send a fallback, enable state12 successor
execution, choose a production profile, or complete A6/B6. Those remain the
next business integration boundaries. No dependency/migration/public API,
paid request, distribution, old Run rewrite or push. The existing A112
worktree was reused, and all shared A2/C/L/model changes remain untouched.

## A114 - Original-Input Fallback Preparation

State12 now prepares the registered original input under the actual active
prepare_fallback_step owner and complete fallback/source evidence. It reuses
the sole ModelGateway transaction, counts one logical step, and preserves the
ordinary request/input identity. The logical receipt binds the full fallback
decision; reentry revalidates current evidence before returning the same step.
When the summary used the final slot, the original ordinary request receives
a typed limit without a new step, attempt or artifact.

Ordinary preparation is refused before prior/limit shortcuts, and ordinary
model dispatch remains explicitly disabled for fallback. Lookup follows the
original summary registration and validates SQL/JSON identity, both fallback
forms and orphan receipts. Independent narrow review found and closed two
lookup weaknesses; it found no remaining definite blocker in the final diff.

Nineteen distinct tests passed in focused runs, without skips; the final
eight-case batch passed311.699s. Seven production modules passed strict
nonincremental mypy. Initial fixture/environment failures are recorded in
`session-a-fallback-preparation.md`. This is actual graph/SQLite preparation
with offline summary HTTP, not production Owner/CLI/desktop compaction. Send,
retry, role adoption and production selection remain next steps. A6/B6 and
the overall A goal remain incomplete. No migration, public schema, dependency
version, paid request, distribution, historical rewrite or push. No new
worktree was created; Langfuse deletion is respected. Only this round's
models.py preparation hunks are included, preserving concurrent cleanup,
telemetry, desktop and design changes.

## A115 - Original-Input Fallback Execution

State12 now has explicit FallbackModelDispatch and original active send/retry
checks through GraphCoordinator.verify_fallback_step. The sole Gateway reuses
the registered ordinary input, existing Provider/meter/credentials and original
logical receipt. Reservation, byte loading, final send and retry decisions bind
the unchanged fallback and exact reserved leaf. Generic dispatch remains closed
to fallback; retries reuse the original step and never recount a logical loop.

Historical receipt verification is separate from current-owner admission, so
old requests can settle fees and resource retirement after an epoch change.
That does not grant the old identity current Run retirement or another send.
Both Gateway decision_source and the actual RoleCandidateService adoption and
replay path verify the original fallback receipt. Preflight storage corruption
seals shared health before Provider allocation.

Seven new and ten existing tests passed in focused runs, without skips. Final
eleven-case compatibility/epoch/architecture batch passed198.304s; eight changed
production modules passed strict nonincremental mypy. The new source-fault
window and initial assertion mistakes, exact commands, APIs and fixture boundary
are recorded in session-a-fallback-execution.md. Independent narrow static review
identified the retry post-read binding comparison, which was added; final role
path and source-fault checks were additionally covered by targeted tests.

This is actual state12/SQLite/offline-Provider execution, not production
Owner/RunDriver/profile/CLI or installed desktop compaction. State12 successor
execution, final failed-summary fallback classification, automatic selection
and production assembly remain open; A6/B6 and the overall A goal are not
complete. No migration, public schema, dependency version, paid request,
distribution, historical rewrite, new worktree or push. User-deleted Langfuse
was not restored. Only A115 hunks are staged in shared model files; concurrent
model cleanup, telemetry, desktop and design changes remain outside this round.

## A116 - State12 Adopted Successor Execution

The actual state12 useful-summary route now consumes the original successor
preparation, stopped adoption, active adoption proof, Provider dispatch and
retry services. Its current decision basis follows the adopted successor while
the root ordinary request and context remain unchanged. Version groups separate
state10/11 old routing, state10/11/12 preparation/link and state11/12 sending.
State12 must use the durable continuation route; both old successor route
entries refuse before their callback. State10 remains unsendable.

Five new and seven existing compatibility/architecture tests passed without
skips. The eleven-case batch passed in 577.128s; the final changed positive test
passed in 130.402s. Strict nonincremental mypy passed six production modules, and
narrow independent static review found no definite blocker. The initial
state12 preparation rejection, exact scope and commands are recorded in
session-a-state12-successor.md. B165's accepted-result/graph-save-failure
consumer is reused, not rerun. All commands and fixture resources have ended.

This is actual state12/SQLite/offline-model business integration using explicit
Run/source fixtures. Retained RunDriver, production Owner/profile/CLI,
terminal-limit integration and installed compaction remain next steps.
Automatic selection and final nonretryable failed-summary classification also
remain open; A6/B6 and the overall A goal are incomplete. No graph/checkpoint
migration, public schema, dependency, paid request, real credential,
distribution, new worktree or push. Langfuse remains untouched after the user's
deletion. Shared model cleanup, telemetry, desktop and design edits are
preserved outside this commit; this is not a clean-build acceptance claim.

## A117 - State12 Retained RunDriver

The original retained RunDriver now accepts explicit state12 compaction services.
At the stopped ready boundary it registers a useful successor or independently
proven original-input fallback. Only exact candidate-invalid rejection or an
explicit no-benefit/capacity measurement can enter fallback; other source,
control, storage or missing-evidence failures remain refusals. State11 keeps
its old refusal semantics and state10 gains no sending/terminal authority.

State12 retry polling uses the original transactional resolver without sending
or recounting. Root, compactor, successor and fallback typed limits retain the
original checkpoint/receipt/drain requirements through atomic failure settlement.
Original publication, turn, HTTP close and cleanup owners survive passive caller
cancellation; no claim is released before the original work is drained.

Fourteen distinct tests passed without skips: eight new actual retained-pump or
limit consumers, two old-version compatibility cases and four architecture
checks. The useful-successor case passed in 107.550s. The thirteen-case batch
took 508.106s with one fixture envelope indexing error; its corrected retry case
passed in 111.657s. The production code was unchanged for that correction.
Strict nonincremental mypy passed all four changed modules; independent narrow
static review found no definite blocker. Full commands and limitations are in
session-a-state12-run-driver.md. All command sessions and fixture resources ended.

Run/source creation, summary selection, response content and configuration
loading remain explicit fixtures. Production AgentExecutionOwner/profile/CLI,
automatic selection, final nonretryable failed-summary classification and
installed compaction are still open; A6/B6 and the overall A goal are incomplete.
There is no public schema, migration, dependency, graph/checkpoint migration,
paid request, real credential, distribution, new worktree or push. User-deleted
Langfuse remains untouched. Concurrent model cleanup, telemetry, desktop and
design edits are preserved and not included. This is shared-checkout evidence,
not clean-build acceptance.

## A118 - Profiled Automatic Compaction Owner

Explicit FrozenRunProfile version3 now freezes the state12 fallback graph,
attempt adapter, automatic-selection policy and compactor instruction fingerprint.
Actual create_profiled and the original AgentExecutionOwner compose retained
automatic selection, ready/replacement, adopted successor and original-input
fallback using the original graph, model, credential and cleanup owners.
Selection is bounded to complete contiguous optional formal results, retains
recent groups and reuses original registration; old profiles are not upgraded.

Thirty-two distinct tests passed without skips, including three actual Windows/
SQLite/offline-Provider Owner paths and two old Owner compatibility cases. Strict
nonincremental mypy passed nine production modules. Original state7-only creation/
ledger and missing reader composition refusals were corrected and retested.
Independent narrow static review found no remaining definite blocker, including
a separate review of the final additive compactor-instruction field. Final
creation/fingerprint tests cover that addition; the long Owner cases were not repeated. Exact commands,
timings, initial fixture errors and shared dirty-byte caveats are recorded in
session-a-compaction-execution-owner.md.

Normal CLI/desktop profiles remain unchanged; explicit preset publication,
summary capacity/final-failure policy and installed compaction acceptance remain
open. A6/B6 and the overall A goal are incomplete. All commands ended; no public
schema, migration, dependency, distribution, paid request, historical rewrite,
new worktree or push. Langfuse remains untouched after deletion. Concurrent
model cleanup, storage, telemetry, desktop and design work is preserved.

## A119 - Explicit Desktop Compaction Composition

The existing trusted DesktopExecutionOptions now accepts exact profile3/state12
with the attempt protocol. Actual run_desktop plus authenticated loopback HTTP
prepares/confirms the original profile, starts the original Gateway/pump and
serves logical observation. Duplicate confirmation refuses; secretless resolve
returns the same receipt. Repeated cancellation retains the original HTTP close,
lease and claim until cleanup, followed by one cancelled result and zero reserves.
Generic-model composition refuses this profile before Listening or sending.

Ten distinct new/compatibility/architecture tests passed without skips; the two
new actual desktop cases took55.946s. A stale catalog8 test expectation was
updated to published14 and passed in4.204s. An existing mixed-binding type
inference error was fixed without changing validation. Exact commands, first
discovery interruption and shared bootstrap/SQLite/model byte boundaries are in
session-a-compaction-desktop.md. This is source/in-process HTTP evidence, not
installed desktop or the unchanged20-second product startup gate.
Strict nonincremental mypy passed both changed production modules; all command
sessions and fixture cleanup completed.

Normal CLI/preset/profile-registration publication and automatic product
selection remain closed; no new wire, capability name or migration is added.
Summary capacity/final-failure policy, installed compaction, B6 and the overall
A goal remain open. No paid requests, real credentials, new worktree,
distribution or push. Langfuse remains untouched; concurrent files are preserved.

## A120 - Explicit Compaction Registration And CLI

The opt-in normal CLI `--desktop-compaction-agent` and trusted
`run_desktop(compaction_agent=True)` now select the original combined catalog,
profile3/state12 and frozen automatic formal-history policy. The independent
`desktop-profiles.v4` API keeps original proposal/CAS/receipt rules, projects the
frozen compaction policy/instruction and reads old history without upgrading it.
Old domains explicitly refuse profile3. Contract release2.15.0 is additive;
generation remains v2 and the metadata/default modes stay unchanged.

260 distinct focused tests passed across registry/old-mode compatibility,
authenticated API, actual fd3 CLI restart, real dynamic Gateway/control/retained
shutdown, architecture and the full236-case contract check. Initial failures are
retained: one20-second CLI startup timeout under concurrent tests and one
30-second confirm response timeout. The isolated CLI case passed in24.403s
including both launches; the final actual request/control/exit case passed
in72.077s. No product timeout was raised. A-BUG-012 remains open and new
A-BUG-016 tracks confirm responsiveness; they are not declared fixed by the
functional passes. Independent narrow static review found no definite blocker.

Exact APIs, commands, timings, typecheck exception and shared source hashes are
in session-a-compaction-profile-publication.md. Tested bootstrap/catalog and
model cleanup include preserved concurrent hunks outside this commit, so this
is not clean-build or installed acceptance. Electron/main selection, summary
capacity/final-nonaccepted fallback, installed compaction and full B6 remain
open; the overall A goal remains active. No dependency, migration, paid request,
real credential, distribution, new worktree or push. Deleted Langfuse was not
restored or exercised. Only this round's owned files/hunks are committed.

## A121 - Original Final Summary Failure Inspector

Added the independent read-only `StoppedCompactionFailure.inspect(expected)`
over the original coordinator, actual stopped proof and original Gateway/source
ledger. The first explicit policy supports only retired `MODEL_RESPONSE_INVALID`
with complete original request/result, exact latest attempt, original ready retry
receipt when applicable, initial usage/charge and actual source bytes. Unknown,
unretired, retrying, cancellation and source/control faults remain refusals.
Current late usage can change without rewriting initial failure evidence.

Eight distinct new cases and five accepted-path/architecture regressions passed
in focused groups. The first seven-case run exposed two business-refusal
misclassifications in the new code; the explicit AdmissionDenied rethrow closed
both, with the added uncertain-attempt matrix passing alongside them in69.600s.
No product timeout or old model/retry policy changed. Normal-import strict mypy
passed the new module. Independent policy analysis was performed, not a final
independent implementation review. Commands, failure history, shared-source
hashes and exact API are in session-a-compaction-failure-evidence.md.

No fallback receipt/suppression, original-input capacity decision or graph
continuation is granted by this inspector. Those require the next business
round and B's separate explicit state13 design; state12 and old Runs remain
unchanged. No migration/schema/profile/public/desktop/installed claim, paid
request, new worktree or push. Shared concurrent modifications are preserved;
Langfuse was not restored. The overall A goal and B6 remain open.

## A122 - Durable Failed Summary Fallback Decision

Added `FailedCompactionFallbackService.register(expected)` over A121's original
stopped failure. It rechecks original evidence/current sources, remeasures the
complete ordinary input using its original Provider, and commits failure evidence
registration, immutable decision, original receipt and same-source suppression
atomically. Only locally retired `MODEL_RESPONSE_INVALID` is eligible; unknown,
unavailable, retryable and source/control failures remain refusals. Replay does
not republish/count/send; historical reads do not grant current authority.

Migration0049 adds the separate failure table and extends the exactly-one
decision receipt guard, preserving old rows and mutual exclusion with ready,
replacement/successor and accepted-summary fallback. The independent historical
loader verifies preparation, original request/result, retirement, initial usage,
ready retry receipts and complete binding. The result has disposition
`summary_failed`, original ordinary input and `compaction_fallback_<binding hash>`.

Twenty-three distinct tests ultimately passed without skips:8 migration,9 actual
offline failure service,2 old fallback and4 architecture cases. Normal-import
nonincremental strict passed3 changed modules. Initial two loader return types
were fixed; two wrong unittest selections are recorded as loader errors, followed
by the precise old candidate case passing. Commands, timings, shared-source
hashes and API/receipt semantics are in session-a-failed-summary-fallback.md.
No independent final review or clean-build/installed acceptance is claimed.

This decision does not implement B170's separate state13 route, count or send
an ordinary step, or change published state12/profile/CLI behavior. Those active
proof and current-authority consumers remain next; B6 and the overall A goal
stay open. All resources and commands ended. No paid request, new worktree,
distribution, dependency, public schema or push; deleted Langfuse and concurrent
source changes were left untouched.
