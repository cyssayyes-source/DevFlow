# Langfuse 本地联合验收证据

日期：2026-12-07。组件和候选接线通过，主线接线未消费，真实 Langfuse 目标未验证。

## 构建与环境

- 隔离 worktree：`C:/Users/24586/.codex/worktrees/langfuse-local-acceptance/DevFlow`，已附加到本会话。
- 固定基线：`3efa45dc0012c1e3d9280a95043570e35079b0e4`，包含 A 原 AgentExecutionOwner/RunDriver 及 B 自定义图；没有修改该副本的业务代码来迁就观测。
- 带入 L 的四个生产文件及专项测试。与共享工作区逐文件 SHA-256 相同。
- 独立 `.local/langfuse-runtime-consumer` 环境，CPython 3.12，`uv pip check` 核对 74 个包兼容；Langfuse 5.3.0、OpenAI 2.54.0、LangGraph 1.2.25、httpx 0.29.0。SDK 单项另在 Python 3.13 通过，未把它称为完整运行时 3.13 验收。
- 根 `pyproject.toml` / `uv.lock` / 现有 bootstrap、业务用例、图、Provider、工具和桌面文件均未由 L 修改。当前共享工作区仍有 A/B/C 的在制变更。

| L 生产文件 | SHA-256 |
| --- | --- |
| `runtime/ports/telemetry.py` | `7e44109b2fc840111cb0bd4d74b93099edd4096f7daafcf855fe5c06096a6690` |
| `runtime/telemetry.py` | `b3bd26c663ef2990a0a5c958ba909cd37c6c4dd328ba27b81696c1cc32ff3acf` |
| `integrations/telemetry/sdk.py` | `e62210088b28b3956bb926f768aa81c92682954483addfd4dc05e39ac47fcbc7` |
| `integrations/telemetry/worker.py` | `df1e9e8f2800a48f255218d833ad517329e39668b3f6a9cb4777f283ccdcd7f7` |

最终 `test_runtime_consumer.py`：`e9bc02d11dc2dfaf5608da07df00a00ee82c50943cc334610dcdfadb79893a95`，共享区和隔离副本一致。

## 已通过的本地证据

| 范围 | 结果与含义 |
| --- | --- |
| 纯投影、隔离、候选 UoW、SDK、进程生命周期 | 同一隔离构建 41 项，19.972 秒，无 skip；实际 SDK 载荷和真实本地 HTTP，包含默认关闭、环境隔离、401/429/503、断网、重定向、响应上限、队列满、进程死亡、锁竞争、有界强制关闭 |
| 两家完整运行链、晚到 usage、重建、重试取消、审批恢复 | 5 项，640.599 秒，无 skip；最后加强审批泄露断言后单项 5.412 秒复验通过 |
| 原业务架构与 C 工具 harness | 原架构 4 项、原 harness 27 项通过；原 ToolTrace 规范及队列快照断言未改 |
| 静态检查 | 4 个 L 生产入口 strict mypy，normal imports 通过；源码编译、UoW 补丁 `git apply --recount --check` 通过 |

两家完整链路均使用真实 `RunDriver`、原业务服务、双 SQLite、自定义 `StateGraph`、实际模型 SDK 和实际 Windows 原生读取；只有模型 HTTP 响应受控。每条链恰为 planner、actor、actor、evaluator、reporter 五次模型请求，一次原生读工具，一份正式成功结果和一次 `run.finished`，claim 正常释放。

模型/工具的原 Run、step、attempt、call 和实际图段逐项与账本核对。usage 修订使本地总量从 100 变为 106 tokens，同 observation 的身份和起点不变；重复证据不重复计量；失败提交回滚不导出。服务重建后读取原 attempt，实际传输、凭据读取与请求数仍为五次。实际 DTO 再经过官方 Langfuse SDK 的受控 HTTP 传输，逐项核对 trace/span/parent、绝对 usage 和字段白名单。

两家均经过原 429 持久重试，再取消第二次实际请求。观察 sink 抛异常时，原本地请求仍排空、费用仍按账本结算、预留归零、claim 释放、正式取消结果唯一，两个原传输各关闭一次。没有为遥测重发模型/工具。耗时缺少原已提交测量时保持未知，未由壁钟或跨进程单调时钟推算。

