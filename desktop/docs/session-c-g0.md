# C 会话桌面 G0 交接

日期：2026-12-05。范围：K7/K10 提案，以及 C4 的独立传输基础组件。本文不是新发布契约；未接入真实后端、未声明 C4/C5/C6 验收完成。

## 当前实现

- `src/main/backend/sse.ts`：有界 UTF-8 SSE 分帧，处理跨 chunk 的字符和 CR/LF/CRLF、注释心跳、多行 data；限制 chunk、单行、单帧和单次输出数量。异常后关闭解析器，EOF 丢弃不完整帧；没有网络、令牌或自动重连逻辑。
- `src/main/backend/runProjection.ts`：冻结 v2 事件身份和序号守卫、快照请求代次、410 失效处理、Unicode code point 文本合并。事件缺口、未知类型/主版本、资源版本倒退或 reducer 失败要求刷新；迟到快照不能覆盖较新的请求或 SSE 序号。
- 所有组件尚未在 main/preload/workbench 接线。业务 DTO 必须先经严格 JSON 解码与完整 v2 schema/语义校验，`EventIdentity`/`SnapshotIdentity` 仅提取排序字段，不冒充完整客户端验证器。消息辅助函数只合并文本，调用者还须验证来源字段；`content_ref` 未读取时不能当空正文。业务 reducer 须为纯函数，异常不能留下部分业务状态。
- SSE 的每个持久事件须有显式 `id` 和 `event`；不会沿用上一条事件 ID。CR 按 CRLF 预留字节额度，因此 CR-only 流可能提前达到限额。调用者须把网络 chunk 限制在配置上限内，并在错误后取消读取/重取快照。
- 没有新增执行器入口、通用 IPC、任意 URL 代理、凭据读取或模拟后端成功。

## K7 启动与退出协议提案

以下语义交 A 核对并发布独立握手契约，不能向冻结健康响应添加字段。

1. main 从受信安装位置选择固定 Python/backend 入口，按用户数据目录启动唯一后端；不接受 renderer 提供程序路径、启动参数或后端地址。后端负责数据目录 OS 单实例锁。
2. main 生成短期随机启动秘密，通过专用继承管道交给受管后端；不放在 argv、URL、普通日志或 renderer。后端仅绑定 loopback 随机端口，返回有界、版本化的启动应答，带实例身份、端口、协议/能力及本次启动关联值。main 核对其来源与进程身份；具体字段、帧格式和秘密轮换交 A/C 确认。
3. TCP 监听与 `ready` 分开。后端先完成迁移检查、监管初始化、reconcile，再声明可执行就绪；健康状态和 admission gate 分开，恢复未完成可提供受限诊断。main 保存令牌，HTTP/SSE 仅访问该受信绑定，禁止重定向及 renderer 覆盖目标。
4. 协商分别核对 API、事件、HITL、问题、工具、图及能力版本，不能根据单个版本号推断全支持。无法表达控制协议时只读展示并要求升级，不能自动降级到执行模式。
5. preload 只暴露具体业务方法和可退订的单 Run 订阅。main 校验当前主窗口、主 frame、来源、参数、资源归属；退订、导航和销毁取消传输，不解释为业务取消。重挂载不重复发送命令，写命令使用幂等键。
6. 关闭时查询权威活跃 Run，包括 paused/waiting_input/waiting_approval；用户选择取消并退出后，后端关闭新准入、发出取消并核实进程树/图写者/预留已处置，返回可核实退出结果，main 才退出。超时保留停止进度及重试/返回入口；不能用关闭 SSE、根 PID 消失或 HTTP 202 代替安全退出。

待 A 提供：启动握手 schema/入口、临时认证生命周期、健康/就绪能力协商、关闭准入和受管退出结果；待 C0/C2 提供真实 Job Object 及异常退出证据。当前 Electron 单实例锁已存在，Python 启动/安装包/受管关闭尚未实现。

## K10 功能与服务端能力对照

| 当前桌面功能 | 当前事实 | 已冻结 API / 接入缺口 |
| --- | --- | --- |
| 新建、选择本地会话 | `useWorkbench` 保存 localStorage | 有 Session 创建/列表、Run 创建/快照契约，后端未实现；不能把旧本地记录伪造成历史 Run |
| 会话改名、归档、恢复 | localStorage 操作 | 19 个操作不包含对应命令；产品是否服务化先确认，不擅自扩建 |
| 工作区目录选择和添加 | main 选目录，renderer 本地保存 | 有工作区创建契约、无独立工作区列表操作；真实根身份、重叠检查由后端执行，目录选择不代表已注册 |
| 任务发送 | 保留草稿、显示未连接 | 待真实创建 Run、配置和能力校验，不返回模拟执行成功 |
| 权限、工具和终端设置 | 下一 Run 的本地偏好 | v2 尚无三预设快照/策略授权的新契约；冻结审批工具不支持 allow 自动执行 |
| 供应商/模型设置 | 本地 `openai-compatible/anthropic` 配置提案 | 运行时 profile 为 `openai.responses.v1/deepseek.chat-completions.v1`，不得按名称猜映射 |
| 供应商连接探针 | main 短期单次绑定，探测模型列表 | 不是可信持久配置、生成授权或模型工具能力验收；K8 由 A/B/C 对接 |
| 文本附件 | 当前窗口内存、每会话最多 5 个 | 无正式附件上传/输入引用契约；不可通过本地路径绕过后端授权 |
| 记忆设置 | 本地条目及开关 | 无已发布长期记忆 CRUD/应用协议；不声称已用于后端上下文 |
| 代码资源、消息预览 | fixture 内容或本地附件 | 有 artifact 元数据列表、消息 content/content_ref；K6 正文读取/分页/限额仍缺失 |
| 主题、语言、草稿、折叠和选中项 | 本地 UI 状态 | 继续本地维护，不需要业务状态服务化 |
| 暂停、继续、审批、提问、引导、取消、恢复、验证 | 尚未真实接线 | 冻结控制 API 可用于 fixture 消费，真实行为须 A5/B4 和 C 工具链验收 |

## 验证入口与门槛

在 `desktop/` 运行：

```powershell
npm run build:desktop
node --test tests/run-transport.test.mjs tests/provider-connection.test.mjs
```

本次实测环境：Windows、Node.js 24.22.1、npm 11.19.1、仓库锁定的 TypeScript 7.0.2 / Electron 45.6.1 / Vite 8.4.1。`npm run build:desktop` 通过；上述 Node 测试 42/42 通过、无跳过，其中新增传输测试 17 项，现有探针回归 25 项。`git diff --check` 通过。没有访问真实模型、凭据或外部网络服务。

新增测试只证明字节流分帧、排序/刷新和文本合并等组件行为；它不证明完整 DTO 验证、HTTP 鉴权、Electron IPC、窗口关闭、安装包或真实后端端到端完成。组件没有用户界面改动，因此本次不以浏览器截图替代主进程验收。

K6/K7/K8 发布和 A API 就绪后，C4 才能连接 main transport、受限 preload、全量单 Run reducer 和现有工作台；依次验证真实快照/SSE、审批等待、其余控制与退出。不能让当前 serviceUrl 本地偏好成为带令牌的任意 URL 请求入口。
