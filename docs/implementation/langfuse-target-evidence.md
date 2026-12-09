# Langfuse 真实目标验收

日期：2026-12-07。L 所有。初始上报通过，迟到 usage 去重未通过；生产主线仍未接线。

## 目标与范围

- 用户指定受信 HTTPS `https://langfuse.lyricdock.com`，实际官方 API 返回 `health=OK`、`version=4.94.0`、项目 `devflow` / `DevFlow`。
- 官方 Python SDK `5.3.0`，Python 3.12.14；只读取用户指定的根目录 `APIKEY.txt`。报告、异常和本文不含 secret key；该文件被 Git 忽略。
- 一条真实本地运行链，自定义图、原 SQLite 账本、OpenAI SDK 受控 HTTP 和原生读取工具。五次模型请求、一次工具调用，全部离线，无付费模型请求。
- 仅外发封闭 DTO 元信息、原身份、阶段和 usage；13 条初始观测为一 Run、六图段、五模型 attempt、一 tool call。未上传 prompt、正文、代码、续接、restricted_raw、路径或凭据。
- 验收全程串行、一条 HTTP 连接，写入间隔至少一秒，零 SDK/HTTP 隐式重试，单请求 10 秒、外层 15 秒界限；响应上限 64 KiB，关闭界限 5 秒。查询限定单 trace、原开始时间范围外扩一秒、limit=32，禁止无界分页。

## 固定构建与运行事实

运行时基线为 `3efa45dc0012c1e3d9280a95043570e35079b0e4`，在隔离 worktree 使用 L 候选事务消费 fixture。它不是当前并行主线已接线的证明。L 组件阶段提交为 `eb4e6fa`；本轮 SDK 回执兼容、节流及验收脚本为其后的本地改动。

本轮运行链测试 334.671 秒通过，无 skip。正式结果 succeeded，原本地账本 usage 100 -> 106，重复证据、回滚和重建已由该实际运行时测试核对。

| 项目 | 值 |
| --- | --- |
| Run | `run_b9b1705f14134ce6a88e5070905dc7fd` |
| Trace | `1265ab3d576b784eab9b1cf5e9a52df2` |
| 修订的 observation | `abaf73675b53e970` |
| 初始模型 usage | 每个 input=13 / output=7，五个合计 100 |
| 迟到修订 | 同一 attempt input=17 / output=9，预期全部合计 106 |
| capture SHA-256 | `ce2fb457d1e8f1fa3d12640c74eb13bcb4f9e5c3ac87a98fbc4df83931ee59ef` |

