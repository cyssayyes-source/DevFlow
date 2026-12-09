# DevFlow 桌面客户端

Electron + React + TypeScript 桌面客户端。主进程位于 `src/main/`，受限桥接位于 `src/preload/`，渲染端位于 `src/renderer/`。当前源码接入本机 Python 后端、持久工作区/会话、逻辑轮次模式的任务发送和任务控制。桌面启动时播放一轮 7.3 秒动画；`/?view=splash` 保留循环预览。

## 当前交付范围

以下状态更新于 2026-12-09，覆盖 C122 及已提交的正常组合工具接线。各轮证据文档保留当时的限制和失败记录，不应将旧文档的“下一步”当作当前功能状态。

| 层次 | 当前状态 | 证据与限制 |
| --- | --- | --- |
| 源码 Electron 发送链 | 已验证原 main/preload、加密 API Key、一次发送、真实离线 SDK 请求、暂停/继续/补充要求/取消和同目录重启 | [C110](docs/session-c-logical-send-electron.md)；不是完整 Agent 任务成功或安装态验收 |
| 正常源码启动 | main 固定选择 `logical_tools_agent`，发布 `desktop-profiles.v3`、`desktop-generation.v2`、`logical-observation.v2` 和 `run.control`，沿原单次操作审批执行 | [正常组合接线](../docs/implementation/session-a2-product-integration.md)、[目录版本发布](../docs/implementation/conversation-catalog-upgrade.md)；C120 新基线冷启动仍超时，不等于可靠启动或完整安装验收 |
| 任务观察重连 | 已验证浏览器按钮及真实 Electron IPC、HTTP/SSE、新旧协议绑定和错误拒绝 | [C116](docs/session-c-observation-retry.md)、[C117](docs/session-c-observation-reconnect-electron.md)；C117 后端生命周期和数据来自离线夹具 |
| 已验证应用目录 | C97 的 Windows x64、未签名、元数据模式构建 | [完整包校验](docs/session-c-package-integrity.md)；不包含后续逻辑任务发送能力 |
| 新组合工具包 | C122 已从当前提交构建，20,822 文件完整校验通过；实际启动仍超时 | [C122](docs/session-c-installed-logical-send.md#c122-current-committed-candidate)；包含 Python 预编译及当前合入修复，但原 20 秒启动门仍失败，不能称为可发布包；旧 C111/C121 失败保留 |

源码问答的实际后端验收仍被启动问题阻塞，见 [C113/C120](docs/session-c-question-electron.md)。C120 使用包含遥测启动顺序及问答 CSP 修复的匹配提交，仍在原 20 秒门超时，发送及凭据读取均为零。[C-BUG-006](../docs/implementation/bug-list-b-c.md) 保留旧只读包的失败和采样，组合模式另见 [A-BUG-012](../docs/implementation/bug-list-a1-a2.md)。安装器、干净 Windows 环境、升级/恢复、更多生成供应商和完整 G3/G4/G5 仍待交付。

## 工作台

- `features/workbench/` 包含后端持久工作台和独立的旧本地历史。已登记 Workspace/Session/Run/Message 来自后端；本地历史的重命名、归档等操作不会伪造对应服务端记录，也不自动迁移为 Run。
- 创建持久工作区由系统目录选择器取得 main 保留的选择，再提交登记；renderer 不能用任意路径替换选择。工作区和会话是独立请求，未知创建回执不会自动重发或按同名记录认领成功。
- 草稿、非秘密设置、选中项和明确选择的历史消息来源保存在客户端。损坏数据与存储不可用有明确反馈，不在初始化时覆盖旧记录。旧本地历史继续保留。
- 发送前选择供应商/模型和手动设置推理轮次上限 `max_loops`。点击“发送”即启动意愿，无额外 Windows 生成确认窗；main 绑定当前工作区、会话、配置、原请求及消息来源后执行原 prepare/start。没有隐藏的七项累计预算或假 deadline；同一逻辑步骤的失败重试不另计轮次，底层单次请求技术限制仍生效。
- 发送回执未知时保留原请求，仅查询原发送结果，不重新上传凭据或自动创建第二个任务。选择变化或页面重载不能替换原待核实请求。历史创建回执与当前任务快照分开展示。
- 当前任务使用同一输入框提交补充要求；问题和审批选项位于输入框上方。回答不会自动继续暂停任务，补充要求不会批准操作。权限和原版本由后端重新核对。
- 暂停、继续、回答、审批、补充要求和取消只在实际 `run.control` 能力及当前状态允许时执行。恢复还要求独立 `run.recover`，目前正常启动不声明；旧 `retryRun` 创建路径已关闭，新任务必须重新发送。
- 任务记录保留原 Run 的观察协议、版本和事件序号。瞬时读失败耗尽自动重连后可显式重连原记录；认证、协议或身份错误不会据此重试。Diff、日志正文、产物和验证只消费已登记投影及其独立能力，不从工具名称或结果引用推断。
- 后端不可用时保留草稿并显示实际错误，不生成模拟回复。浏览器预览没有本机目录、凭据或生产后端桥接；专用测试预览的数据来自明确的离线夹具。
- 会话历史来自后端持久消息页，正式回复只采用原任务的 `result_message_id`。执行记录、变更和诊断位于默认收起的任务详情；历史快照不会替换当前任务唯一的实时观察。实现与验收范围见[会话交付记录](../docs/implementation/conversation-first-stage.md)。
- 设置支持浅色、深色、跟随系统，以及简体中文/英文。使用 `i18next` 和 `react-i18next`；翻译目录为 `src/renderer/i18n/`，中文原文作为稳定键，英文资源位于 `locales/en.json`。历史消息、文件路径和代码不自动翻译。
- 旧本地页面和设置中的权限/工具/终端偏好不会覆盖后端固定策略，也不能启用未发布能力。三档权限的完整验收仍见[权限规范](../docs/design/06-sandbox-security.md#permission-presets)。
- 左侧头像展开本地账户信息、当前工作区和供应商余额区域。尚未接入供应商余额 API，金额显示 `--`，状态显示未连接或已停用。
- 头像上方的设置按钮打开 `#/settings/general`。离线模型设置支持固定模型的下载、目录验证和加密选择保存；文件准备就绪不代表索引或推理运行时已启用，见[离线模型设置](docs/session-c-offline-model-settings.md)。

## 供应商与凭据

- 供应商选择包含 OpenAI、DeepSeek、Kimi、智谱 GLM、Gemini、通义千问、Anthropic、硅基流动、Groq、Mistral、xAI 和自定义 OpenAI 兼容接口。自动填入常用地址，仍可修改以匹配地区、代理或订阅入口。OpenAI 是供应商，自定义 OpenAI 兼容接口是第三方网关/本机服务的通用协议入口。
- API Key 可直接填写，由主进程使用 Electron `safeStorage` 加密保存到用户数据目录；浏览器存储只记录不可读引用，不保存 key。凭据绑定协议和 API 地址，编辑时不回传明文；更换地址需重新填写。系统加密不可用时拒绝持久化。保留环境变量和无需鉴权两种方式，旧环境变量配置继续可用。设置变更先保存，再清理不再引用的旧凭据。
- 「获取模型」读取模型列表并提供可选择的真实模型 ID；不预设账户可用模型。没有列表接口或列表不完整的平台可手动添加模型 ID，例如智谱 GLM。Gemini 使用原生模型 API 并过滤不支持 `generateContent` 的模型。已选模型进入聊天菜单，支持供应商筛选和搜索；按钮显示供应商与模型名称，区分同名模型。已登记会话与本地历史共用此选择器。
- 「测试连接」向选中的模型发送一次简短生成请求，最多请求 16 个输出 token，可能产生少量费用；返回耗时或失败原因，不保留生成内容。OpenAI Compatible 使用 Chat Completions，Anthropic 使用 Messages，Gemini 使用 generateContent。列表默认 10 秒超时，模型测试 15 秒；不自动重试、不跟随重定向，响应上限 1 MiB，携带凭据的远程连接必须 HTTPS。
- 主进程以 60 秒有效、单次使用的绑定固定操作、地址、协议、模型和凭据。修改配置、关闭编辑窗口或 renderer 退出撤销绑定并取消请求。旧环境变量模式仍经过系统原生确认，确认前不读取变量；直接填写的 key 和与地址绑定的加密引用无需额外环境变量确认。浏览器预览不能保存 key 或发送测试。
- 当前正常任务生成明确支持 OpenAI（Responses）和 DeepSeek（Chat Completions）的后端适配。十二项设置预设和三种探针协议不等于十二家生成适配器；其他家族会明确拒绝生成，不能通过修改显示名称或 URL 冒充受支持家族。
- 生成复用已保存的加密引用，或显式环境变量名称映射；当前生成要求其中一种凭据来源，无鉴权探针选项不会自动变成无鉴权生成。非秘密配置登记不读取 key、不发模型请求；一次原发送才读取并上传单 Run 绑定凭据，未知结果只能无 secret 查询。配置更新使用原版本 CAS，旧 Run/profile/回执不被改写。

供应商 UI、真实 Electron 加密存储和重启证据见 [C89](docs/session-c-provider-workbench-integration.md)；当前发送链见 [C110](docs/session-c-logical-send-electron.md)。模型列表和探针不是任务生成授权或完整 Agent 验收。

## 运行

正常桌面运行面向 Windows x64，需要 Node.js 22.12 及以上版本（推荐 Node.js 24 LTS）、项目支持的 CPython 3.12/3.13 和 `uv`。以下从完整、已提交的同一候选源码开始，避免将其他会话的在制后端或不匹配锁文件打入 runtime。仅前端浏览器预览不需要 Python。

```powershell
uv sync --locked --extra dev --extra agent --extra index --extra telemetry
uv build --wheel
cd desktop
npm ci
node scripts/stage-backend.mjs --download-dependencies
npm run dev:desktop
```

`stage-backend.mjs` 从根目录 `.venv` 的原 CPython 构建固定 `.backend-runtime`，将项目 wheel 和哈希锁定依赖安装在独立目录，不使用 renderer 提供的 Python 路径。默认依赖安装离线；缓存缺失时可显式加 `--download-dependencies`。已存在 runtime 会拒绝覆盖，须先正常关闭使用它的 DevFlow，再执行 `node scripts/stage-backend.mjs --replace`；允许下载时两个参数可同时使用。更新后端或依赖后需要重新 staging，桌面构建本身不会更新私有 Python。

开发命令会启动独立 Vite 服务并打开 Electron 窗口，端口占用时自动选择其他端口。修改 main/preload 后重新运行命令，渲染端支持热更新。运行已构建桌面：

```powershell
npm run build:desktop
npm run start:desktop
```

`npm run dev` 和 `npm run preview` 仅提供浏览器预览。`npm run build` 只构建渲染端，现已保留已有 Electron 输出；主进程或 preload 改动后仍须执行 `npm run build:desktop`。主进程自动启动自己拥有的后端，使用固定逻辑模式和 fd3 身份/存活管道；不能在终端裸运行该 owned-child 命令来替代握手。后端未就绪时功能保持不可用，启动门仍为 20 秒，不自动切旧生成模式。

正常退出使用窗口关闭入口并等待原后端完成收尾；活跃、暂停和等待人工输入的任务也在该退出流程内。未核实安全退出时保留窗口和原资源，不把超时当作成功。C110 的源码验证与 C111/C121 的安装候选失败分别保留。

桌面 renderer 关闭 Node 集成，开启 context isolation 和 sandbox。供应商桥接仅提供 `prepareProviderConnection(config)`、`testProviderConnection(bindingId)`、`cancelProviderConnection()`、`saveProviderCredential(config)` 和 `removeProviderCredential(ref)`，不暴露通用 fetch、文件或凭据读取。主进程校验窗口、frame 和来源；生产资源使用受限 `devflow://app/` 协议与 CSP。网络操作绑定仅存在主进程内存，凭据不回传 renderer。连接测试不成为未来 Run 的供应商授权。

任务桥接同样仅提供固定业务方法：`sendGenerationRun`、只读 `observeRun`/退订、`retryRunObservation`、分页和具体控制。主进程核对窗口、主 frame、来源、当前连接和 Run/Session/Workspace 归属；每个观察者只允许一条待确认更新。认证 token 和后端端口不下发，已保存的 secret 不回传 renderer，也没有通用 IPC/HTTP/文件读取入口。

客户端窗口、任务栏与浏览器使用已提交的 `public/assets/devflow.ico`（16–256px）和 PNG。根目录 `logo_code.txt` 是忽略跟踪的本地设计源；存在时 `npm run icons` 按其原始 SVG 重新生成图标并保留背景和配色，不存在时使用已提交图标。桌面开发与构建均可在全新克隆中运行。

## Windows 应用目录

在同一已提交源码和匹配私有 runtime 下，从 `desktop/` 执行：

```powershell
npm run package:win
node scripts/verify-windows-package.mjs '生成的应用目录绝对路径' 'package-manifest.json中的payload_sha256'
```

构建器重新编译桌面，将 main/preload/renderer 放入 ASAR，私有 Python 放入 `resources/backend-runtime`，输出到版本/哈希命名的新 `release/DevFlow-...-win32-x64` 目录，不覆盖旧包。完整文件清单、大小和 SHA256 校验包括拒绝新增文件；构建哈希不是发布者签名。生成成功只证明构建和静态校验，仍须对原包验证实际启动、退出和重启。

目前没有已验收的安装器、自动升级或恢复入口。不要直接覆盖正在运行的应用目录，也不要将一次 `package:win` 成功描述为已通过冷启动或升级验收。C97、C111 和 C121 的准确路径、哈希及通过/失败范围见上表。

## 桌面验证入口

从 `desktop/` 运行，先完成 `npm run build:desktop`。不同历史 fixture 的解释器默认值不同，以下显式指定根目录 `.venv`；隔离源码没有该环境时，用 `DEVFLOW_CONTRACT_PYTHON` 指向实际项目解释器。浏览器/Electron runner 需要可导入的 Playwright，或用 `DEVFLOW_PLAYWRIGHT_MODULE` 指向已有模块；浏览器 runner 使用本机 Edge。

```powershell
$env:DEVFLOW_CONTRACT_PYTHON = (Resolve-Path ../.venv/Scripts/python.exe).Path
node --test tests/run-observation-retry.test.mjs tests/run-observation.test.mjs tests/run-store.test.mjs tests/mixed-run-observation.test.mjs
node tests/generation-send.browser.mjs --reconnect
node tests/run-observation-reconnect.electron.mjs
```

第一项覆盖 store/broker/preload 及固定协议，第二项验证实际 renderer 和桌面/窄屏按钮，第三项运行真实 Electron main/preload 与离线 HTTP/SSE。第三项明确替换后端生命周期，不能代替 Python 或安装态验收。历史消息来源浏览器流程使用 `node tests/generation-send.browser.mjs --sources`。

真实源码发送/退出用例为 `tests/logical-send-source.electron.mjs`，问答分支加 `--question`；安装候选用例为 `tests/logical-send-installed.electron.mjs <应用目录>`。两者均使用隔离数据和假凭据，启动阻塞及尚未执行到的下游断言已分别记录，不应反复重跑未改变的候选以取得一次通过。供应商探针与真实付费请求不属于上述离线测试。

## 接入

组件占满父容器，父容器需要明确的宽高。传入 `onComplete` 时播放一轮并回调，由父组件卸载后进入工作台；省略时持续循环。卸载会清理动画帧、尺寸监听、媒体查询监听和像素缓冲。

```tsx
import { DevFlowSplash } from './components/splash/DevFlowSplash';

export function StartupView() {
  return <DevFlowSplash label="DevFlow 正在启动" />;
}
```

可选属性：`className` 用于布局样式，`label` 提供屏幕阅读器描述，`onComplete` 用于单轮播放完成通知。系统启用减少动态效果时显示静态 Logo 和常亮光标，启动模式下 300ms 后进入工作台；页面进入后台时暂停动画。

## 参数

集中配置位于 `src/renderer/components/splash/config.ts`，也可从组件模块导入具名导出 `CONFIG`。修改配置源文件后重建即可生效。

- `tracks`：轨道数量、角度、字号、透明度、速度和字符间距。
- `logo`：字形采样间距、尺寸约束和原地字符替换频率。
- `durations`：FLOW 2200ms、CONVERGE 1400ms、HOLD 2500ms、DISPERSE 1200ms，共 7.3 秒。
- `terminal`：终端标记的尺寸、排列间隔和光标闪烁周期。
- `colors`、`fontFamily`：浅灰背景、深色语法配色和等宽字体栈。

真实代码位于 `src/renderer/components/splash/languages.ts`，由 highlight.js 解析，字符与空格保持源码顺序。七个字母固定对应七种语言：

| 字母 | D | e | v | F | l | o | w |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 语言 | C | C++ | Java | Go | Python | TypeScript | Rust |

字形由离屏 Canvas 采样，最终画布根据 `devicePixelRatio` 调整像素尺寸，每帧完全清空。每条轨道对应一条连续路径，代码字符沿路径逐个进入字形网格，在字母内部按折返路线依次归位；整个过程保持字符先后顺序，不拆成独立飞行的行块。散开时字符继续沿同一路径向前行进，返回原有轨道。定格后保留各自语言的语法颜色。桌面 Logo 最大宽度为 800px、字符字号为 9px；窄屏使用独立的宽度和采样字号。

运动中的字符复用按 DPR 生成的有限字形图集，避免每帧以不同小数字号和角度重新栅格化文字；网格内固定字号的正向文字仍直接绘制以保持清晰。图集只在场景重建时生成，窗口尺寸、DPR 或字体变化以及组件卸载时主动释放旧像素缓冲，采样用的全屏蒙版也会在采样后立即释放。

背景代码在汇聚阶段沿轨道离开屏幕，散开阶段从屏幕外沿原轨道重新进入；不通过透明度让代码流在画面内突然出现。浅灰背景为 `#F1F2F4`，代码使用深色语法高亮。

终端标记在 `terminalMark.ts` 中内置 `D`、`:`、`\`、`>` 的四个轮廓，不依赖本地设计源文件。FLOW 时在中央组成 2×2 方形，在汇聚阶段的前 30% 时间内移动到文字左侧并排成一行；HOLD 时文字右侧显示闪烁光标，光标字形底部与 DevFlow 对齐。散开阶段的前半程保持左侧排列，后半程回到中央方形。四个字符在所有阶段保持相同大小，缩放比例为桌面 1.55、窄屏 0.62，保留原始宽高比；移动只改变排列和位置。相关绘制与位置计算位于 `terminalMark.ts`。

## 验证

在开发服务器运行期间，从仓库根目录执行以下浏览器检查（首次运行需要下载 Playwright CLI，使用本机 Edge）：

```powershell
npx --yes --package @playwright/cli playwright-cli -s=devflow-check open http://127.0.0.1:5173 --browser msedge
npx --yes --package @playwright/cli playwright-cli -s=devflow-check run-code --filename=desktop/tests/splash.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-check close
```

检查覆盖四阶段时序、循环边界、七种语言的逐字母归属与源码保真、每轨道一条连续路径、字符顺序与单向行进、精确归位和轨道衔接、背景流的屏外离开与回归、终端标记排列及移动时段、光标状态、完整清屏、减少动态效果、后台暂停、卸载清理和 DPR 2/3 的窗口缩放。浏览器时钟先暂停再按测试进度推进，几何检查包含 280px 窄屏；HOLD 稳定性比较排除有意闪烁的光标区域。截图输出到 `output/playwright/`。

`tests/splash.performance.playwright.js` 可通过相同的 `run-code --filename` 命令运行，在 1440×900、DPR 2 下测量两轮真实 RAF 的分阶段绘制耗时与帧间隔。使用新的浏览器会话运行，避免功能检查中暂停的模拟时钟影响结果；其数值受机器负载影响，不设置固定的跨机器通过阈值。

`tests/startup.playwright.js` 在独立浏览器测试会话中验证启动时序、Canvas 非空、单轮完成、资源清理、刷新、减少动态效果与循环预览。`tests/provider-connection.playwright.js` 验证供应商目录、密钥输入与引用、获取/选择/测试/保存模型、旧响应丢弃、同名模型、中英文和窄屏布局，覆盖已登记会话与本地历史入口。网络与凭据存储测试：先在 `desktop/` 执行 `npm run build:electron`，再执行 `node --test tests/provider-connection.test.mjs tests/provider-credentials.test.mjs`。

`tests/provider-desktop.integration.mjs` 导出的 `verifyProviderDesktop(electronLauncher)` 用独立 `user-data-dir` 和本机 HTTP 模拟服务验证实际 preload/IPC、系统加密存储、重载后的凭据引用、所选模型请求和删除清理；传入 Playwright 的 `_electron`。测试不访问真实供应商账户。
