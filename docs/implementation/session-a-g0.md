# A 会话 A0 基础增量交接

日期：2026-12-05（Asia/Shanghai）。共同基线：`48448c1`。
状态：A0 基础实现及 SQLite 竞争原型已落地；A0 的跨域冻结发布、G0 全部门槛和 A1-A7 尚未完成。

用户已授权固化起跑前的设计、契约和桌面修改。实施继续使用共享工作目录，
B/C 的新增实现由对应会话维护；本交付不改写其代码或冻结的 v1/v2 JSON。

## 已交付

| 路径 | 唯一维护者 | 提供的能力 / 消费方 |
| --- | --- | --- |
| 根 `pyproject.toml`、`uv.lock`、`backend/README.md`、后端 CI | A | 可安装工程、精确依赖、统一检查；B/C 提供后续依赖证据 |
| `runtime/ports/admission.py`、`runtime/health.py` | A | 准入纯守卫与本机健康门；事务用例消费，不能把返回成功当启动预留 |
| `runtime/ports/control.py` | A | 暂停命令候选 DTO/Protocol；按 pause_generation 控制，不额外要求 Run 版本 |
| `runtime/ports/storage.py`、`infrastructure/sqlite/`、`backend/migrations/` | A | 显式事务、冻结 v2 事件追加、回执和一致快照；仅业务用例取得 UoW |
| `runtime/ports/artifacts.py`、`infrastructure/artifacts/` | A | 不可变字节、可信登记读取、原件/投影分离；B/C 取得受限能力 |
| `runtime/ports/credentials.py`、`infrastructure/credentials/` | A | 固定目标/profile/引用和版本撤销；B 通过后续组装适配消费 |
| `tests/runtime/`、`tests/storage/`、`tests/integration/` | A | 实际事务/文件系统/假凭据边界与架构隔离检查 |
| `devflow.check`、`tests/adapter_contracts/README.md` | A | 共享检查入口，显式发现独立测试目录，无生产 fake 导入 |
| `runtime/ports/{graph,model,context}.py`、Provider 工厂/断言 | B | 候选领域接口，待跨域审阅和独立 schema 发布 |
| `runtime/ports/{tools,execution,workspace}.py`、执行工厂/断言 | C | 候选领域接口，待跨域审阅和独立 schema 发布 |

端口路径均相对 `backend/src/devflow/`。A 未建立重复的 B/C 领域接口。
生产 package 不导入 `tests/`；假 artifact registry、secret reader 和受控执行器
只存在于测试中。尚未组装面向用户的模拟成功服务。

## 事务与存储

业务 schema 当前为 1，只包含本次竞争原型需要的 Workspace、Session、Run、
claim、events、receipts。迁移与 checksum 在同一显式事务提交，拒绝未来版本、
缺号、外来未版本化数据库和已应用脚本变化。SQL 固定 LF，避免跨平台换行改变
迁移校验和。复合外键约束 Run/Session/Workspace 归属，部分唯一索引限制同
Session 非终态，claim 独占 Workspace，终态不可重开，计数器不可回退。

`SqliteDatabase.initialize()` 建库；`transaction()` 返回显式提交的 UoW；
`snapshot()` 提供同一只读事务。`append_events` 使用冻结 module v2 请求，
只返回 staged；事实、事件、回执均需提交后才能对外发布。失败后不允许继续提交
半份事务。真实根身份和重叠目录由 C 核实，数据库唯一键不代替 OS 证据。

Artifact 使用独立随机 ID、完整写入/fsync 后不可覆盖发布、大小/hash/文件身份
复核。只有可信 registry 已登记对象可读取；普通展示能力拒绝原件和跨 Run 读取。
publish 返回待登记元数据，引用登记仍需 A1 的业务事务。投影生成与秘密过滤由
受信调用方承担，存储层不把任意字节自动视为已经脱敏。目录 ACL、GC、完整备份
和 Windows 断电持久性尚未验收。

健康门初始 reconciling；旧核对结果不能覆盖新 storage_fault；维护原因独立，
释放本次备份原因不解除退出或健康故障。准入检查允许无副作用图控制段处理输入，
模型/工具仍要求水位一致且没有未消费等待。实际准入事务、预留、调度器和停止
协调尚未接入，不能用这些纯守卫证明并发执行安全。

## 契约与集成差异

