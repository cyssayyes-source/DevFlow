# A1 上下文工程交付记录

## R0 基线与边界

- 基线 `195de15748b8983017694e17e82532b2b549dd8c`。自动历史提交 `524ab4e` 使用 `logical-run.v1` 的 `history_selection=automatic.v1`。原生创建意图冻结顺序、消息 ID、版本和内容摘要。运行时数据分别落在 `run_inputs` 与 `run_source_messages`。
- 历史读路径涉及 `runtime/runs.py`、`tests/runtime/test_runs.py` 与 `tests/models/test_logical_http_success.py`，诊断复用 `tests/runtime/history_selection_probe.py`。HTTP 验收发现 `runtime/agent_sources.py` 的控制上下文仍拒绝原有 planner 工具快照。本批同步修复该检查及 `tests/context/test_builder.py` 的旧角色断言。`runtime/model_retry.py` 将同一操作的时间传给证据核验的两个调用点，补齐基线重试路径遗漏的参数。共享目录的 README、R1 报告、R1b 基准、Memory 模块、`0051_memory_records.sql` 及其测试由现有工作流维护。
- 主链为桌面逻辑生成 → `RunCreationIntentService` → `RunService` → `AgentSourceService` 与 replay source → `GenericContextBuilder` → manifest/SourceGuard → 模型发送、响应采纳和工具准入。`builder_v2.py` 继承 `builder.py` 的选择与容量逻辑，服务于角色、控制与现有压缩上下文。角色链使用 `context.v2` 和 `model-attempt.v1`。
- 固定语料复用逻辑 HTTP 正式回复、工具调用分组、角色状态和 R1 四响应场景。基线定向测试 135 项中 134 项通过，既有 `test_only_actor_has_execution_exposure` 对 planner 的断言失败。桌面完整契约检查在 `generate-backend-contracts.mjs --check` 报生成件过期。
- 首段验收以固定的长历史 UTF-8 边界、逻辑 HTTP 两轮正式回复、创建意图重试及接入 Provider 的语义历史为准。原有容量选择、来源失效、历史显式模式和已持久化快照继续由现有契约验证。若历史候选有缺失来源，确认沿当前来源校验拒绝。回滚仅涉及候选读取边界，已保存的 Run 无需数据回滚。

Windows 11，Python 3.13.9。`uv run --no-sync python -m tests.agent.r1b_benchmark --output <空目录>` 的一次基线采样完成四次受控模型请求。从提交到终态 32.92 秒，运行驱动 CPU 24.98 秒，事件循环延迟 P95 为 117 毫秒，最大值为 1579 毫秒。采样期间宿主有并发任务，该记录用于定位，不作为发布或性能收益结论。

## 固定历史语料

`uv run --no-sync python -m tests.runtime.history_selection_probe --lengths 16 100 --samples 1 --output <报告路径>` 复用 R1 的冻结历史语料。报告记录实际 manifest 的选取顺序、来源 ID、投影和省略字节、计量品质，以及构建 wall/CPU 时间。报告字段来自装配结果和固定测试输入。

| 历史消息 | 本次复测 SQL / 来源 JSON 解码 | 当前管线 wall / CPU | 历史原文 / 单元字节 | 固定计数器估算值 |
| --- | --- | --- | --- | --- |
| 16 | 231 / 56 | 0.84 / 0.75 秒 | 7360 / 20208 | 21318 |
| 100 | 1155 / 308 | 4.13 / 3.97 秒 | 46000 / 126300 | 127326 |

表内 SQL 和解码来自有诊断采样。wall 和 CPU 来自另一次无诊断采样。100 条语料在旧 `3947ff9` 来源读路径上的对照为 2448 次 SQL 和 1004 次来源 JSON 解码，差异归于此前 R1 的来源改动。该语料从已冻结输入开始，没有模型请求。实际 Provider 投影与请求次数由两轮 HTTP 验收另行核对。

## 当前任务与工具结果

