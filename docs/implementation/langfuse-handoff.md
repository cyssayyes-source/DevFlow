# Langfuse 接线交接

2026-12-07。唯一写者：L 维护新 telemetry 端口、投影、适配器、专项测试及本文；A 维护现有运行时、SQLite UoW、bootstrap、凭据、依赖锁和共享检查入口；B/C 保留原图/Provider/工具文件所有权。

## 可消费组件

| 文件 | 可用接口 |
| --- | --- |
| `runtime/ports/telemetry.py` | 普通 frozen DTO、`TelemetrySink.offer`、`TelemetryLifecycle.close/stats`、默认 `NoopTelemetry` |
| `runtime/telemetry.py` | 六类纯投影、封闭字段/16 KiB 校验、稳定 trace/observation/event ID、`offer_committed`。完整签名见 [runtime-audit](langfuse-runtime-audit.md) |
| `integrations/telemetry/sdk.py` | 官方 `AsyncLangfuseAPI` 5.3.0，单次异步 `export`、`aclose`，禁正文 callback/自动采集、SDK 队列和隐式重试 |
| `integrations/telemetry/worker.py` | `TelemetryConfig`、`build_telemetry(config=None)`、`ProcessTelemetry`，固定共享缓冲、独立导出进程、父进程原 sentinel 监视、有界关闭 |

修订语义：同 kind/entity 使用递增 revision 的绝对快照，`identity_at` 不变；合法模型重试是新 attempt。首增量模型仅投影本地已退休的最终事实及 usage 修订，因此 `identity_at=原 started_at 或未发出请求的 reserved_at` 不会在后续修订改变；工具同样仅最终事实。不要把此前的预留/开始快照混入此规则。

缓存只防止当前有界窗口内的重复、旧修订和时间锚点冲突；不是 durable 去重库或恢复证明。当前 Langfuse 服务按处理时间覆盖同键观测，不提供 DevFlow revision CAS。SDK 请求按序、无重试，但不能据此证明远端异步处理顺序。真实目标必须查询最后 usage；不从远端反写本地计费。

默认配置不创建进程、不导入可选 SDK、不读取环境变量、不探测远端。显式配置错误返回 unavailable no-op（`failed=1`）；启用后 SDK 缺失/不兼容由 worker 停止导出并计失败，业务继续。

## 构造与退出

凭据由 A 原有受信管理边界解析后注入；以下变量不是环境变量查找或 renderer 输入。

当前 `ProviderBinding` 的 provider/profile/purpose 固定为 OpenAI/DeepSeek generation；它不是现成的 Langfuse 项目凭据绑定。A 需在受信管理面提供 telemetry 的目标/项目/范围绑定并复用底层秘密读取能力，随后传入下列普通配置。这部分仍待消费，用户不需要理解或手工编造内部凭据引用。

```python
from devflow.integrations.telemetry.worker import TelemetryConfig, build_telemetry

telemetry = build_telemetry(TelemetryConfig(
    enabled=True,
    endpoint=trusted_endpoint,
    public_key=trusted_project_public_key,
    secret_key=resolved_project_secret,
    approved_scope="metadata-v1",
    capacity=256,
    request_timeout=1.0,
    min_export_interval=1.0,
))
# 在原执行所有者均已排空后，由 composition root 的退出清理调用：
stats = telemetry.close(timeout=2.0)
```

`close` 含有界排空；不提供另一个可永久等待的 flush。先永久拒收，排空至截止，必要时终止/核实原子进程，剩余量计 dropped。返回 `closed=False` 必须如实保留资源未确认状态并可再次关闭，不把它当业务失败或重新接受事件。取消/Run 终结路径只 `offer`，不调用 `close`。异步 bootstrap 可在业务 drain 后用 `asyncio.to_thread(telemetry.close, 2.0)` 并等待该实际有限工作，不能把遥测放进执行 claim/业务恢复或必要安全收尾证明。

