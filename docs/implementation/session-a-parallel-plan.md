# A 双会话并行分工

> 2026-12-09：本文分工与队列保留作历史参考，恢复开发以[产品交付重规划](delivery-reset-plan.md)为准。A1/A2 不自动恢复全部目标；先清点在制修改，再按一个完整产品用例登记文件唯一写者。旧“两个会话同时推进”不覆盖用户当前暂停决定。

## 1. 最新决定

用户要求把 A 的任务分摊给两个并行会话。原“开发工程A”继续作为 A1 负责产品主链路；新建的接续会话改为“开发工程A2：工具运行时与验证”。此前整体接替和原 A 停止的安排撤销，`session-a-handoff.md` 仅保留 A62 基线证据，不能作为原 A 必须停工或 A2 获得全部写入权的依据。

A62 稳定基线为 `ed1c0e5`。不重做 A59-A62，不重置工作区，不改变模块架构或 LangGraph 自主权。下文是原 A 域的文件级分工，优先于[总方案](three-session-plan.md)中未细分的 A 归属。

| 会话 | 主线与首个交付 | 并行方式 |
| --- | --- | --- |
| A1：原 A，产品入口与生命周期 | A62 后配置 API、正常 CLI/bootstrap 的可信配置和执行激活、生成/控制 API、与 C 的原生确认及退出链；先打通正常启动的只读 Agent 闭环 | 沿用现有三只读工具和稳定接口，可独立于 A2 新工具开发继续 |
| A2：工具运行时与验证 | 通用工具观察绑定、工具目录、write/edit 的 journal 接入、受管进程调用及验证结果适用性；首交付为一个真实新工具走完整 Gateway 链 | 复用已提交 runtime/SQLite/图测试设施，先在实际内部服务验收，交稳定增量供 A1 组装 |

T 负责工具函数、Registry/Executor、检索与索引引擎；A2 负责工具的业务准入、预留、持久结果、恢复证据与验收。C 继续底层 Windows/Git 和桌面，B 继续图/模型，L 继续观测；A2 不接管这些实现。

## 2. 唯一文件维护者

| 维护者 | 文件范围 |
| --- | --- |
| A1 | `bootstrap.py`、`__main__.py`、`api/`；`runtime/desktop_*`、`generation.py`、`run_creation_intents.py`、`run_credentials.py`、`run_authorization*.py`、`runs.py`、`scheduler.py`、`models.py`、`model_dispatch.py`、`execution_owner.py`、`execution_shutdown.py`、`run_driver.py`、`dispatch.py`、`capture.py`、HITL/控制/失败/终结/备份恢复相关原 A 文件 |
| A1 | SQLite/UoW、artifact/credential 实现、`backend/migrations/`、共享 `contracts/` 发布入口及冻结基线、`pyproject.toml`/`uv.lock`、CI/总检查入口、`backend/README.md`、总评测与发布组装 |
| A2 | `runtime/tools.py`、`patches.py`、`processes.py`、`validation_records.py`、`native_catalog.py`、`native_patch_catalog.py`、`native_process_catalog.py`、`ports/validation_facts.py`；新增工具业务绑定、工具目录扩展及验证服务模块，新增路径先登记 |
| A2 | `tests/runtime/test_tools.py`、`test_patches.py`、`test_processes.py`、`test_native_catalog.py`、`test_native_catalog_upgrade.py`、`test_native_patch_catalog.py`；`tests/integration/test_readonly_gateway.py`、`test_patch_gateway.py`、`test_process_gateway.py`、`test_process_validation.py` 及新增对应测试 |
| A1（共享接点） | `runtime/tool_cycle.py`、`queries.py`、`approval_display.py`、`infrastructure/sqlite/tool_metadata.py` 和原共用 fixture；A2 提供精确改动，由 A1 消费。T 持有 `runtime/ports/tools.py`，C 持有 workspace/execution 端口 |

未在表中迁出的原 A 文件仍归 A1，不能把 `runtime/`、`tests/integration/` 或 `contracts/` 全目录划给 A2。已有在制修改先核对实际状态；跨域变更在交接中记录文件、原签名、兼容方式和验收，再由唯一维护者修改。

现有原生工具 digest 包含源码，尤其 `native_catalog.py` 把 `runtime/tools.py` 纳入摘要。A2 第一轮优先新增独立通用绑定/目录文件，保持原三只读代码和版本稳定；确需改旧源码时同时交版本迁移和历史兼容证据，由 A1 核对当前 profile 消费。不能让旧 ToolRef 静默绑定新实现，也不能把每个新工具名逐个加入 Agent 分支。

## 3. A1 的执行队列