- `context/working_memory.py` 从已绑定角色快照纯投影模型所需字段。Planner 看到完整步骤，Actor 和 Evaluator 看到当前步骤及依赖的候选详情，Reporter 看到步骤接受状态和证据。原始用户输入及冻结验证要求继续通过原来源装配。步骤接受记录按 Run、计划版本、输入水位、前置接受和证据来源复核。无效接受记录在投影时排除，账本仍拥有作废写入。暂停、停止及等待状态由现有准入流程拦截。新快照使用 `devflow.agent-state.v2`，既有 v1 快照继续使用其原消息字节。
- 用固定的 72,120 字节工具结果复现旧回放的 `CONTEXT_REPLAY_MESSAGE_TOO_LARGE`。R1 的回放变更进入 `338b199` 后，A1 在同一服务接入版本化结果投影。新回放沿用 1 MiB 组级上限，内联完整数据的上限为 16 KiB。超限结果保留原 `data_ref`、完成状态和截断标记，文本摘录预算为 8 KiB。`native.read_file` 保留完整行、路径、范围和原始文件 hash，后续按范围和 hash 通过既有工作区读取工具执行。Provider 调用、所有结果和续接仍按整组校验。已落盘旧回放沿用原版本和消息。
- 原始工具数据继续归 ArtifactStore 管理。桌面内容接口只授权读取脱敏显示产物。任意 restricted_raw 工具产物的模型侧分页读取仍缺少已接入的授权工具，通用结果保留有界 JSON 摘录和原引用。单行超出摘录预算时走 JSON 前缀，当前文件工具按行读取。

## 验证

- 首段 Windows 原生后端离线 HTTP 测试通过，实际请求走过 planner、actor、evaluator、reporter。第二轮在 prepare 之后加入新消息、改变页面并重试幂等键，随后核对 SQLite 快照、实际 manifest 和出站请求。两轮请求保留原历史次序及正式答复。
- 定向历史、Builder、角色集成回归 59 项通过，重试回归 4 项通过。接入 Working Memory 后，角色来源、重试来源和 Windows 离线 SDK 15 项通过。
- 角色投影回归覆盖旧角色快照重开、已接受依赖、撤销原证据、暂停准入和冻结验证要求。工具回放回归验证 OpenAI 路径的旧版本消息按原字节重开，以及 DeepSeek 路径的小结果完整回放。另有 4 项 model-attempt 协议回归通过。
- Windows DeepSeek 离线 SDK 以超过 65,536 字节的实际文件读取验证有界投影。后续请求观察到小于 16 KiB 的工具消息，以及与原调用配对的 ID，再经原工具按 hash 读取目标行。6 次实际 SDK 请求、2 次成功工具操作，正式结果含目标标记。新角色与工具投影接入后的 Windows 两轮 HTTP 场景复测通过。
- 最后一次 Builder、Run 与验证准备回归共 50 项通过，strict mypy 检查 7 个生产文件通过。共享工作区基于 `1637976` 的四响应功能采样通过，4 次请求且每个传输关闭一次。从提交到终态为 41.59 秒，驱动 CPU 为 31.97 秒，事件循环延迟 P95 为 72 毫秒，最大为 2058 毫秒。该采样同时包含 A1 与 R1 源码，耗时和最大延迟仍超 R1b 目标。原始报告位于 `.local/context-a1-r1b-final/report.json`。

## 未通过的验收门

- `uv run --no-sync python -m contracts.check` 发现已发布的 `schemas/logical-run-v1/run.schema.json` 与冻结基线不同。桌面 `npm run contracts:check` 报 frozen backend bundle 过期。打包 Electron 与实际 Provider 验收仍待完成。
- R1 的端到端耗时与 loop lag 门仍未通过。A1 合流还需补齐安装态和在线 Provider 验收，A2 等待合流。

## A1 提交复验

