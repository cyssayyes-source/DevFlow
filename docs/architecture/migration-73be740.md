# DevFlow 后端架构迁移阶段记录

本记录以 `main` 的 `73be740` 为提交基线。下表列出能从该提交检出的功能。末尾单独记录当时工作区中的 Agent 改动。架构迁移仍在进行，尚未完成整体验收。

## 已提交的业务切片

下文源码路径相对于 [backend/src/devflow](../../backend/src/devflow/)。提交号用于定位代表性改动。

| 业务切片 | 已落地的职责与边界 | 代表提交 |
| --- | --- | --- |
| 桌面 HTTP 接入 | `api/transport/server.py` 管理连接、解析、容量和关闭。`api/transport/asgi.py` 将已受限的请求交给 `api/app.py` 的 Starlette Router。保留桌面会话认证和独立的 `contracts` 契约。 | `f7d76e1` |
| 工作区保护 | `application/workspace_protection` 管理检查点、回滚和保留策略。扫描、快照对象与影子 Git 分别位于 `infrastructure/workspace/protection`，Git 命令通过注入的执行器运行。 | `11c3852`、`8a3136e`、`d079ebb`、`5dae30a` |
| SQLite 与审计 | 保留 Unit of Work 和递增迁移。领域仓库集中在 `infrastructure/sqlite/repositories`，调用方控制事务。Agent 决策回执、步骤接受和事件写入可随版本校验失败一起回滚。 | `6d11ab4`、`e5a9146` |
| 工具、审批与技能 | `application/tool_execution` 定义工具准入、预留和结算能力。审批展示共用脱敏规则，工具组回放和进度检查共用结算证据。技能读取限定在授权范围内。 | `58f00af`、`1a5ec53`、`e1deb0e`、`a04b52a` |
| Run 与恢复 | `application/runs` 和 `application/recovery` 承担准入、取消、监督决策、图停止证据及恢复判定。运行时继续管理异步任务所有权和结算时序。 | `0ffb616`、`fa72af3`、`3366742`、`b392aac`、`2c39d1f` |
| 上下文和模型 | 压缩材料注册与回放共用规则，模型重试和用量结算共用证据。上下文计量与模型供应商使用同一份请求投影。 | `2e226fe`、`f7974a0`、`7e06144`、`ec220d4` |
| 会话、记忆与索引 | 桌面会话初始化通过应用服务组装。记忆索引复核逻辑与 SQLite 快照读取分离，本地索引操作与取消逻辑移出 HTTP 层。 | `4d28aba`、`0128a4f`、`4939e4b` |
| 组装与依赖检查 | `bootstrap.py` 组装桌面执行服务、原生工具网关和写入日志。分层检查约束具体实现的构造位置和工作区依赖。已删除旧 `runtime/ports` 源模块及部分无调用方的转发模块。 | `ac89789`、`d2b1df9`、`d895e58`、`93c2cec`、`73be740` |

## 工作区保护的实际行为

任务取得工作区写入权后记录基线。可写工具在调用前后记录检查点，任务结束时记录终态。保护服务使用独立影子仓库，Git 不可用时可降级到内容寻址快照。无法建立必要的保护记录时拒绝继续写入。任务失败默认保留现场。

**检查点记录工作区状态，文件写入证据决定能否撤销。** 回滚会核对工作区身份、任务和目标检查点，逐文件验证写入证据与当前状态。用户后来修改的文件，以及命令执行期间出现但无法归属给 Agent 的差异，都不会被强制覆盖。其他可安全恢复的文件继续处理。比如补丁修改了两个文件，用户随后编辑了其中一个，回滚可以恢复另一个，并报告用户编辑过的文件发生冲突。

以下接口均需桌面会话认证。路径以 `/api/v2/workspaces/{workspace_id}/checkpoints` 为公共前缀，两个 POST 请求均需 `Idempotency-Key`。

| 操作 | 方法与相对路径 | 请求参数 |
| --- | --- | --- |
| 查询 | GET 公共前缀 | 可选单个查询参数 `run_id` |
| 回滚 | POST `/{checkpoint_id}/rollback` | JSON 仅含 `run_id` 和 `root_identity`。恢复到任务开始时使用基线的 ID。 |
| 清理 | POST `/cleanup` | JSON 仅含 `root_identity`，按保留策略执行。 |

回滚结果分为 `restored`、`skipped` 和带原因的 `conflicts`。回滚本身也会生成检查点。若状态为 `unknown`，不能据此断定所有文件已恢复。默认每个工作区保留最近 10 个任务，每个任务最多 100 个检查点。写入准入会为后续记录预留容量。清理会记录结果，尚未成功删除的 Git 引用留待重试。

实现依据见 [API 请求校验](../../backend/src/devflow/api/workspace_protection.py)、[保护服务](../../backend/src/devflow/application/workspace_protection/service.py) 和 [存储不变量](storage-invariants.md#workspace-protection)。

## Agent 迁移现场（未包含在 73be740 中）

| 切片 | 记录时的状态 | 合入前尚需核对 |
| --- | --- | --- |
| `agent/documents/` | 已暂存。七个文档编解码模块及共用回退校验已迁入，保留旧路径导出，已更新主要调用方和 mypy 清单。 | 核对旧导出兼容性及原生工具指纹边界。 |
| `agent/nodes/` | 未暂存。六个节点模块已迁入，旧路径提供兼容导出。 | 更新生产导入和两处测试对 `human_control.version` 的替换目标，补充类型检查清单。 |
| `agent/graphs/` | 未暂存。七个图编译模块已迁入，公开了图变体编译和资源解码函数。 | 对齐 `role_preparation.py` 和 `resource_boundary.py` 的导入与调用，补充类型检查清单。 |

三个切片此前分别做过定向测试、Ruff 和 mypy 检查。合并后的调用链仍待验证。建议按文档编解码、节点、图编译的依赖顺序分别验收和提交。图适配器迁移与跨模块私有状态访问的收敛尚未完成。

**发布约束**  当前组合工具目录无索引版本为 9，有索引版本为 10。`runtime/agent_sources.py` 属于已发布源码指纹范围，因此文档迁移保留该调用方的旧导入。修改受保护源码前须核对[原生工具版本规则](../implementation/native-release-boundary.md)，避免旧配置静默切换工具实现。

## 验证范围

本次整理核对了提交历史、暂存区、工作区及相关源码，未重新运行测试。按切片验证时可参考[快速验证说明](../architecture-migration.md#fast-verification)。跨平台、跨 Python 版本的完整回归和发布检查仍需以对应 CI 结果为准。
