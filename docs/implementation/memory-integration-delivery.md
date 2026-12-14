# 跨 Run 记忆合流

## 三层架构重评估（阶段一）

记忆边界已明确为 Working Memory、Short-Term Memory 和 Long-Term Memory。阶段一的内部不可变 DTO 与端口位于 `backend/src/devflow/memory/layers.py` 和 `backend/src/devflow/memory/ports.py`，用于隔离 Run 投影、Session 连续性和跨 Session 记忆检索。

这次整理没有新增数据库表，也没有改变现有 `memory_records`、候选生命周期、scope/revision 或 SourceGuard 行为。FTS 检索适配留在阶段三，LanceDB 仅作为默认关闭的可重建派生索引候选。

## 阶段二短期快照与恢复引用

已实现 Session 动态分页、Run 事件窗口、输入游标、partial 标识及来源哈希。真实压缩流程测试验证了采纳前不返回摘要、采纳后读出摘要与 manifest、输入修订后移除摘要引用。checkpoint 仅记录业务库中的位置与版本。下一步接入运行时的实际来源复核和 Context 选择，保留冻结历史与原始恢复路径。

本批使用项目虚拟环境运行 `python -m unittest tests.memory.test_layers tests.memory.test_short_term tests.memory.test_memory_service tests.memory.test_candidates -q` 和 `python -m unittest tests.memory.test_continuity -q`，分别通过 34 项和 1 项。另通过 `python -m mypy --strict backend/src/devflow/memory`。

## 既有长期记忆交付

业务库通过现有迁移器从 50 升级到 52。`0051_memory_records.sql` 注册记忆 revision、作用域设置、遗忘记录及 FTS 索引。`0052_memory_candidates.sql` 注册候选和终态来源视图。两步在同一迁移事务中执行。桌面使用 SQLite 3.42 及以上版本支持 FTS secure-delete，并在启动时检查 FTS 索引及其与 active revision 的一致性。需要重建时，`rebuild_search_index()` 从业务库的 active revision 重新生成索引。

## 桌面后端管理入口

桌面握手声明 `memory.v1`。受信桌面客户端使用当前握手凭据发起 `POST /memory/v1/{operation}`。请求 JSON 包含当前 `instance_id` 和 `scope`。用户作用域传 `scope: "user"`，后端在独占数据目录内将其绑定到稳定的本机所有者身份。项目作用域传 `scope: "workspace"` 和已注册的 `workspace_id`。读写在原业务库的同一快照或事务中核对项目身份。

| 操作 | 其他请求字段 |
| --- | --- |
| `list` | 可选 `include_inactive`、`limit` |
| `get` | `memory_id`，可选 `revision` |
| `search` | `query`，可选 `limit` |
| `save` | `kind`、`details`、`idempotency_key` |
| `revise` | `memory_id`、`expected_revision`、`details`、`idempotency_key` |
| `revoke` | `memory_id`、`expected_revision` |
| `forget` | `memory_id` |
| `set-recall` | `enabled`、`idempotency_key` |

写操作须带 `user_intent: true`。`details` 包含 `title` 和 `content`，可附 `keywords`、`applies_when` 和带时区的 ISO 8601 `expires_at`。成功响应包含 `contract_version`、`instance_id` 及相应的 `record` 或 `records`。版本冲突、记忆不可用和敏感文本拒绝以稳定错误码返回。关闭某个作用域的召回会清空该作用域的搜索结果，记录仍可按 ID 查看。

## 验收范围

- 正式迁移覆盖已有业务数据升级、第二步失败时两步回滚、重启、备份、旧版本拒绝打开及 FTS 检查和重建。
- 真实后端进程通过 loopback 覆盖鉴权、拒绝指定用户身份、注册工作区隔离、幂等重试、敏感文本拒绝、修订、停用、遗忘、重启换实例和作用域开关。
- 后端 wheel 在独立目录中通过业务库初始化、索引校验和显式读写验证。Memory 19 项、桌面启动和 HTTP 22 项、Context 211 项及契约 243 项通过，Memory 与 API 接线通过严格 mypy。
- 完整存储回归 330 项，2 项失败、11 项报错、1 项跳过，与 B1 干净基线记录的计数一致。桌面所有者退出的两项超时在干净基线 `1637976` 上复现。

## B2 候选审查

