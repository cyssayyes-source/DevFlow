# 项目启动指南

本指南从仓库根目录开始，使用 Windows PowerShell。启动桌面、启用模型执行、完成任务验收是不同的能力；以下命令不会自动执行模型请求或修改目标仓库。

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

在仓库根目录执行：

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

这会使用 `dist/` 内的页面与 Electron 代码，无需 Vite。修改代码后要重新构建；后端修改仍需单独 staging。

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

脚本会构建桌面代码，并在 `desktop/release/DevFlow-<version>-<hash>-win32-x64/` 生成 `DevFlow.exe`。它是未签名应用目录，不是安装器；已有目录不覆盖。旧可执行文件不会自动包含后来提交，运行前应核对目标产物。详见 [Windows 打包说明](../desktop/docs/session-c-windows-package.md)。

## 后端与模型执行

后端由 Electron main 启动并管理，通过私有启动帧和 fd3 存活管道建立信任。`python -m devflow --desktop ... --owner-fd 3` 是受管子进程协议，不能直接粘贴到普通终端作为独立服务器启动；项目没有通用的 `uvicorn app:app` 入口。

已提交的桌面默认选择工作区、会话和记录服务。后端另有显式 `--desktop-readonly-agent` 组装：固定只读工具、Provider/profile 注册、生成交换及同任务控制均有独立测试。新只读配置使用受控图处理持久模型重试，旧配置保留原图与历史身份。

产品交互以“点击发送直接启动、人工审批位于当前会话输入框上方”为目标；这一入口、多供应商凭据衔接及仅保留可配置最大循环次数的新限制模式仍在集成。历史逐 Run Windows 确认与七类预算契约仍可出现在旧实现和测试中，不作为新交互的完成证据。当前主线不承诺从桌面完成任意写入、测试与恢复闭环。

LangChain 模型适配随 `agent` extra 安装；LanceDB / ONNX / Tree-sitter 引擎和 Langfuse 的可选依赖、产品组装尚未纳入此默认启动流程。不要把仅安装依赖或填写 API Key 当作功能已启用。详见 [后端协议说明](../backend/README.md)、[本地索引交接](implementation/tool-local-index-handoff.md)与 [Langfuse 状态](implementation/langfuse-progress.md)。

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
| 浏览器里无法选择本机目录或执行工具 | 使用 `npm run dev:desktop` 打开的 Electron 窗口 |
| 发送入口不可用 | 核对实际 backend capability 和集成状态；模型配置本身不开放执行能力 |
| 重复启动或数据目录占用 | 退出原实例并等待其安全关闭，不删除存活锁或业务库 |

启动器、运行目录和打包细节分别见 [启动器](../desktop/docs/session-c-launcher.md)、[运行目录](../desktop/docs/session-c-install-layout.md)及 [桌面说明](../desktop/README.md)。旧验收文档记录的是各自构建与测试范围，不等同当前安装产物。
