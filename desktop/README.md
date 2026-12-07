# DevFlow 桌面客户端

Electron + React + TypeScript 桌面客户端，沿用架构文档的 `desktop/` 模块边界。主进程位于 `src/main/`，受限桥接位于 `src/preload/`，渲染端位于 `src/renderer/`。桌面启动时播放一轮 7.3 秒动画，再进入参照 Codex 布局的会话工作台；`/?view=splash` 保留循环预览。尚未接入 Agent 后端或模型执行。

## 工作台

- `features/workbench/`：项目与会话导航、新建/搜索/重命名/归档和恢复、对话记录、草稿、文件查看器、设置。
- 创建工作区时点击路径区域打开系统文件夹选择器，自动填入完整本机路径和目录名；名称可以修改，路径只能通过重新选择更换。取消不修改原选择，未选择目录不能添加。主进程校验并规范化实际目录，项目与首个会话一次性创建。
- 浏览器预览没有本机目录桥接，会提示使用桌面版。桌面版和浏览器预览各自保存数据，不自动迁移。
- 会话、草稿与非秘密配置存入 `devflow.workbench.v1` 本地存储；损坏数据与存储不可用有明确反馈，不在初始化时覆盖旧记录。
- 文件附件只在本次页面会话中保存，每个会话最多 5 个、单个不超过 512 KB；未上传或执行。源文件查看器读取真实源码，初始历史记录来自启动动画开发记录。
- 发送任务时明确提示本地服务未连接并保留草稿，不生成模拟 Agent 回复，也不创建伪造的执行状态。当前服务地址和模型名称只作为待接入配置保存。
- 设置支持浅色、深色、跟随系统，以及简体中文/英文。使用 `i18next` 和 `react-i18next`；翻译目录为 `src/renderer/i18n/`，中文原文作为稳定键，英文资源位于 `locales/en.json`。历史消息、文件路径和代码不自动翻译。
- 输入框下方直接选择「默认拒绝 / 请求审批 / 完全放开」，当前仅保存配置，尚未接入后端授权。三档行为、下一 Run 生效和执行版本门槛见[权限规范](../docs/design/06-sandbox-security.md#permission-presets)。模型菜单按启用的供应商分组，支持搜索；停用供应商或删除当前模型时清空对应选择。旧的只读权限迁移为默认拒绝。
- 左侧头像展开本地账户信息、当前工作区和供应商余额区域。尚未接入供应商余额 API，金额显示 `--`，状态显示未连接或已停用。
- 头像上方的设置按钮打开独立页面 `#/settings/general`。分类包含通用、供应商、工具、终端和记忆；支持供应商及记忆的增删改与启停、工具开关和终端限制。这些配置尚未连接后端执行逻辑。
- 供应商选择包含 OpenAI、DeepSeek、Kimi、智谱 GLM、Gemini、通义千问、Anthropic、硅基流动、Groq、Mistral、xAI 和自定义 OpenAI 兼容接口。自动填入常用地址，仍可修改以匹配地区、代理或订阅入口。OpenAI 是供应商，自定义 OpenAI 兼容接口是第三方网关/本机服务的通用协议入口。
- API Key 可直接填写，由主进程使用 Electron `safeStorage` 加密保存到用户数据目录；浏览器存储只记录不可读引用，不保存 key。凭据绑定协议和 API 地址，编辑时不回传明文；更换地址需重新填写。系统加密不可用时拒绝持久化。保留环境变量和无需鉴权两种方式，旧环境变量配置继续可用。设置变更先保存，再清理不再引用的旧凭据。
- 「获取模型」读取模型列表并提供可选择的真实模型 ID；不预设账户可用模型。没有列表接口或列表不完整的平台可手动添加模型 ID，例如智谱 GLM。Gemini 使用原生模型 API 并过滤不支持 `generateContent` 的模型。已选模型进入聊天菜单，支持供应商筛选和搜索；按钮显示供应商与模型名称，区分同名模型。已登记会话与本地历史共用此选择器。
- 「测试连接」向选中的模型发送一次简短生成请求，最多请求 16 个输出 token，可能产生少量费用；返回耗时或失败原因，不保留生成内容。OpenAI Compatible 使用 Chat Completions，Anthropic 使用 Messages，Gemini 使用 generateContent。列表默认 10 秒超时，模型测试 15 秒；不自动重试、不跟随重定向，响应上限 1 MiB，携带凭据的远程连接必须 HTTPS。
- 主进程以 60 秒有效、单次使用的绑定固定操作、地址、协议、模型和凭据。修改配置、关闭编辑窗口或 renderer 退出撤销绑定并取消请求。旧环境变量模式仍经过系统原生确认，确认前不读取变量；直接填写的 key 和与地址绑定的加密引用无需额外环境变量确认。浏览器预览不能保存 key 或发送测试。
- 上述为桌面配置与协议测试能力。当前 LangChain 后端生产适配仅 OpenAI（Responses）和 DeepSeek（Chat Completions）；这些界面选项不会自动新增 LangChain 适配或开启尚未接通的任务生成入口。
- 动画通过按需加载挂载，结束后释放 Canvas、字形图集与动画帧。工作台不保留后台动画；完成后的页面刷新不重播，重新启动客户端会播放。

前端浏览器检查：

```powershell
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui open http://127.0.0.1:5173 --browser msedge
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui run-code --filename=desktop/tests/workbench.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui run-code --filename=desktop/tests/settings.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui run-code --filename=desktop/tests/settings-state.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui run-code --filename=desktop/tests/workspace-directory.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui run-code --filename=desktop/tests/provider-connection.playwright.js --raw
npx --yes --package @playwright/cli playwright-cli -s=devflow-ui close
```

检查覆盖中英文切换与重载、主题、会话操作、草稿保留、离线发送、添加工作区、文本附件、真实源文件和 320-2560px 响应式布局。以下为启动动画的运行与接入说明。

## 运行

需要 Node.js 22.12 及以上版本（推荐 Node.js 24 LTS）。从仓库根目录执行：

```powershell
cd desktop
npm ci
npm run dev:desktop
```

开发命令会启动独立的 Vite 服务并打开桌面窗口，端口占用时自动选择其他端口，退出时清理自身的服务。修改 main/preload 后重新运行命令，渲染端支持热更新。构建并运行桌面版：

```powershell
npm run build:desktop
npm run start:desktop
```

`npm run dev` 和 `npm run preview` 保留浏览器预览。`npm run build` 只构建渲染端并清空 `dist/`，之后启动桌面版应先执行 `npm run build:desktop`。当前提供源码运行与构建产物，尚未配置安装包或签名发布。

桌面 renderer 关闭 Node 集成，开启 context isolation 和 sandbox。供应商桥接仅提供 `prepareProviderConnection(config)`、`testProviderConnection(bindingId)`、`cancelProviderConnection()`、`saveProviderCredential(config)` 和 `removeProviderCredential(ref)`，不暴露通用 fetch、文件或凭据读取。主进程校验窗口、frame 和来源；生产资源使用受限 `devflow://app/` 协议与 CSP。网络操作绑定仅存在主进程内存，凭据不回传 renderer。连接测试不成为未来 Run 的供应商授权。

另提供受限的 `observeRun(selection, listener)` 只读订阅及退订函数。主进程核对窗口、主 frame、来源和完整 Run/Session/Workspace 归属；每个观察者只允许一条待确认更新。K7 启动绑定尚未接入时返回 `BACKEND_UNAVAILABLE`，现有工作台仍保留本地草稿，不能据此宣称已连接业务后端。边界与检查见 [Run observation IPC](docs/session-c-observation.md)。

客户端窗口、任务栏与浏览器使用已提交的 `public/assets/devflow.ico`（16–256px）和 PNG。根目录 `logo_code.txt` 是忽略跟踪的本地设计源；存在时 `npm run icons` 按其原始 SVG 重新生成图标并保留背景和配色，不存在时使用已提交图标。桌面开发与构建均可在全新克隆中运行。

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
