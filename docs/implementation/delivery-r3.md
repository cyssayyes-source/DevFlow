# R3 连续使用与故障处置

2026-12-14。运行 `desktop/tests/run-observation-reconnect.electron.mjs`，耗时 35.918 秒。固定离线 HTTP/SSE 夹具覆盖实时快照、SSE 断开、503 重试上限、保留旧快照、重连去重、legacy `/api/v2` 降级、workspace/URL/窗口身份冲突、无凭据与无发送副作用检查。场景通过。

测试脚本的截图等待在 Electron 字体加载阶段可能卡住，已改为非阻塞证据。失败时仅把 `failure.json` 复制到 `.local/acceptance-diagnostics`，完整夹具始终在进程关闭后清理。现场目录统一位于项目 `.local/test-fixtures`。

该证据只覆盖观测重连边界，属于离线产品路径验证，不代表 Python 后端安装态、真实模型或同 Run 写入恢复已通过。

同日尝试运行 `desktop/tests/run-observation-installed.electron.mjs`，在进入观测前以 `BACKEND_STARTUP_TIMEOUT` 退出，后端进程收到 SIGTERM，未执行安装态取消、重开和 55 条输入持久化断言。该结果记录为 R1a 启动前置阻塞，不计入 R3 通过。

后续重建包含 Skill schema 修复和 SchemaCatalog 生命周期复用的 runtime 后，带历史数据的实际安装态 Electron 场景通过。验证了持久快照/SSE、分页、重开、取消、55 条输入保持未应用、终态结果分页和控制能力关闭边界。后端同构造启动基准约 12.4 秒，低于 20 秒门。

同日 `desktop/tests/workbench-history.electron.mjs` 在当前工作台构建下通过，覆盖双 Run 切换、延迟会话消息页在切换后丢弃、Unicode 投影分页与 HTML 转义、空会话草稿隔离、退出时排队 Run 终态发现、正式结果分页以及新 Run 详情不混入旧 Run 消息。修正了该脚本中已失效的旧界面选择器和安全拒绝错误码断言。Electron 每次关闭都会处理工作台内的安全退出确认框，测试失败时也会结束客户端、保留小型诊断并清理项目 `.local/test-fixtures` 中的大体积副本。测试进程正常退出，完整历史现场已清理。

同日以 `DevFlow-0.1.0-a83608dab7f7-win32-x64` 包运行 `desktop/tests/logical-send-installed.electron.mjs`。包清单完整校验以及 ASAR 主进程文件与当前 Electron 构建的一致性检查通过。首次尝试被 30 秒后端就绪断言提前判失败，未进入 Provider TLS 握手或交互断言。失败 JSON 和截图保留在项目诊断目录，1.41 GB 临时安装副本在应用退出后删除。此安装态逻辑发送出口仍待验证，不计为 R3 通过。该脚本的退出路径现与历史场景一样显式确认安全关闭对话框。

复核发现后端 ready 的测试默认等待实际上只有 30 秒。固定包直接启动在新配置目录实测约 12 秒；完整包先复制到含空格和中文的隔离目录后，复制约 45 秒，后端首次启动约 38.6 秒，超过了测试自身的 30 秒就绪断言。将该测试断言改为 120 秒后，后端正常报告 ready，声明能力齐全。首次启动验收窗口验证后已隐藏，避免覆盖使用者桌面。完整安装态逻辑发送流程仍未完成，后续测试在等待本地无响应 TLS 夹具时中断，所以不能据此宣布整项验收通过。
