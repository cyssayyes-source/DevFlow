# DevFlow

基于 LangGraph 的本地 Coding Agent 工作台，面向个人学习、工程实践和求职作品集。

当前阶段（2026-12-07）：运行时、持久 Agent 图、Windows 工具及桌面接入已完成多轮组件与内部集成验证，已有完整备份包导出。产品后端现开放生命周期、展示投影、Run 只读观察及工作区/会话登记与发现；公开任务创建/控制、完整桌面修复流程和 G3/G4 验收尚未完成。新增入口见[工作台接入记录](docs/implementation/workbench-status.md)，此前整体范围见[进度快照](docs/implementation/2026-12-06-progress.md)。

## 已实现

[可执行契约基线](contracts/README.md) 位于 `contracts/`，当前发布为 2.4.0，保留此前五份冻结基线，包含 API、事件、图、模型、上下文、工具执行、桌面与工作区发现边界。检查入口为 `python -m contracts.check`；本次核对通过 27 份 schema、OpenAPI、6 份发布基线和 145 项测试。

[桌面客户端](desktop/README.md) 位于 `desktop/`，采用 Electron + React + TypeScript + Vite，主进程、受限 preload 与 renderer 分离。已接入受鉴权 HTTP/SSE、真实后端生命周期和 Run 只读观察，并实现控制、审批、问题与恢复交互组件；公开创建/控制能力和完整用户流程仍待组装验收。Windows 分发构建已有阶段验证，不能据此声明完整安装、升级和活跃任务退出已交付；最新证据见 [C 会话进度](docs/implementation/session-c-progress.md)。

[后端](backend/README.md) 已实现 31 次业务迁移、事务和调度、模型/工具 Gateway、持久人工等待、原执行所有者的暂停/取消/失败收尾、预算监管、部分恢复路径，以及双库和原件的冻结、备份导出与包校验。创建时固定的[运行配置](docs/implementation/run-profile-status.md)可在排队后精确重建，[内部 Run 驱动](docs/implementation/run-driver-status.md)接通原图、重试、人工等待和正式终结；产品启动组装与生成授权仍待接入。运行 `uv sync --locked --extra dev --extra agent` 后，以 `uv run --no-sync python -m devflow.check --all` 检查各套件；命令覆盖与实际执行结果分别记录。最新范围见 [A 会话进度](docs/implementation/session-a-progress.md)和[备份导出记录](docs/implementation/backup-export-status.md)。

[Agent 与模型组件](docs/implementation/session-b-progress.md) 已实现持久 LangGraph、两家 Provider、确定性上下文、计划/工具循环及真实等待协议。已有真实 DeepSeek 调用证据，两家 SDK 离线协议和内部集成持续验证；真实 OpenAI 验证此前延期，G3 的两家固定评测矩阵尚未执行完毕。摘要压缩和语义索引仍未启用。

## 设计文档

| 文档 | 内容 |
| --- | --- |
| [规范归属与整改追踪](docs/design/00-design-governance.md) | 单一规则归属、整改记录、契约版本对齐与实现前验证门槛 |
| [系统架构与技术选型](docs/design/01-system-architecture.md) | 目标、模块职责、依赖规则、运行环境、选型与实施顺序 |
| [Session、Run、Checkpoint 与状态机](docs/design/02-runtime-state.md) | 实体关系、执行状态、审批、恢复、取消和副作用处理 |
| [数据、API、事件与界面契约](docs/design/03-data-api-contracts.md) | 逻辑数据模型、事务、HTTP、SSE、前端映射与验收场景 |
| [工具、文件变更与验证协议](docs/design/04-tool-file-protocol.md) | 工具契约、脏工作区、逐文件 journal、撤销与测试证据 |
| [模型调用、重试与预算协议](docs/design/05-model-protocol.md) | 模型适配、尝试记录、重试责任与恢复后计量 |
| [执行边界、沙箱与权限策略](docs/design/06-sandbox-security.md) | 默认拒绝/请求审批/完全放开、策略快照与逐调用授权、Windows 本机与 Linux 隔离边界 |
| [故障处理、生命周期与备份](docs/design/07-reliability-lifecycle.md) | 存储故障、人工处置、退出升级、完整备份恢复 |
| [人机协同、暂停与运行中引导](docs/design/08-human-in-the-loop.md) | 安全边界暂停、继续、主动提问、有序引导、交互竞态和验收 |
| [模块交互与工具机器契约](docs/design/09-module-contracts.md) | 20 个模块边界、6 个工具、模型消息、schema 与请求结果校验 |
| [分层 Agent Loop 与运行时图设计](docs/design/10-runtime-dag.md) | Plan-and-Execute 外层、ReAct 内层、节点类型、LangGraph 子图、上下文、验收与恢复 |
| [记忆、上下文与压缩规则](docs/design/11-memory-context-compaction.md) | 记忆分层与失效、来源选择、必保内容、token 预算、摘要发布与恢复、验收场景 |
| [节点数据流、TypedDict 与 StateGraph](docs/design/12-graph-state-typeddict.md) | 根/子图状态、逐节点输入输出、update 合并、完整构图参考与持久停靠 |
| [通用工具框架与十二项原生工具](docs/design/13-tool-harness.md) | Registry/schema/Executor、权限接入、MCP、Hooks、Tracing、扩展目录与类型端口 |

建议先读 00 的规范索引，再读 01-03 和 08，按关注的模块阅读 04-07；记忆管理与上下文容量处理见 11。核心设计为 v0.4；其余文档保留各自版本。设计已补齐、契约验证通过与运行时实现通过分别记录，不能互相替代。

## 已确认的方向

- 优先学习和作品集展示，同时按可维护的工程标准实现。
- 客户端先支持 Windows；需要 Linux 时使用现有云服务器配合。
- 使用 LangGraph 编排，自行实现工具、执行策略、权限和恢复机制。
- 完整客户端采用 Electron + React + TypeScript + Vite，渲染端仅投影后端事实。
- 支持 OpenAI Responses 与 DeepSeek Chat Completions；每 Run 固定供应商、可配置 model_id 与 API profile，运行中不切换。
- Session 管理跨任务对话，每个 Run 拥有独立的 LangGraph checkpoint 链。
- 整体采用高内聚、低耦合的模块化单体，按实际扩展点隔离外部依赖。
- Windows 首版采用 controlled_local 受控本机执行，不等同于沙箱；需要隔离时接云端 Linux isolated_container，能力不满足时拒绝而非降级。
- 暂停在当前完整操作的安全边界生效，继续只解除手动暂停；问题回答与权限审批独立。
- 运行中引导持久排队，在下一安全边界优先应用并重新评估剩余计划，不自动批准操作。

## 首个交付目标

在指定工作区完成一个可复现的代码修复任务：输入需求、检索代码、澄清问题、审批修改、应用补丁、执行测试、展示差异与结果，并保存可检查的执行记录。过程中支持安全暂停/继续和引导调整，先通过对应的框架与竞态原型验证。

任务分工和放行条件见[三会话实施方案](docs/implementation/three-session-plan.md)，当前差距和本次检查见[进度快照](docs/implementation/2026-12-06-progress.md)。组件、内部集成、真实模型与完整产品验收分别记录，不用提交数或测试数推算完成百分比。

## 开源许可

本项目采用 [MIT License](LICENSE)。