现有发布保持 2.0.0，HTTP/event v2、HITL/question/tool v1 不变。
ArtifactRef 字段与冻结 tools ArtifactRef 双向校验，登记元数据按 runtime v2
ArtifactMetadata/投影守卫核实；业务事件沿用 module/event v2。
A 新控制/准入/凭据类型目前是内部候选，未宣称新的冻结线协议。

消费者接入前需解决：

- B 的 `ModelBinding`/异步 `ModelCredentials` 与 A 的 `ProviderBinding`/同步
  resolver 要通过受信组装映射，补完整 config_id/version/用途，不能从当次请求
  重建可信绑定。进程内登记不代替 K8 的持久配置和 Run 固定快照。
- B 的 ModelArtifacts 必须注入固定 Run 的读写能力；写入结果须先登记业务引用，
  不能使用仅内存的测试工厂替代生产 ArtifactStore。
- C 的 TypedDict ArtifactRef 与 A 的不可变值对象按相同字段显式转换；
  `run_epoch` 与 `execution_epoch` 在执行端口边界映射，不能默认猜测。
- C Registry availability/register 仍需 A 的事务 CAS、审计和固定目录发布；
  `gate.claim` 需要实际预留消费与本机启动协调，不能绑定恒真回调。
- 图位置、等待消费、写者排空和 SourceGuard 仍须在业务事务保存/复核；
  候选 graph/context/tools schema 尚未冻结，不把类型导入通过作为发布。

## 验证与环境

执行命令见 `backend/README.md`。验证使用真实临时 SQLite 与文件系统，假秘密，
没有调用收费供应商、读取真实密钥或启动用户任务。

| 检查 | 本次结果 |
| --- | --- |
| 冻结契约检查 | 11 schema、两份 baseline、125 项通过 |
| 准入/健康 | 6 项通过 |
| 可信凭据绑定 | 13 项通过 |
| SQLite | 16 项通过，独立连接及 barrier 竞争，无 sleep 猜顺序；回执序列化失败也阻止半提交 |
| Artifact | 14 项中 13 项通过；Windows symlink 权限 1314 跳过 1 项 |
| 依赖方向/测试隔离 | 2 项通过 |
| 共享适配器检查入口 | 15 项通过：Provider 离线传输；ExecutionBackend 受控替身和真实 Windows，各域仍负责 G3 联调 |
| 完整组件入口 `devflow.check --all` | 184 项，183 通过、1 项上述 symlink 跳过；含 B/C 独立组件，不代表运行时闭环 |
| 类型/打包 | A 所属 13 个生产源文件 mypy strict 通过；sdist/wheel 构建及仓库外隔离安装建库、契约读取通过 |
| 支持环境 | Python 3.12.14 / SQLite 3.53.1；另在 Python 3.13.9 / SQLite 3.51.0 验证基础组件 |
| 后端 CI | 已配置 Windows/Linux × Python 3.12/3.13，远端运行未在此声称通过 |

生产 A 源码执行 mypy strict，源码包/wheel 包含迁移和原契约资源。
B 交付后已将 langgraph 1.2.25、checkpoint 4.3.2、checkpoint-sqlite 3.1.3、
aiosqlite 0.22.1、langchain-core 1.9.1、openai 2.54.0、httpx 0.29.0 纳入
可选 agent 依赖及锁文件，并在 Python 3.12.14 上完成共同组件检查。
Git/Windows 证据见 C 的独立交接，不用 A 测试数量代替完整平台验收。
Linux 的实际文件系统权限与完整运行链未验收。

## G0 未完成项与下一步

K1 已登记 B 的 SDK/checkpointer 实测组合，跨域接口发布仍待补齐。K2-K4 是 B 候选，
K5/K11 的策略/目录/注册/Hook 事务未接入；K6 正文读取契约、K7 启停握手
后端侧、K8 持久配置及 OS 凭据入口、K9 完整业务表和双库版本 manifest 均未完成。
K10 对照由 C 交付，产品新增能力不在本次顺带扩建。

按原计划继续：消费方评审与独立契约发布 -> A1 完整实体/来源/引用及工具元数据
-> A2 claim/epoch/调度/实际准入 -> A3a 真实只读 Gateway -> A5a 与 B1/B4a
真实审批等待链。A3b/A4/A5b/A6 和 G3 两家各三轮评测仍须后续逐项实施。
不对外开放 allow、后台资源、Linux 隔离、自动恢复、备份或完整 Agent 成功声明。