业务库继续升级到 53。迁移 `0053_memory_candidate_files.sql` 保存候选明确选择的工作区相对路径。拒绝候选或遗忘对应记忆时清理这些路径。桌面握手新增 `memory-candidates.v1` 能力，候选操作继续通过已认证的 `memory.v1` 通道。

| 操作 | 请求字段 |
| --- | --- |
| `candidate-propose` | `run_id`、`details`、`source_paths`、`user_intent` |
| `candidate-list` | 可选 `limit` |
| `candidate-review` | `candidate_id`、`action`、`idempotency_key`、`user_intent`，保存时可带 `edited` |
| `candidate-origin` | `memory_id`、`revision` |

工作台可对已完成的 Run 提出经验。审查面板展示已落库的 Run 状态、验收状态、正式结果、适用文件及冲突记忆原文。经验正文的依据为用户陈述。用户可接受、编辑后保存为新修订、并存、保留原记忆、拒绝或确认忘记两条。审查结果不确定时，面板使用原请求和幂等键重试。

后端在提案时读取用户选定的一到八个文件，并将文件内容 hash、根和祖先 `AGENTS.md` 的存在状态及内容 hash、已注册根身份和当前验收配置版本纳入工作区摘要。接受、替换或并存前重新读取文件，在保存事务中核对注册信息和配置。该摘要记录候选提出时的适用范围。历史来源通过终态账本与正式结果版本单独核对。

本批通过 19 项 Memory 测试、3 项真实后端启动集成测试及 14 项 Electron 客户端和 IPC 相关 Node 测试。Chromium 使用模拟桌面桥接，在 390 像素宽视口验证了提出候选、查看冲突原文、取消遗忘和编辑保存。首次保存结果不确定后，重试沿用原请求和幂等键，成功后清除待审候选。Python 严格类型检查和 Electron、renderer 的 TypeScript 检查通过。完整桌面构建在 Electron 的冻结契约校验处退出，同样的问题可在干净基线 `91de5c4` 复现。

## B2 运行时受控召回

桌面启动环境设置 `DEVFLOW_MEMORY_RECALL=1` 后，Agent 的 Planner 可从已注册的当前 Workspace 召回已确认的经验。省略该变量时运行时不读取记忆。既有 `set-recall` API 可进一步关闭指定 Workspace 的召回。

检索使用当前 Run 的用户触发消息，优先匹配标题或关键词的完整文本，再从标题和关键词查找词法命中。每次最多取回 10 条匹配记录，核对两组适用文件，选入两条经验，合计使用 4 KiB 的检索预算。运行时仅消费已绑定适用文件的候选修订。经验作为标明用户陈述的参考数据进入现有容量裁剪，优先让位于对话历史和当前指令。

SourceGuard 使用实际记忆修订、有效性版本、正式结果来源和工作区摘要。现有发送与采纳关口按当前事务的 Workspace 读取已选项，重新核对作用域开关、有效期、候选及结果版本、文件和验收配置。已冻结的旧请求在来源失效后无法发送或采纳，业务账本继续保留原始运行证据。

离线验收复用真实 Run、模型网关和 SDK，Provider 网络响应由测试固定。对照覆盖新 Session 的关闭与开启、同名查询在另一 Workspace 无命中、发送前文件变化以及响应返回前遗忘。3 项运行时验收、19 项 Memory 测试、211 项 Context 测试、3 项桌面后端启动测试和 17 项 Electron 启动及记忆传输测试通过。严格 mypy 与 Electron TypeScript 检查通过。本批复测仍遇到既有冻结契约校验失败，安装态验收待完成。真实 Provider 的任务质量、token、工具调用和缓存收益仍需在获准后按固定任务重复对照，默认开关维持关闭。

## B2 固定任务对照

评测脚本使用真实桌面后端、认证 HTTP、原模型网关和 SDK。在临时工作区通过候选 API 确认一条测试选择器经验，然后让 6 个全新 Session 回答同一任务。开关各运行 3 次，并交替每对的先后顺序。每次切换通过重启同一数据目录生效。系统指令、工具定义及固定工作区文件均有指纹。最终结果用相同的精确字符串规则判分，计划中是否送达相关记忆由真实 SDK 请求验证。

```powershell
$env:PYTHONPATH = 'backend/src'
& .\.venv\Scripts\python.exe -m tests.memory.recall_eval --output .local/memory-recall-eval
```

