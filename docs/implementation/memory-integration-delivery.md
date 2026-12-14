# 跨 Run 记忆合流

## 阶段五首轮联合评测（2026-12-14）

`tests/memory/test_retrieval_eval.py` 的 HOLDOUT 在上轮基础上增加 9 条近义负例，共 9 条正例和 12 条负例。三个策略统一最多返回一条，余弦距离上限沿用 0.5。样本与上轮重叠，不能当成新的独立验证集。

| 策略 | 精确率 | 正例召回 | 负例误召回 |
| --- | --- | --- | --- |
| 词法 | 3/8 | 3/9 | 5/12 |
| 向量 | 6/8 | 6/9 | 2/12 |
| 词法优先 | 7/13 | 7/9 | 6/12 |

单查中位数为词法 13.0 毫秒、向量 4.48 秒。组合整批 21 条耗时 4.47 秒，重建 3 条经验耗时 3.96 秒。词法优先会保留全部 5 个词法误报，仅收紧向量距离无法排除这些误报。生产开关保持关闭。

`test_planner_reconstruction_keeps_run_and_session_independent_of_recall` 在同一 Run 重建 Planner 来源服务和短期组装器，进行三对关闭和开启召回的对照。另一 Session 确认的经验仅作为参考返回，当前只读约束、证据和 Session 快照保持一致，遗忘后召回为空。这里验证了同进程来源重建。后续仍需验证进程重启和模型实际执行，记录任务成功率、约束遵循率、重复探索、输入 token 和工具调用数。

本轮扩大后的 HOLDOUT 词法基线复测通过，共 21 条查询（9 正例、12 负例），正确命中 3/9，返回精确率 3/9，负例误召回 5/12，中位检索 10.36 ms。记录保存于 `.local/memory-retrieval-current.log`。本机没有已验证的 embedding 模型，因此没有新的向量或组合结果。Planner 重建测试现另以重新初始化的 `SqliteDatabase` 读取并复核已接受经验，再从重开实例执行遗忘，确认记忆经数据库重开仍可读取且遗忘后原 Planner 也不再召回。这验证数据库重开路径，不等同于独立操作系统进程验收。

## 阶段四留出集复测（2026-12-14）

离线实验的 `lexical_first=True` 每个请求最多返回一条，词法未命中的查询共用一次 embedding 调用。等待期间已命中的词法结果会重新查询并核对，已遗忘或变化的结果丢弃。向量结果继续回查 SQLite 和工作区文件。索引目录要求可信本地绝对路径，连接前检查至工作区索引目录的各级链接和重解析点。协调器应在停止写入并等待写线程完成后在所属事件循环关闭。

固定 HOLDOUT 包含 9 条正例和 3 条负例，余弦距离上限 0.5 为实验参数。Planner 词法基线最多返回两条，组合和纯向量各返回至多一条，精确率受返回上限影响。

| 策略 | 精确率 | 正例召回 | 负例误召回 |
| --- | --- | --- | --- |
| 词法 | 3/5 | 3/9 | 1/3 |
| 向量 | 6/7 | 6/9 | 1/3 |
| 词法优先 | 7/9 | 7/9 | 2/3 |

本机一次测量中，3 条经验重建耗时 3.64 秒，12 条组合查询整批耗时 3.92 秒，单条纯向量查询中位数 3.83 秒。模拟 embedding 立即抛出 ImportError 后回退词法耗时 25.4 毫秒，不覆盖超时等待。复测时设置 `DEVFLOW_TEST_MODEL_PATH` 指向已验证模型并设置 `DEVFLOW_MEMORY_VECTOR_RECALL=1`，运行 `python -m unittest tests.memory.test_retrieval_eval`。

当前保留离线实验。下一步扩大近义负例，统一返回上限，在独立样本验证拒答阈值和单请求延迟后再评估灰度。生产 Planner 未接入向量召回。

## 三层架构重评估（阶段一）

