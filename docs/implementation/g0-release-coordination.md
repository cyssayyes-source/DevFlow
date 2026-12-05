# G0 独立领域契约发布协调

A 维护共享 check/catalog/manifest/baseline；B/C 各自维护领域 schema、codec、fixture 和测试。
旧 v1/v2 schema、HTTP 及两份 baseline 不改写。

| 维护方 | 新增独占目录 | 内容 |
| --- | --- | --- |
| B | `contracts/schemas/graph-v1/` | graph.schema.json 与可核实图位置、输入批次、写者/等待证据 |
| B | `contracts/schemas/model-v1/` | model.schema.json 与 Provider/单 attempt 边界 |
| B | `contracts/schemas/context-v1/` | context.schema.json 与 manifest/SourceGuard/容量 |
| B | `contracts/schemas/agent-v1/` | agent.schema.json 与角色决策及新 runtime 能力 DTO |
| C | `contracts/schemas/tools-v2/` | tools.schema.json、execution.schema.json，含文件身份/写入事实 |
| A | `contracts/schemas/desktop-v1/` | 启动/ready/退出与新增鉴权内容读取的独立版本契约 |

各域使用对应独立 `$id`，旧聚合 schema 不搬动。候选 embedded schema 与正式文件须有一个权威源，codec 显式消费正式文件或由同一源生成并检查一致性，不维持两份手工副本。

本轮先提交领域文件和正反例并由消费方核对，再由 A 验证所有引用/打包/旧读取与混版拒绝，统一新增 release 2.1.0 的 baseline。该 release 是新增领域文档，不把 HTTP/event/HITL 机械升级。冻结前新 public 文件会使现有 contracts.check 报未发布，这是暂时的真实状态，不跳过或放宽 require_all。各域可独立执行 schema/codec 单测。

A 只在所有拟纳入本次 release 的文件已定稿且兼容验收通过后冻结；若后续运行时仍需修改接口，使用新的域版本/新发布，不覆盖已冻结文件。G0 全部门槛未完成前仍不对外声明执行就绪。

2026-12-06：B 8415cbf 的角色输出已定稿；A 消费评审复现的 desktop/execution 整数边界问题分别修复并验证。契约套件 132 项与七域定向 68 项通过。发布 2.1.0 包含上述八个新 schema 文件；model-v2 正在 `contracts/candidates/` 独立实现，未进入本次基线。完整 G0 集成仍未放行。

2026-12-06 第二次冻结：2.2.0 纳入 model-v2/context-v2/agent-v2/graph-recovery-v1/desktop-v2/approval-display-v1 六个新增文件。B 确认四域无在制修改，32项定向codec/角色/恢复用例通过；A `3adeca1` 及 B `9aefe25` 证明真实计量/dispatch/双SDK消费。C 已确认 `19c3482` 的审批展示96项聚焦回归及真实生产者到多页正文再到主进程验证，修复的指针/数值边界无已知剩余差异；owner-v2已通过安装运行及父进程崩溃消费。A 契约138项、25schema引用及既有3份baseline检查通过后创建新基线。冻结不开放run.control，不代替完整生产闭环、恢复/升级或G3/G4门槛。