进程需标准 Python guarded entrypoint；当前 `__main__.py` 已有 guard。冻结可执行文件的 `freeze_support` 由分发所有者另验。父进程异常死亡会由原 parent sentinel 监视线程终止整个导出进程，包括在途 SDK/DNS 资源。正常退出和强制退出均以原子进程退出为资源边界。

默认队列最多 256 × 16 KiB（4 MiB），上限 4096；worker 同时只有一个请求，响应最多 64 KiB，SDK/HTTP 重试均为 0。revision 缓存默认最多 4096 个完整快照，上限 16384；内存固定有界，不能用其记录所有历史 Run。计数是并发时刻的可观测快照，不替代必要审计。

用户明确要求保护低配服务器。新 `min_export_interval` 默认 1 秒，表示上一次请求完成（包括失败）到下一次尝试的最小间隔；允许显式配置 0..60 秒。生产接线应保留至少 1 秒，并只在原 composition root 构造一个共享 sink，避免每个 Run 创建独立出口叠加流量。该限速也适用于关闭排空，不为排空突发发送；原 2 秒关闭截止仍有效，剩余计 dropped。无需扩大服务器队列或引入重试。

## A 的可应用补丁

[langfuse-uow-wiring.patch](langfuse-uow-wiring.patch) 是供 A 应用的 **候选最小事务后通知补丁**。`git apply --recount --check` 在当前源码上通过；3 项 `tests.telemetry.test_uow_handoff` 在临时源码副本实际应用并验证真实 SQLite 提交、回滚、提交失败、sink 异常、32 条有界待通知批次及快照所有权。主线未应用。此补丁不会自行捕获业务字段，须 A 在原用例中明确调用 `tx.stage_telemetry(project_...)`。

```powershell
git apply --recount --check docs/implementation/langfuse-uow-wiring.patch
# 仅 A 作为现有 database.py 唯一写者消费并复核后应用：
git apply --recount docs/implementation/langfuse-uow-wiring.patch
```

`stage_telemetry` 只暂存在内存，最多 32 条，rollback/commit failure 全部丢弃；成功 `commit` 后才调用非阻塞 sink。不新增表、必达 outbox、重放游标或恢复账本。选择明确用例中的直接 `offer_committed` 也可以，二者只选一个通知入口，避免重复通知。

| 现有 A 文件/确切接点 | 构造事实与消费要求 |
| --- | --- |
| `models.py`, `_settle` 最后的 `_budget_event` / `tx.commit()` | 使用更新后的 `status`、`retirement`、`now`、原 attempt、`request['step']['model_profile']`、`result['usage']`、revision=1 和已计算 adopted；不发送整个 request/result。保留原开始时间；只有同进程实际测量值可作 duration |
| `models.py`, `record_usage` 最后的 `tx.commit()` | 使用原 attempt 和此次 evidence revision/绝对 usage；原 `accepted_attempt_id`、profile、原执行段关联必须由 owner 的已核实上下文提供，不能根据 `completed` 推断 adopted。不要为了可选观测增加持事务联网或遍历历史数据库 |
| `tools.py`, `_finish` 最终 `tool.completed` / `tx.commit()` | 第一次原件登记提交不通知；最终状态、adopted、原 call identity、原 `role_tool_mappings` 的 step/attempt 关联才可投影；不读原件 |
| `scheduler.py`, `reserve/settle/mark_unknown` 的成功提交 | 原 graph segment ID/epoch，已核实 node，按原业务事件 seq 作全快照 revision。图段停止/完成候选不等于 Run 成功 |
| `human.py`, `confirm_wait`、审批/答案决定、消费确认各成功分支 | 使用原等待 id/created_at、阶段与同 Run 持久事件 seq；决定、进入、消费分开，不把决定视为工具授权或释放等待槽 |
| `scheduler.py`, `set_pause` 与原取消入口 | 原 pause_generation/命令身份、阶段及持久事件 seq；同一 pause 的 requested/confirmed 不得复用修订号 |
| `finalization.py`, `complete`；`termination.py` 与取消/失败提交 | 仅原终结事务后投影完整 Run 状态；正式结果/claim/账本仍由原用例负责 |
| `bootstrap.py`, `run_desktop` 和现有原执行 owner 装配 | 原可信配置/凭据构造 sink，注入事务或各用例，并在原业务 drain 后关闭；不要赋予未装配的公开 generation 能力 |