记忆边界已明确为 Working Memory、Short-Term Memory 和 Long-Term Memory。阶段一的内部不可变 DTO 与端口位于 `backend/src/devflow/memory/layers.py` 和 `backend/src/devflow/memory/ports.py`，用于隔离 Run 投影、Session 连续性和跨 Session 记忆检索。

这次整理没有新增数据库表，也没有改变现有 `memory_records`、候选生命周期、scope/revision 或 SourceGuard 行为。FTS 检索适配留在阶段三，LanceDB 仅作为默认关闭的可重建派生索引候选。

## 阶段二短期快照与恢复引用

已实现 Session 动态分页、Run 事件窗口、输入游标、partial 标识及来源哈希。真实压缩流程测试验证了采纳前不返回摘要、采纳后读出摘要与 manifest、输入修订后移除摘要引用。checkpoint 仅记录业务库中的位置与版本。

本批使用项目虚拟环境运行 `python -m unittest tests.memory.test_layers tests.memory.test_short_term tests.memory.test_memory_service tests.memory.test_candidates -q` 和 `python -m unittest tests.memory.test_continuity -q`，分别通过 34 项和 1 项。另通过 `python -m mypy --strict backend/src/devflow/memory`。

## 阶段二运行时接线

本批将短期记忆的恢复引用接入压缩准备、替换、Successor 上下文验证和发送前加载。接线通过 `backend/src/devflow/memory/short_term_context.py` 的纯校验适配层完成，避免运行时模块直接依赖 Session 分页实现。

摘要必须携带与正式结果选择一致的 `historical_source_guard`、`context_sha256` 和 `excerpt_coverage`。发送前加载时核验摘要正文、manifest、evaluation 和消息区间。覆盖范围只能是连续的完整 formal-result user unit。mandatory unit、tool group、continuation、重复 unit、非连续选择和多消息 unit 均会拒绝替换。校验失败时保留原始恢复路径并将候选视为损坏或失效。

这项接线没有改变 Run 冻结输入的权威性。Session 动态分页只用于构建只读快照，当前 Run 的正式来源仍由 `run_inputs`、`run_source_messages`、Graph、Checkpoint、Artifact 和 SourceGuard 共同约束。短期摘要也不会自动生成或写入长期记忆。

验证覆盖摘要来源版本变化、覆盖范围篡改、重复区间、mandatory unit 和输入 `context_revision` 变化。当前尚未将 `ShortTermMemorySnapshot` 作为通用 Context Builder 单元消费，完整上下文生产链路仍属于后续阶段。

## 阶段三长期检索适配

新增 `devflow.memory.retrieval.SQLiteLongTermMemoryRetriever`。测试覆盖未接受候选、跨工作区隔离、禁用时跳过数据库、来源篡改、过期、文件变化、FTS 清空与重建、遗忘后重建。37 项记忆测试、Windows 后端启动和 3 项运行时集成测试通过，记忆模块通过严格类型检查。运行时沿用现有 Planner 入口，共享检索与来源复核逻辑。自动召回和向量检索继续默认关闭。

## 阶段四前置评测（2026-12-14）

在 Windows 项目虚拟环境中运行 `python -m tests.memory.test_retrieval_eval`，设置 `PYTHONPATH=backend/src` 和 `PYTHONIOENCODING=utf-8`。标准输出为 JSON。本次报告位于 `.local/lexical-baseline-v1.json`。

两个工作区各通过候选审查写入三条同名经验。用构造的触发消息调用 Planner 的 `recall_experiences`，每条任务交替执行三对关闭和开启样本。共 15 条独立任务，90 次调用。下表按开启组统计，正例要求仅返回目标经验，负例要求返回空集。

| 查询组 | 每轮任务数 | 三轮结果完全正确 |
| --- | ---: | ---: |
| 完整标题或关键词 | 3 | 9/9 |
| 关键词出现在句中且有分隔 | 3 | 9/9 |
| 同义改写 | 3 | 0/9 |
| 连续中文 | 2 | 0/6 |
| 跨语言 | 1 | 0/3 |
| 无关任务 | 3 | 3/9 |