1. 消费 A62，发布有界非秘密配置 API、列表/选择及原键回执查询，区分已登记配置和当前实例已激活配置。
2. 打通可信目录准备、空配置启动、登记配置、正常 CLI/实例激活。当前 execution options 要求非空 profile，而 Registry 依赖已安装目录；解决首次启动次序和 profile_loader 接入。
3. 交付 C 的稳定能力/协议/fixture；对接 C74 broker 和前端在制 vault/Provider 设置，保留逐 Run 原生确认、单次凭据、唯一回执和安全退出。A1 不自行覆盖桌面文件。
4. 公开同 Run 控制及必要生命周期；消费 A2 已验证增量，形成写入/测试/结果闭环。负责 execution_owner/tool_cycle/capture 的最小注入与最终正常启动验收。
5. 继续 L 事务提交后接线、B 版本化重试决策、旧 owner 恢复、restore/upgrade/GC 及 G3/G4 组装。L 的远端 usage 重复问题仍由 L 处理。

A1 不需要等待 A2 完成全部十二工具才推进只读产品入口；也不需要代写 A2 的 Gateway 扩展和每个新工具的业务验收。

## 4. A2 的执行队列

| 增量 | 可独立推进的实现 | 验收及 A1 接点 |
| --- | --- | --- |
| A2-0：边界核对 | 核对 T 最新 handoff、实际版本、A62 和原 Gateway；登记首轮文件与兼容方式 | 不重做工具或整套架构；先确认原三只读接口持续可消费 |
| A2-1：通用观察绑定 | 复用原 prepare/reserve/claim/result 流程，支持受信 ToolRef/schema/profile/handler 绑定；先接 `list_directory`，继而 glob/符号/语义等 | 至少一个新工具在真实 SQLite、原权限和预留、实际工作区上完成，拒绝/撤销时零执行，旧工具回归通过；交构造和目录增量供 A1 注入 |
| A2-2：写入与 journal | 消费 T 的固定 PreparedPatch 接 write_file/edit_file，保存原参数/前后像/逐文件结果与恢复状态 | 真实审批、脏文件、并发修改、写后故障与原结果复用；不另建 journal，不进行无前提覆盖 |
| A2-3：进程/Git/检索资源 | 消费 T 前台执行、Git/grep；保留 GrepInputOwner 至真实停止和输出收集；核原调用、资源和超时 | 真实 C 平台证据、未知结果不重放、原 owner 排空；需 capture/owner 扩展时交 A1 最小接点 |
| A2-4：验证适用性 | 在既有 ValidationJournal 上补原验证证据与当前代码/依赖/需求的适用性判断及可消费结果 | 零用例、来源变化、报告缺失/损坏和旧验证复用反例；不以 exit_code=0 或模型自评替代 machine passed；A1 接查询和正式终结 |
| A2-5：索引与后台资源业务 | T 的 LanceDB/Tree-sitter 入口对应显式有界索引作业；后台资源账本和 query/terminate 用例在前置齐备后推进 | 不重复 T 引擎，不隐式下载/付费嵌入；后台需 B 图门控、C 监管和 A1 生命周期消费，不能只靠 DTO 开放 |

A2-1 首轮选择无新依赖和新迁移的最小工具，尽快交可消费结果。后续独立测试先用稳定构造端口，不能只写方案等待 A1，也不能用 fixture 宣称生产已经组装。

新增业务表或共享契约由 A2 给出 SQL/schema/兼容性与可执行测试，A1 分配迁移号并整合发布；A2 不自行占下一编号。共享依赖/CI/锁变更由 A2 提供版本和命令、A1 消费。A1 只做共享文件的必要整合，不重复实现或重跑 A2 未受影响的全套测试。

## 5. 合流和进度

- A1 保持正常启动主线，A2 每个增量交稳定构造签名、ToolRef/目录版本、必要 owner 生命周期、源故障语义、共享文件最小补丁及精确验证命令。
- A1 消费后做实际组装和桌面验收；A2 已通过且未受影响的组件/平台证据直接复用。测试因新变更、失败或明确缺口才扩大，不重复长矩阵累积数量。
- 保持同一业务库、UoW、调度和准入，不为两个会话再建第二套授权或直接工具执行入口。A2 的业务写入仍通过原事务和准入。
- 用户本次明确要求两会话分摊，统筹负责向 A1/A2 下发该分工。跨域协作通过共享交接记录；未获其他消息授权时，不自行向 B/C/T/L 发任务。
- A1 使用原 `session-a-progress.md`；A2 使用 `session-a2-progress.md`、`session-a2-handoff.md`。各自提交明确文件，禁止批量 stage、覆盖其他会话在制修改或自动 push。
- 超过六项可用 subagent，相互依赖的任务放在同一 agent，文件始终唯一写者。最小改动和生产标准不变。

两个会话的完成判断仍是产品闭环和逐项验收，不是提交数。G2/G3、完整十二工具、Langfuse 主线及 G4 未完成项均保留。