- `dc1f466` 的独立工作树通过 64 项 Run 创建、幂等意图和 Builder 回归，以及 243 项契约行为测试。后端冻结指纹差异追溯到 `524ab4e` 向 `logical-run.v1` 请求增加 `history_selection`。合流时需保持已发行 v1 基线并为自动历史选择发布明确的兼容入口，同时保留旧创建意图及其已冻结来源回读。桌面单独运行 16 个生成检查，发现 6 个生成件的源 hash 滞后，涉及 `15e6496` 的 `contracts/validation.py` 及 `524ab4e` 的 `contracts/desktop_generation_v1.py`。共享契约及生成件由合流写者处理。
- 两次源码 Electron 用例都完成启动并发出一次离线模型请求，任务已在后台运行，但客户端确认请求报 `GENERATION_TIMEOUT`。运行视图已启动 follow-up 模式时隐藏了原回执查询。修复让待核实的发送保留查询入口，Playwright 回归先复现原界面失败，再验证修复后只查询一次原回执、保留同一 Run，且没有重发。
- 在独立工作树，用 `dc1f466` 归档的后端与修复后的源码 Electron 复验。诊断夹具在回执为空时点击查询，实际调用 `generation:resolve-run` 一次。场景完成暂停、继续、补充指令、取消、唯一终态和同配置重启，共一次离线 SDK 请求，历时 95.33 秒。该次复验经过确认超时恢复路径，安装包与在线 Provider 待验。
- 会话重载分批加载时，自动滚动事件可能在后续内容增高后才送达。由移动端恢复桌面时，浏览器也可能先按中间布局收紧滚动位置，再派发滚动事件。修复保留这两种情况下的跟随状态。回归等待新内容实际渲染，再核对靠底、向上阅读位置及切换会话后的恢复。Microsoft Edge 的 `--conversation` 连续 10 次通过，默认发送、`--sources`、`--receipt-recovery` 与桌面 TypeScript 构建检查通过。
- Windows 离线 HTTP 模块在独立工作树显式绑定该树的 `backend/src` 后复跑，3 项通过，包含原生两轮续聊与回执回读。
- 扩展回归 131 项，127 项通过。OpenAI 和 DeepSeek 各有两项回放测试的物化次数断言失败，实际为 0，期望为 1 或 2。用 A1 前的 `1637976` 归档单独复跑这四项，均得到相同结果。该差异归于已有回放缓存路径。
- 桌面修复已提交为 `94c53ed`。后续修正回放断言，验证热缓存零次重复物化、两次独立读事务都检查来源，以及来源撤销后拒绝继续读取。OpenAI 和 DeepSeek 两个 Windows 回放测试类共 20 项，在独立工作树和主工作区均通过。
- Windows 离线 HTTP 回归覆盖显式来源首轮及自动历史续聊。自动历史准备完成后，以同一幂等键换成显式模式会返回 `GENERATION_CONFLICT`。原请求重试仍取得同一冻结意图，确认和回执查询成功。该模块 3 项通过。

## 契约合流交接

逐文件对账确认，当前只有 `schemas/logical-run-v1/run.schema.json` 与冻结基线不同，现有公开文件均已入基线。用 `524ab4e^` 的原 schema 计算规范指纹，与所有已发布记录一致。

建议在新的逻辑请求与桌面准备契约中声明自动历史。当前 `PrepareRequest.request` 和 `PreparedGeneration.request` 均引用已发布的 `CreateLogicalRunRequest`，桌面客户端还会逐字段核对准备回执与实际发送请求。新协议需在两端同时验证，沿用已有冻结选择，并保持回显的 wire 请求与原请求一致。持久化读取保留旧意图的原文、摘要和来源集合。原 Owner 可确认仍有效的原意图，换 Owner 后继续通过现有无密钥查询路径回读，确认权限仍由原 Owner 检查控制。

合流测试需覆盖已发布 v1 字节与冻结基线、旧客户端显式来源、新客户端自动历史、升级前已冻结但未确认的意图，以及跨版本重试时请求摘要与原回执的对应。通过后重新生成桌面契约并跑完整打包验收。

## 自动历史的版本化入口