[目标 trace](https://langfuse.lyricdock.com/project/devflow/traces/1265ab3d576b784eab9b1cf5e9a52df2) 可用于人工查看；本轮验收依赖官方 API 查询，不使用截图替代。

## 实际结果

1. 第一次根观测发送实际被服务接收，但客户端把非空响应当作未知错误。随后三个新图段诊断写入确认目标返回 BullMQ `otel-ingestion-job` 接收回执。SDK 现在接受空 OTLP 成功响应或已核实的完整队列回执外形；部分成功、未知/错误回执仍拒绝。回执内含服务器认证上下文，只在有界响应内解析，不记录或输出，不能视为 durable 入库证明。
2. `resume` 先读取已入库四条并逐字段验证，再只补九条缺失初始观测。首次完整查询 13 条通过：稳定 IDs、父关联、业务阶段、元信息、无 input/output 正文、五模型绝对 usage 合计 100。目标查询时间精度为毫秒；原微秒 `identity_at` 元信息完整保留，检查只接受精确值或向下截断毫秒，不容忍任意时间漂移。
3. 再发送一次 revision=2 的完整 usage。5、15、30 秒退避查询均返回 14 行，预期应为 13。诊断显示同 `abaf73675b53e970`、同原 identity/start/end 的两行 usage 分别为 17/9 和 13/7；两行读取到的 metadata.revision 都是 2。北京时间 15:23 和 15:29 的只读复查仍是 14 行，最后一次距离修订约十分钟。不能据此宣称最终 usage 或重复抑制通过。
4. 已停止远端写入，未执行原计划最后一次重复修订发送，未删改远端记录，未触发服务器优化/压测。导出客户端和查询客户端均已关闭。

本轮共实际发送 14 次 POST：最初四条独立观测、恢复时九条缺失观测及一次修订。最早失败报告的 `write_requests=0` 表示客户端确认次数，不是网络零发送；新的报告分别记录尝试次数和确认次数。远端只读请求共 21 次，含各报告和一次额外单 trace 诊断 GET；无后台轮询。尝试访问 SDK 中不存在的 `trace.get` 在本地抛 AttributeError，未发生 HTTP 请求。

## 源码线索与限制

固定官方源码 [events.ts](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/packages/shared/src/server/repositories/events.ts) 的 v2 observations 路径按原始 events 查询，并在请求 io 时将 events_core 和 events_full 分开读取；部分其他路径才显式启用 `dedupeBySpanId`。该实现与观测到的同 ID 多行及新元信息/旧 usage 混合相符，但未核实目标容器的源码 SHA，不能据此断言具体部署缺陷或合并完成时限。

已核实 [events_core 表定义](https://github.com/langfuse/langfuse/blob/3f5a1bec99be5aadb5b46d95e91bd380faf77052/packages/shared/clickhouse/migrations/canonical/0040_create_events_core.up.sql) 使用 ReplacingMergeTree，以 event_ts 替换，同 project/trace/span/start_time 为身份的一部分。目标毫秒精度也与该源码对 OTel 纳秒向下截断的说明一致。客户端没有改变修订的 trace/span/time 来制造新身份，也没有新增必达遥测账本。

剩余目标问题是现有部署的 observations 读取/后台合并是否能保证同身份修订最终唯一及一致 usage。需要服务端维护者检查原部署版本对应的查询和 ClickHouse 合并状态；无需提高负载重现。保留现有 trace，先只读核对 13 条/106 tokens，确认一致后才继续最后一次重复修订验收。不能放宽验收为客户端去重后通过。

## 本机复现与检查

手动入口 `tests.integrations.telemetry.live_target` 不属于自动发现的测试；正常测试不会访问真实目标。报告在 `.local/langfuse-target/`，含 `runtime-capture.json`、`probe.json`、`verification.json`、`inspection-before-retry.json`、`verification-resumed.json`、`duplicate-diagnostic.json`、`inspection-after-merge.json`、`inspection-final.json`。这些是本机受限测试证据，不加入共享提交。最终只读命令正确返回非零退出码，没有将“查询成功但对账失败”当作验收成功。

```powershell
$env:PYTHONPATH='backend/src'
.local/langfuse-runtime-consumer/Scripts/python.exe -m tests.integrations.telemetry.live_target inspect --endpoint https://langfuse.lyricdock.com --public-key <project-public-key> --secret-file APIKEY.txt --project DevFlow --version 4.94.0 --capture .local/langfuse-target/runtime-capture.json --report .local/langfuse-target/new-read-only-report.json
```

已有报告路径拒绝覆盖。`inspect` 只读；`resume` 仅在现有子集与初始事实完全一致时补缺失项，当前已存在修订时应拒绝，不能用它反复发送本次数据。

离线最终验证：SDK 15 项、验收保护 6 项、真实进程/队列 13 项通过，无 skip。首次新增节流测试暴露 SDK 准备开销会缩短真正网络请求间隔，已修复为前次完成后计时并重跑通过；类型检查四个 L 生产文件通过。新增默认 `min_export_interval=1.0`，包括失败和排空都遵守节流，硬退出期限不增加；不会持续探测远端健康。

生产主线的事务后通知、可信配置/凭据、可选依赖锁和 bootstrap 生命周期仍归 A 消费。当前没有完整 L0-L4 通过结论。
