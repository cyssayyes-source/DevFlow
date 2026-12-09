# 项目启动指南

本指南从仓库根目录开始，使用 Windows PowerShell。启动桌面、启用模型执行、完成任务验收是不同的能力；以下命令不会自动执行模型请求或修改目标仓库。

当前源码已接入逻辑轮次 Agent、直接发送及会话内人工交互，但只开放只读工具。桌面交付记录中的 C111 新逻辑模式包和部分源码启动曾超过原 20 秒启动门并出现 `BACKEND_STARTUP_TIMEOUT`；A 的组合启动路径后来在 Windows Node-owned Listening 测试中以 16.072 秒通过同一启动门，但该测试不代表当前默认桌面入口或安装包已验收。请按下方命令启动源码 Electron，并把当前构建的启动、退出和任务验收分开核对。最新边界见[桌面交付核查](../desktop/docs/session-c-delivery-gates.md)。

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
uv sync --locked --extra dev --extra agent
uv build --wheel
uv run --no-sync python -m contracts.check
cd desktop
npm ci
node scripts/stage-backend.mjs --download-dependencies
npm run dev:desktop
```

`uv sync` 创建根目录 `.venv`，`uv build` 验证 Python 构建并准备构建依赖缓存。桌面 staging 脚本从该环境找到 Python，将项目 wheel、锁定依赖和独立解释器组装到 `desktop/.backend-runtime/`。首次需要网络获取依赖；构建脚本仍检查锁定版本和哈希。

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

拉取依赖变更后，先在仓库根目录重新执行 `uv sync --locked --extra dev --extra agent` 和 `uv build --wheel`；若 npm 锁文件改变，再在 `desktop/` 执行 `npm ci`。

## 其他运行方式

以下命令均在 `desktop/` 执行。

### 运行构建产物

先完成后端 staging，再运行：

```powershell
npm run build:desktop
npm run start:desktop
```

这会使用 `dist/` 内的页面与 Electron 代码，无需 Vite。修改代码后要重新构建；后端修改仍需单独 staging。`npm run build` 仅构建渲染端并清空 `dist/`，不能替代 `build:desktop`。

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

当前已通过启动、退出、重启及文件完整性检查的 C97 包仍是元数据模式；包含逻辑发送的 C111 包曾在原 20 秒门内启动失败，尚无当前逻辑模式安装包通过验收的证据。A 的 16.072 秒结果来自内部组合模式的 Node-owned 启动测试，未替代 C111 或默认桌面入口验收。完整性校验不代表启动或 Agent 任务验收。详见[当前桌面交付范围](../desktop/README.md#当前交付范围)、[包完整性](../desktop/docs/session-c-package-integrity.md)和[逻辑模式包失败记录](../desktop/docs/session-c-installed-logical-send.md)。

## 配置模型并发送任务

1. 在 Electron 设置的供应商页面添加 OpenAI 或 DeepSeek，确认协议和 API 地址，填写 API Key。主进程使用系统加密保存密钥，页面仅保留引用；地址改变时需要重新配置凭据。
2. 获取或手动添加模型 ID 并保存，在工作台添加目标仓库、创建或选择会话。
3. 在输入框下选择供应商/模型，显式设置最大推理轮次 `max_loops`；需要引用历史消息时，通过来源选择器选择。
4. 点击发送。主进程绑定当前选择并执行一次 prepare/start，不弹出额外 Windows 生成确认窗。发送结果未知时查询原回执，避免重新发起同一任务。
5. 运行时在同一输入框补充要求；问题和工具审批显示在输入框上方。暂停、继续、取消按任务状态开放，回答不会自动解除暂停。

上述步骤依赖后端成功启动及相应能力就绪。正常任务生成目前仅支持 OpenAI Responses 和 DeepSeek Chat Completions；设置中的其他供应商预设、模型列表和连接探针不代表这些供应商已接入 Agent。连接测试会发出一次简短真实模型请求，可能计费。

设置的工具页面还支持固定离线模型下载、目录/权重文件选择、校验、重新校验和取消。文件就绪并不启用语义检索或自动扫描仓库，仍需后端索引作业和工具接线。

## 后端与模型执行

后端由 Electron main 启动并管理，通过私有启动帧和 fd3 存活管道建立信任。`python -m devflow --desktop ... --owner-fd 3` 是受管子进程协议，不能直接粘贴到普通终端作为独立服务器启动；项目没有通用的 `uvicorn app:app` 入口。

当前 Electron main 固定选择 `logical_agent`，由受管启动器传入 `--desktop-logical-agent`，要求 `desktop-profiles.v2`、`desktop-generation.v2`、`logical-observation.v1` 和 `run.control`。默认工具仍是只读；新任务按显式 `max_loops` 限制逻辑步骤，同步骤重试不增加轮次，真实请求与 token 继续计量。单次请求、上下文和工具技术限制仍保留，不代表执行无边界。

Python 不带 Agent 模式时仍为元数据服务，旧 `--desktop-readonly-agent` 保留预算模式兼容；不要把它们与当前 Electron 默认选择混淆。组合读/写/进程运行时只在显式 Python 组装中验证，尚未发布正常 CLI 开关。当前启动不声明 `validation.read` 或 `run.recover`，设置项和 UI 按钮不能代替这些能力。

LangChain 模型适配随 `agent` extra 安装；LanceDB / ONNX / Tree-sitter 引擎和 Langfuse 的可选依赖、产品组装尚未纳入此默认启动流程。上下文压缩替换、后继请求登记/恢复/采纳、发送和重试已有内部真实图消费者验证，但生产 Owner/桌面接线与启用仍未完成。详见[后端协议说明](../backend/README.md)、[本地索引交接](implementation/tool-local-index-handoff.md)与[Langfuse 状态](implementation/langfuse-progress.md)。

## 验证与排查

在仓库根目录检查后端契约和回归：

```powershell
uv run --no-sync python -m contracts.check
uv run --no-sync python -m devflow.check --all
```

平台及可选组件测试需准备各自声明的环境；真实收费模型验证应单独显式执行。桌面构建检查在 `desktop/` 执行 `npm run build:desktop`。

| 现象 | 检查方式 |
| --- | --- |
| 找不到 `.venv/Scripts/python.exe` | 回到仓库根目录完成 `uv sync`，再运行 staging |
| 首次 staging 提示离线依赖缺失 | 先执行 `uv build --wheel`，并给 staging 加 `--download-dependencies` |
| 提示后端运行目录已经存在 | 完整退出 DevFlow 后使用 `--replace` |
| 改后端后行为仍旧 | 重新 staging；仅重启桌面不会更新 Python 副本 |
| `BACKEND_STARTUP_TIMEOUT` / 后端启动失败 | 记录源码/包版本与原日志；C111 逻辑包仍未验收，A 的组合启动测试通过不代表默认桌面路径通过。参见 C-BUG-006 和 A-BUG-012。不要通过删库、延长超时或反复重启掩盖失败 |
| 浏览器里无法选择本机目录或执行工具 | 使用 `npm run dev:desktop` 打开的 Electron 窗口 |
| 发送入口不可用 | 确认后端就绪、工作区/会话与受支持模型已选、最大轮次已填写；未知原发送须先核实，不能被新请求替换 |
| 已下载模型但语义检索不可用 | 文件准备和索引执行是不同能力；当前默认启动尚未接通索引工具 |
| 重复启动或数据目录占用 | 退出原实例并等待其安全关闭，不删除存活锁或业务库 |

启动器、运行目录和打包细节分别见 [启动器](../desktop/docs/session-c-launcher.md)、[运行目录](../desktop/docs/session-c-install-layout.md)及 [桌面说明](../desktop/README.md)。旧验收文档记录的是各自构建与测试范围，不等同当前安装产物。