`model_attempts` 当前没有执行 segment 列。A 应在原 `_reserve` 的当前图段上下文捕获唯一 Run/epoch/worker 原 reserved segment 并随观测快照传递；准备 checkpoint 对应的 segment 不能冒充实际 request 段。跨重启缺证据时明确缺测，不按时间猜关联、不另建观测账本。这项完整主线关联仍待 A/B 核对。

## 依赖与检查入口

A 在 `[project.optional-dependencies]` 添加 `telemetry = ["langfuse==5.3.0", "httpx==0.29.0"]`，由 A 单独更新 `uv.lock`。官方 wheel SHA-256 为 `06a9c8971116227394d44f4d616b3c4c21508213b72d4802f0eaa8da96badbce`，Python 3.12/3.13 实际 SDK 消费均通过。版本、传递依赖与官方来源见 [SDK audit](langfuse-sdk-audit.md)。L 没有修改根依赖或锁。

A 的 `devflow.check.SUITES` 增加 `telemetry`、`integrations/telemetry`，mypy 增加 L 的两个 runtime 文件及 `integrations/telemetry`。原 G3 可不安装 telemetry；Langfuse 专项验收环境必须显式安装它，并把 SDK 缺失导致的 skip 记为未验收。

```powershell
uv run --no-sync python -m unittest discover -s tests/telemetry -v
uv run --no-sync --with langfuse==5.3.0 python -m unittest discover -s tests/integrations/telemetry -v
uv run --no-sync --with langfuse==5.3.0 mypy --strict --follow-imports=normal backend/src/devflow/runtime/ports/telemetry.py backend/src/devflow/runtime/telemetry.py backend/src/devflow/integrations/telemetry
```

## 消费状态

主线未接线，候选补丁/依赖锁/退出注入与 A/B/C 语义核对待消费，L3 未通过。没有向已有 chats 发送消息；共享记录是当前交接渠道。独立本地验证详细结果见 [progress](langfuse-progress.md)。

用户现已授权 `https://langfuse.lyricdock.com`、固定版本 `4.94.0`、项目 `DevFlow` 和根目录 `APIKEY.txt` 中的密钥用于本轮低负载元信息验收。文件已被 Git 忽略，不提交秘密。这个显式文件读取入口仅用于手动验收；A 仍需通过原受信管理边界注入生产凭据，不能让运行时自动扫描该文件或环境变量。常规上报继续默认关闭。

真实目标验证必须沿用实际运行时运行链，发送后用该项目 API 查询 `trace_id(run_id)` 及稳定 observation IDs：核对每个 Run/segment/step/attempt/call/等待身份、业务阶段、原时间和绝对 usage；重送及迟到 usage 后重新查询，检查没有新增重复请求/代币累计且最终修订可见。记录目标版本、构建、字段范围和关闭证据。远端不可用仍不改变本地 Run 结果；不能用 SDK 安装、MockTransport 或截图代替此步骤。

第三轮结果见 [target-evidence](langfuse-target-evidence.md)：13 条初始数据/100 tokens 已验证；一次迟到修订后出现同 ID 的 20/26 tokens 两行，当前未通过。不要把队列回执或本地去重缓存当作远端去重证明，不按查询结果反写本地 usage，也不在客户端悄悄去重后宣称目标通过。待服务端读取/合并行为核实后，先只读检查现有 trace，再决定是否执行最后一次重复修订验收。