审批消费者复用真实嵌套 Human 图、两个 SQLite 和原 HumanWaitService。暂停请求期间保存决定，关闭并重建原 saver/service，再消费原 intent，重复确认不增加消费。pending/approved/consumed 三个 SDK 修订具有相同 trace/span/startTime；决定没有被当成实际消费或工具授权。

假秘密实际进入模型响应、工具文件和后续模型请求。捕获的 SDK 发送载荷不含该标记、模型凭据、正文、`restricted_raw`、原始续接、本机路径或实际 resume 引用。SDK 仅用独立的假 Langfuse 凭据认证受控传输。没有真实模型或真实 Langfuse 服务调用。

## 可复现命令

工作目录为上述固定基线 worktree，先带入本轮 L 文件。环境初始化不会改共享依赖锁：

```powershell
uv pip install --python D:/Desktop/python_learn/DevFlow/.local/langfuse-runtime-consumer/Scripts/python.exe --extra agent -r pyproject.toml langfuse==5.3.0
uv pip check --python D:/Desktop/python_learn/DevFlow/.local/langfuse-runtime-consumer/Scripts/python.exe
$env:PYTHONPATH='C:/Users/24586/.codex/worktrees/langfuse-local-acceptance/DevFlow/backend/src;C:/Users/24586/.codex/worktrees/langfuse-local-acceptance/DevFlow'
& D:/Desktop/python_learn/DevFlow/.local/langfuse-runtime-consumer/Scripts/python.exe -m unittest tests.telemetry.test_projection tests.telemetry.test_architecture tests.telemetry.test_uow_handoff tests.integrations.telemetry.test_sdk tests.integrations.telemetry.test_worker -v
& D:/Desktop/python_learn/DevFlow/.local/langfuse-runtime-consumer/Scripts/python.exe -m unittest tests.integrations.telemetry.test_runtime_consumer -v
```

## 失败与修复记录

- 首版消费者错误复用了含 `super()` 的兄弟 fixture 方法，成功场景 315.131 秒超时；修正 fixture 归属后继续。
- 早期全事务扫描夹具导致 `MODEL_TIMEOUT`，改为精确 owner 成功返回后的观察，不修改生产模型超时；修正后重试/取消单项 18.252 秒通过。
- A 在制 Run 创建列 `state/status` 不一致导致一次 0.430 秒初始化失败。使用固定基线隔离验证，没有修改 A 文件或跳过业务检查。
- 新独立环境冷导入诊断出现 15.547 秒阻塞，终止该诊断后增加无网络 SDK 预热及异常重试快速失败检查。SDK 构造不发送请求，生产超时保持不变。
- 291.448 秒两项初跑中审批通过，工具观察器没有等待异步 `_finish` 导致图段关联断言失败；补真实 `await` 后最终五项通过。
- SDK/worker/UoW 的初次失败和资源修复见 [progress](langfuse-progress.md)。所有验收命令已退出，未发现本套件残留 Python 进程。三个早期临时源码目录的清理因执行策略拒绝仍单列记录，不属于存活导出进程。

## 未通过的交付门

这里的观察器是测试接线，包装 `_settle`、`record_usage`、异步 `_finish` 与 `scheduler.settle` 的成功返回。主线生产用例没有被自动接线，候选 UoW 补丁只在临时源码副本验证。A 仍需消费通知、原图段关联、可信配置/秘密目的绑定、可选依赖锁、检查入口和 bootstrap 生命周期，并用实际主线组装重复关键矩阵；B/C 的语义消费核对仍待完成。

网络/缓冲/退出故障已有实际 exporter/进程组件证据，业务异常隔离已有实际 RunDriver 证据；尚不能声称主线 bootstrap 在所有这些组合故障下已经验收。真实 Langfuse 项目的目标版本、实际上报、远端去重/修订可见性和查询对账均未验证。最终目标条件见 [handoff](langfuse-handoff.md)，L3/10.6 与 L4 保持未完成。