- 旧 `logical-run.v1` schema 恢复为已发布内容。显式来源继续使用 `/desktop-generation/v2/prepare`。自动历史由桌面 main 在协商 `desktop-generation.v3` 后发送给 `/desktop-generation/v3/prepare`，内层请求为 `logical-run.v2`。这条请求要求 `history_selection=automatic.v1`。外层准备回执回显原 wire 请求，确认、查询与撤销沿用 v2 的回执协议。
- v3 准备入口映射到现有持久化意图表示。复用相同幂等键并发送等价自动历史请求，可取回旧自动历史意图原 ID、摘要和冻结来源集合。已确认 Run 的来源快照和回执继续按已持久化的授权事实读取。显式来源与自动历史各自绑定原幂等意图。
- `contracts.check --base-ref b65c02d` 验证 47 个 schema、20 份发布基线、244 项测试。桌面 16 个生成检查和完整构建通过。桌面 codec、客户端、broker、IPC 与后端启动测试共 54 项通过。Windows 真实 loopback 续聊及清理 3 项通过。逻辑创建、创建意图与 generation API 28 项通过，覆盖升级前冻结意图的回读和确认。
- Windows 源码进程验收从固定 Git 树启动，完成 v3 准备、v2 撤销、安全退出、同一数据库重启和原意图查询。凭据读取 0 次。严格 mypy 检查 6 个变更模块通过。
- Windows x64 未签名包已生成并校验全部 20,860 个文件，payload SHA-256 为 `19588107b567b4de221e13b62186e4e84d2188e1cfdb48ed5aa4d868ea2f6648`。包内后端诊断在 11.20 秒完成 Listening 并安全退出。独立启动器从含空格和中文的相同迁移目录启动包内后端，13.91 秒完成握手并报告 ready。完整 Electron 验收两次均在发送前遇到 `BACKEND_STARTUP_TIMEOUT`。该候选的安装态流程尚未通过。

### Windows 打包运行诊断

- 基于原包 `19588107b567` 的临时 ASAR 副本，将启动等待从 20 秒调至 100 秒。两次全新 profile 启动在窗口可交互后约 48.21 秒和 22.15 秒达到 ready。第一次在原夹具的 TLS 等待窗口内未收到字节。第二次真实 SDK 连接本机 TLS 监听器，第一次尝试达到模型超时后发生一次模型重试。两次各有一次主进程凭据读取和一次确认。生成请求走 `desktop-generation.v3` 和 `logical-run.v2`，SQLite 落盘 `automatic.v1`，每个 profile 各创建一个 Run。
- 在第二次诊断的原 profile 上重启，通过界面查询原回执一次。查询返回同一冻结意图和原 Run 的创建回执。重启期间凭据读取、确认和新增模型连接均为零，SQLite 仍只有一个 Run、一个终态事件，工作区 claim 已释放。
- 以上结果验证打包代码的 v3 发送与跨重启回执恢复。完整安装态夹具仍有启动时限和受控传输等待失败。R1a 原启动门继续待验，真实 Provider 未调用。

### 与 Memory 和 R2 的合流验证

- 在独立工作树叠加主工作区的 Memory、R2 和自动历史改动，保留 `bootstrap.py` 的 Memory 初始化、`ownedBackend.ts` 的环境配置和源码 Electron 的 R2 测试分支。将 38 个自动历史相关文件同步到主工作区，并逐文件比对测试版本。
- 合流验证通过 244 项契约测试、16 个桌面生成件检查、桌面构建、41 项桌面逻辑生成与记忆候选测试，以及 10 项 Windows 生成、续聊和启动集成测试。19 项 Memory 测试通过，覆盖数据库升级、候选确认、撤销与来源复核。浏览器通过原回执恢复和会话滚动回归。
- 源码 Electron 诊断使用后端树 `1335b6bcab53948133cf6c18f62aeba992395283`，临时将启动等待调至 100 秒，并让夹具通过界面查询一次未知回执。一次发送、一次凭据读取和一次离线 SDK 请求，随后通过暂停、继续、补充指令、取消、唯一终态和同配置重启。共耗时 106.66 秒。正式 20 秒启动门、完整安装态和在线 Provider 仍待验收。