使用一个尚不存在的输出目录。报告记录每次请求的大小、记忆命中、Provider 用量、工具调用、从准备请求到终态 SSE 的耗时、选取延迟和事件循环延迟。SQLite 计数来自业务库 trace 回调，JSON 计数包含同一进程内的诊断解析。离线 Provider 使用固定回复及用量，其任务成功率和 token 字段仅用于验证采集。评测开启显式 `--live --credential-file <路径>` 后使用 DeepSeek，凭据文件沿用既有 probe 格式。每轮最多 6 个逻辑模型步骤及 12 个物理请求。

2026-12-11 在隔离的源码副本完成 3 对离线测量，运行前后的源码指纹一致。种子经验来自一轮有正式结果的成功 Run。

| 指标 | 关闭 | 开启 |
| --- | ---: | ---: |
| 预期的记忆引用出现次数 | 0/3 | 3/3 |
| 单次模型请求大小 | 10,031 B | 10,914 B |
| 模型请求输入 token 估算 | 11,343 | 12,258 |
| 记忆相关 SQL trace 条目/轮 | 0 | 66 |
| 召回选取用时 | 无 | 47.3–50.7 ms |
| 准备请求到终态 SSE 中位数 | 17.47 s | 16.25 s |

六轮的系统指令和工具定义指纹一致。每轮产生一次模型请求、零次工具调用，并从固定模型回复得到相同的正式答案。终态耗时包含诊断计数和宿主负载，三对样本仅作为测量记录。原始数据见 `.local/memory-recall-paired-20261211/report.json`。