开启组召回率 18/36，精确率 18/24。浏览器测试和窗口排列误匹配了 test 和 windows。开启组单次检索中位数 15.31 ms，共 294 条 SQLite trace 记录，含事务语句，排除以双横线开头的内部语句。关闭组零查询、零返回。未观察到跨工作区命中。新增 AGENTS.md 后，重新选择和已选来源复核均拒绝旧经验。

固定样例有意覆盖词法弱点，重复执行仅检验稳定性。这轮没有测量模型任务成功率。允许进行隔离的 LanceDB 实验，优先对照漏召回样例，同时保留无关任务和隔离测试。中文分词与语义匹配需分别比较。灰度仍需独立任务集证明收益，并通过来源失效、遗忘重建和降级检查。

本轮回归复核了 `tests/memory` 全量 44 项测试，向量实验的 2 项仍在未配置本地模型时跳过。`mypy --strict backend/src/devflow/memory` 对 13 个模块通过。评测增加了关闭召回零查询、完整标题/关键词场景全命中的硬断言，但没有把同义改写或中文连续文本的有限样本结果升级为产品阈值。

## 阶段四独立向量实验

`devflow.memory.vector_index` 使用现有离线 MiniLM、LanceDB 和 Arrow。每个工作区使用独立的 memory-v1 目录。全量重建最多读取 128 条已确认且绑定文件的有效经验，嵌入标题和正文。索引仅保存 ID、修订、有效性版本、代次和向量。代次绑定模型、工作区和完整来源集合。检索前核对 SQLite 允许集和索引代次，命中后重新读取 SQLite 并核验工作区文件与规则。旧代次、依赖故障会触发 FTS 降级并标记待重建。遗忘后旧向量被屏蔽，未承诺历史文件物理擦除。

在项目虚拟环境设置 `PYTHONPATH=backend/src`、`TEMP` 与 `TMP` 指向项目 .local，设置 `DEVFLOW_TEST_MODEL_PATH` 为已验证的本地模型目录和 `DEVFLOW_MEMORY_VECTOR_RECALL=1`，运行 `python -m unittest tests.memory.test_retrieval_eval`。开关仅控制实验测试，Planner 仍沿用词法检索。

2026-12-14 使用上节 15 条固定任务，向量只取余弦距离不超过 0.5 的第一条。报告见 `.local/memory-vector-v1.json`。三条记录重建约 5.12 秒，15 条查询整批约 3.77 秒，包含嵌入进程开销。组合结果由两组输出离线计算。

| 策略 | 正例召回 | 精确率 |
| --- | ---: | ---: |
| 词法 | 6/12 | 6/8 |
| 纯向量 | 5/12 | 5/5 |
| 词法为空时补向量 | 8/12 | 8/10 |

增益来自两条中文会话恢复任务，原有误召回仍在。样本不足以决定灰度。当前仅显式异步重建，未接入提交后更新、生产发送或自动恢复。下一步用独立样本验证组合策略、模型长度上限和单次请求延迟。

## 阶段四提交后更新

长期记忆写事务现在支持可选的 `on_commit(scope)` 通知。通知发生在 SQLite commit 成功之后，幂等重试不会重复通知，事务回滚不会通知。观察者异常只记录告警，不影响权威写入。候选审查、保存、修订、撤销和遗忘均覆盖 Workspace 作用域。

`WorkspaceIndexUpdates` 将通知合并成一个异步重建任务。重建期间再次提交会合并为下一代，重建失败保留 SQLite active revision 并标记待重建。索引更新回调只传递作用域，不传递记忆正文。当前 API 未默认构造该观察者，因此生产 Planner 不会因为本批代码自动启用向量召回。

新增测试覆盖提交回滚、幂等通知、观察者故障隔离、连续写入合并和索引故障降级。完整记忆回归 37 项通过，严格 mypy 14 个模块通过。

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
