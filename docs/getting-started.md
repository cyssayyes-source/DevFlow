# 项目启动指南

本指南从仓库根目录开始，使用 Windows PowerShell。启动桌面、启用模型执行、完成任务验收是不同的能力；以下命令不会自动执行模型请求或修改目标仓库。

当前源码默认启动组合工具 Agent，已接入自动会话历史、右侧执行详情、会话内审批、索引管理、工作区验证设置和记忆候选审查。已有源码 Electron 离线修复闭环记录，但安装版在原 20 秒门仍有 `BACKEND_STARTUP_TIMEOUT`，不能认定冷启动可靠性或完整安装验收已通过。当前结果见[进展核查](implementation/2026-12-11-progress.md)，历史范围见[桌面交付核查](../desktop/docs/session-c-delivery-gates.md)。

## 环境准备

- Windows x64；原生文件身份、进程监管及桌面打包按 Windows 实现。
- Python 3.12 或 3.13，以及 [uv](https://docs.astral.sh/uv/getting-started/installation/)。
- Node.js 22.12 或以上，附带 npm。

先确认命令可用：

```powershell
uv --version
node --version
npm --version
```

## 首次启动桌面

在仓库根目录执行。构建会读取当前工作区，发布或复现时应使用同一已提交源码，避免把其他会话尚未完成的改动装入后端副本：

```powershell
uv sync --locked --extra dev --extra agent --extra index --extra telemetry
uv build --wheel
cd desktop
npm ci
node scripts/stage-backend.mjs --download-dependencies
npm run dev:desktop
```

`uv sync` 创建根目录 `.venv`，`uv build` 验证 Python 构建并准备构建依赖缓存。桌面 staging 脚本从该环境找到 Python，将项目 wheel、锁定的 `agent/index/telemetry` 依赖和独立解释器组装到 `desktop/.backend-runtime/`。首次需要网络获取依赖并预编译，耗时可能较长；这属于构建过程，不是应用的 20 秒启动门。安装依赖不会自动下载语义模型或启用遥测。

`dev:desktop` 编译 Electron main/preload、启动 Vite，再打开桌面窗口。终端显示实际渲染地址；默认从 `127.0.0.1:5173` 开始选择可用端口。实际使用桌面窗口，浏览器打开这个地址不能代替 Electron 的本机能力。

## 日常启动与重建

只修改渲染端时，在 `desktop/` 运行：

```powershell
npm run dev:desktop
```

React/CSS 在开发模式下热更新；main/preload 修改后需重启。后端源码、迁移、契约或 Python 依赖改变后，先通过桌面退出并等待后端结束，再在 `desktop/` 执行：

```powershell
node scripts/stage-backend.mjs --download-dependencies --replace
npm run dev:desktop
```

已有运行目录必须显式使用 `--replace`；若依赖全部缓存，可省略 `--download-dependencies`。重建替换应用代码副本，不删除用户业务数据。不要用删除数据库解决版本或启动错误。

拉取依赖变更后，先在仓库根目录重新执行 `uv sync --locked --extra dev --extra agent --extra index --extra telemetry` 和 `uv build --wheel`；若 npm 锁文件改变，再在 `desktop/` 执行 `npm ci`。当前对话渲染新增 Markdown 依赖，更新后应同步 npm 锁文件。

## 其他运行方式

以下命令均在 `desktop/` 执行。

### 运行构建产物

先完成后端 staging，再运行：

```powershell
npm run build:desktop
npm run start:desktop
```

这会使用 `dist/` 内的页面与 Electron 代码，无需 Vite。修改代码后要重新构建；后端修改仍需单独 staging。`npm run build` 仅构建渲染端，现已保留 Electron 产物，但不会更新 main/preload，不能替代 `build:desktop`。

### 仅预览前端

```powershell
npm run dev
```

打开终端输出的本地地址。该模式只有页面，没有 Electron IPC、系统目录选择、受管后端和真实工具执行。可用于样式开发，不能用于验证 Agent 端到端能力。

### 构建 Windows 应用目录

准备好最新后端运行目录后执行：

```powershell
npm run package:win
```

脚本会构建桌面代码，并在 `desktop/release/DevFlow-<version>-<hash>-win32-x64/` 生成 `DevFlow.exe`。它是未签名应用目录，不是安装器；已有目录不覆盖。旧可执行文件不会自动包含后来提交，运行前应核对目标产物。构建后可使用下列命令检查完整文件清单：

```powershell
node scripts/verify-windows-package.mjs '生成的应用目录绝对路径' 'package-manifest.json 中的 payload_sha256'
```

旧 C97 应用目录通过的是元数据模式检查，C111 逻辑包保留启动失败记录。后续组合模式私有 Python 运行目录已有实际启动/退出通过记录，仍不能代替当前完整应用包的问答、运行中退出和代码任务验收；C120 问答启动、C121 预编译组合工具包均再次超时。完整性校验也不等于任务验收。详见[当前桌面交付范围](../desktop/README.md#当前交付范围)、[组合模式验证](implementation/session-a2-product-integration.md)和[安装态验收](../desktop/docs/session-c-installed-logical-send.md)。

## 配置模型并发送任务

1. 在 Electron 设置的供应商页面添加 OpenAI 或 DeepSeek，确认协议和 API 地址，填写 API Key。主进程使用系统加密保存密钥，页面仅保留引用；地址改变时需要重新配置凭据。
2. 获取或手动添加模型 ID 并保存，在工作台添加目标仓库、创建或选择会话。
3. 在输入框下选择供应商/模型，显式设置最大推理轮次 `max_loops`；同会话历史由服务端自动选择并冻结，无需逐条勾选。
4. 点击发送。主进程绑定当前选择并执行一次 prepare/start，不弹出额外 Windows 生成确认窗。发送结果未知时查询原回执，避免重新发起同一任务。
5. 运行时在同一输入框补充要求；问题和工具审批显示在输入框上方。暂停、继续、取消按任务状态开放，回答不会自动解除暂停。

上述步骤依赖后端成功启动及相应能力就绪。正常任务生成目前仅支持 OpenAI Responses 和 DeepSeek Chat Completions；设置中的其他供应商预设、模型列表和连接探针不代表这些供应商已接入 Agent。连接测试会发出一次简短真实模型请求，可能计费。

设置的工具页面支持固定离线模型下载、目录/权重选择、校验和取消，并已接入后端索引管理。显式配置模型和语义检索后，由获准的构建/查询操作使用索引；下载文件本身不会自动扫描仓库。模型、工作区或源文件变化后可能需要重新构建，过期结果仍会被拒绝。

工作区验收设置可登记 unittest 的目标解释器、目录及必需范围，任务创建时冻结配置，执行仍需原进程审批。未配置时显示未执行验证；历史测试通过不自动证明当前文件和环境仍适用。对话详情中可查看对应任务记录，实时 LangGraph 图目前尚未实现。

## 后端与模型执行

后端由 Electron main 启动并管理，通过私有启动帧和 fd3 存活管道建立信任。`python -m devflow --desktop ... --owner-fd 3` 是受管子进程协议，不能直接粘贴到普通终端作为独立服务器启动；项目没有通用的 `uvicorn app:app` 入口。

当前 Electron main 固定选择 `logical_tools_agent`，受管启动器传入 `--desktop-logical-tools-agent`，使用 `desktop-profiles.v3`、`logical-observation.v2` 和 `run.control`。自动历史准备协商 `desktop-generation.v3`，发送 `logical-run.v2` 请求；旧显式来源保留 v2 准备入口，确认、回执查询和撤销沿用现有协议。该模式接入读文件、目录、文本写入/编辑、补丁、受管进程及索引工具，具体调用仍经过权限和审批。新任务按显式 `max_loops` 限制逻辑步骤，同步骤重试不增加轮次，真实请求与 token 继续计量。

Python 不带 Agent 模式时仍为元数据服务，旧 `--desktop-readonly-agent` 保留预算模式兼容，`--desktop-logical-agent` 保留逻辑只读模式。它们都不等于当前 Electron 默认选择。当前提供 `local-index.v1`、`workspace-validation.v1` 及逻辑观察中的验证投影，不声明独立 `validation.read` 或 `run.recover`；界面不能自行扩大能力。

默认 staging 已包含 LangChain、LanceDB / ONNX / Tree-sitter 和 Langfuse SDK。Langfuse 仅在存在显式本地绑定时启用，由 Windows 凭据管理器提供密钥；无绑定时关闭，不扫描仓库中的密钥文件。接线及 SDK/worker 兼容代码已提交，但历史固定远端记录不能证明当前候选已通过遥测验收。日常启动不需要重新配置凭据或连接远端。

记忆管理复用业务库，支持显式写入、修订、遗忘和已完成任务的经验候选审查。自动经验召回默认关闭。需要试用时，在启动桌面的 PowerShell 中设置 `$env:DEVFLOW_MEMORY_RECALL = '1'` 后正常启动；不设置该变量时运行时不查询记忆。Workspace 作用域开关还可进一步禁用召回。候选正文仍是用户陈述，确认不代表当前代码事实已验证。详见[记忆合流记录](implementation/memory-integration-delivery.md)。

上下文压缩的后继请求、原输入回退与重试已有内部验证，新版双分支的生产 Owner/RunDriver 合流和默认配置启用仍未完成。详见[剩余集成门槛](implementation/session-b-remaining-acceptance.md)、[索引产品接线](implementation/session-a2-index-product.md)与[Langfuse 接线证据](implementation/langfuse-production-wiring.md)。

## 验证与排查

在仓库根目录检查后端契约和回归：

```powershell
# 日常改动优先运行，通常约 10 秒
uv run --no-sync python -m devflow.check --smoke

# 只检查分层边界
uv run --no-sync python -m devflow.check --quick

# 发布或大范围迁移前运行完整回归
uv run --no-sync python -m contracts.check
uv run --no-sync python -m devflow.check --all
```

`--smoke` 只覆盖架构守卫、受控管道和 HTTP server，不启动 Electron、模型、索引器或项目测试进程。按域修改时可使用 `--suite workspace`、`--suite tools` 等定向套件，避免本地迭代重复运行完整集成回归。

平台及可选组件测试需准备各自声明的环境；真实收费模型验证应单独显式执行。桌面构建检查在 `desktop/` 执行 `npm run build:desktop`。

`ab71f55` 的独立源码导出通过后端契约检查：47 个 Schema、20 份发布基线及 244 项测试；合流记录也有桌面完整构建和生成件检查通过结果。此前自动历史改动导致的已发布契约不一致已由版本化入口处理。后续在制修改不继承该通过结论，发布前仍须在目标提交的干净源码上复核。

| 现象 | 检查方式 |
| --- | --- |
| 找不到 `.venv/Scripts/python.exe` | 回到仓库根目录完成 `uv sync`，再运行 staging |
| 首次 staging 提示离线依赖缺失 | 先执行 `uv build --wheel`，并给 staging 加 `--download-dependencies` |
| 提示后端运行目录已经存在 | 完整退出 DevFlow 后使用 `--replace` |
| 改后端后行为仍旧 | 重新 staging；仅重启桌面不会更新 Python 副本 |
| `BACKEND_STARTUP_TIMEOUT` / 后端启动失败 | 记录源码、私有后端和包版本及原日志；最新组合模式仍有冷启动失败。不要通过删库、延长超时或反复重启掩盖失败 |
| `DESKTOP_PROFILE_PRESET_CHANGED` / 工具目录冲突 | 核对前后端是否同一已提交构建；旧配置自动升级尚未完善，需要经过版本校验的配置登记处理，不手工改库或删除历史任务 |
| 已发送但长期没有回复 | 查看对应轮次状态和诊断；准备失败、等待模型与观察断线不同。旧后端曾因准备接口不兼容在模型调用前失败，先核对是否已重建副本，不自动重发原任务 |
| 浏览器里无法选择本机目录或执行工具 | 使用 `npm run dev:desktop` 打开的 Electron 窗口 |
| 发送入口不可用 | 确认后端就绪、工作区/会话与受支持模型已选、最大轮次已填写；未知原发送须先核实，不能被新请求替换 |
| 已下载模型但语义检索不可用 | 核对后端索引能力、显式配置、模型校验及当前工作区索引状态；文件下载不等于索引已建好 |
| 重复启动或数据目录占用 | 退出原实例并等待其安全关闭，不删除存活锁或业务库 |

启动器、运行目录和打包细节分别见 [启动器](../desktop/docs/session-c-launcher.md)、[运行目录](../desktop/docs/session-c-install-layout.md)及 [桌面说明](../desktop/README.md)。旧验收文档记录的是各自构建与测试范围，不等同当前安装产物。