安装态仍受 `logical-run-v1/run.schema.json` 与已发布基线不一致阻塞。`524ab4e` 在已发布 schema 中新增了 `history_selection`，`python -m contracts.check` 在这个文件失败。桌面生成件校验也报过期。契约版本演进和完整打包验收见[上下文 A1 契约合流交接](context-a1-delivery.md#契约合流交接)。

### DeepSeek 实测

经授权，使用官方 DeepSeek `deepseek-flash`，沿用桌面后端的流式和 thinking 配置。原任务的首次模型请求收到 HTTP 200，Planner 返回两次原生工具调用。角色指令允许 Planner 请求工具，但 attempt 结果引用的冻结 `model.v2` 契约仅允许 Actor 返回 `tool_calls`。结果校验失败，网关记为 `MODEL_REQUEST_FAILED`，该 Run 未得到正式结果。诊断证据保存在 `.local/memory-recall-deepseek-diagnostic/report.json`。

对照使用 `--plan-first`，在两个组同时要求 Planner 在需要查证时先计划，再由 Actor 读取同一份测试说明。保留原有的精确答案判分，同时记录正式答案是否包含正确选择器。两种配置都沿用原模型网关、工具约束和账本。

| 六轮对照 | 关闭 | 开启 |
| --- | ---: | ---: |
| 首次 Planner 请求包含预期记忆 | 0/3 | 3/3 |
| Run 正式成功 | 2/3 | 3/3 |
| 正式答案包含正确选择器 | 2/3 | 3/3 |
| 正式答案严格等于选择器 | 0/3 | 2/3 |
| 模型物理请求总数 | 17 | 16 |
| 工具调用总数 | 5 | 5 |
| DeepSeek 报告的输入 token | 54,059 | 50,458 |
| DeepSeek 报告的输出 token | 4,307 | 4,688 |
| 其中缓存输入 token | 31,488 | 27,392 |

六轮使用同一份源码、任务和工作区文件。首轮请求的系统指令和工具定义指纹在各组一致，启用召回使首个 Planner 请求增加 883 字节，选取耗时为 24.1–50.3 毫秒。两组都实际读取了文件。关闭组有一轮在第 6 个模型步骤后进入 `recovering`，该轮仍纳入总请求数和用量。样本只覆盖一个任务，共三对，默认关闭自动召回。原始数据见 `.local/memory-recall-deepseek-pairs/report.json`。前置探测保存在 `.local/memory-recall-deepseek-20261211/initial-attempt.json`、`.local/memory-recall-deepseek-diagnostic/report.json` 和 `.local/memory-recall-deepseek-planned/report.json`。

### Planner 工具响应修复与原任务复测

Provider、网关、采纳与回放使用同一套 Agent 尝试结果校验。Planner 的原生工具响应复用已发布的 entry-role 结构，保留原尝试编号、请求与续接绑定。公开 JSON Schema 与严格校验入口保留原行为。Windows 离线 SDK 回归验证，从 Planner 发起工作区只读调用，到同一 Planner 接收配对结果并写入唯一正式答复。

用 DeepSeek `deepseek-flash` 复跑原始任务，关闭和开启召回各一轮，均通过正式答复的精确判分。每轮两次 Planner 请求和两次工具调用。关闭组输入/输出为 6,655/293 token，开启组为 7,205/422 token。开启组两次 Planner 请求均包含预期记忆，关闭组无引用。本次复测用于确认原任务可以直接走 Planner 工具通路，自动召回继续默认关闭。数据见 `.local/memory-recall-deepseek-entry/report.json`。

本次工作树通过 245 项契约测试、两项 Windows Planner/Actor 原生读取回归、5 个变更模块的严格 mypy 检查和桌面构建。旧冻结基线问题已由[上下文 A1 合流](context-a1-delivery.md#与-memory-和-r2-的合流验证)解决。完整安装态仍待验证。

### Windows 包内桌面验收

从 `ab71f55` 的隔离 Git 导出构建全量后端 wheel，并叠加 Planner 尝试结果修复。使用同一 wheel 构建两个未签名 Windows x64 便携包。验收把包复制到含空格和中文的临时路径，通过包内 Electron、preload、IPC 与原后端进程启动。业务库中的终态 Run 使用包内服务预置。候选提出及审查通过真实界面执行。

原包 `6a72d25cf8e7` 验证了提出候选、修改适用文件后拒绝确认、同一用户目录重启恢复候选，以及编辑确认后只留下一个 active 修订和一个 FTS 命中。两个后端进程均以退出码 0 关闭，业务库无模型尝试。首次、二次从 Electron 启动调用到界面报告 ready 分别为 20.63 秒和 19.89 秒，这段计时也包含窗口创建。

打开记忆面板时，任务观察尚在加载可能使提案表单一直缺失。修复后面板跟随当前工作区的终态任务快照更新。回归脚本 `desktop/tests/memory-candidates-installed.electron.mjs` 在第一轮暂停任务快照请求，打开记忆面板后释放该请求，再从同一面板提出候选。

修复包 `f1286ecd74007acf7249d883d8037cc65f7909f70b6389369298fca576583327` 的完整 20,877 文件清单校验通过。上述场景在修复包通过，两个 ready 用时为 20.02 秒和 19.15 秒。每次均在原应用配置下启动和关闭。本次验证预置终态后的便携包候选流程，安装器升级和生产冷启动指标另行验收。自动召回维持默认关闭。

```powershell
node desktop/tests/memory-candidates-installed.electron.mjs <Windows便携包目录>
```

### 第 53 版候选文件迁移回归

新增业务库升级回归，从 schema 52 的真实迁移目录构建旧库，并保留一条已持久化的待审候选及其 Run、终态事件和 Workspace 来源记录。升级至 schema 53 并重新打开后，候选仍可按原 workspace 列出，另一 workspace 看不到该候选，FTS 不会在确认前返回其正文。用户显式接受后，记忆和 FTS 同事务可见，候选转为已处理状态，启动索引检查通过。

该旧候选没有 schema 53 新增的适用文件绑定。测试确认它不会因此进入 `WorkspaceExperienceSource` 的自动召回。完整验证命令为 `$env:TEMP = (Resolve-Path .local).Path; $env:TMP = $env:TEMP; .\.venv\Scripts\python.exe -m unittest tests.memory.test_candidates tests.memory.test_memory_service`，20 项通过。临时目录限定在仓库 `.local` 下。

同一回归还对 `0053_memory_candidate_files.sql` 注入迁移故障。失败后数据库保持 schema 52，候选仍可读取，`memory_candidate_files` 表不会半创建；随后使用正式迁移目录可继续升级到 schema 53。该故障路径与成功升级路径共用测试夹具，未保留应用或运行时副本。

后端候选确认集成新增适用文件删除负例。候选提出后删除已绑定文件会返回冲突，候选仍保持待审；文件恢复后，规则和内容均重新核对通过才可确认。该 Windows 集成类回归通过，测试文件只使用既有 `TemporaryDirectory`，未留下应用或运行时副本。

2026-12-14 回归复测：`tests/memory` 全部 20 项通过，`OwnedBackendTests` Windows 后端入口通过，Memory 目录 strict mypy 检查通过。此次复测未修改业务数据库、未启动模型请求，也未改变默认关闭的自动记忆召回开关。
