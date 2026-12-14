# R3 连续使用与故障处置

2026-12-14。运行 `desktop/tests/run-observation-reconnect.electron.mjs`，耗时 35.918 秒。固定离线 HTTP/SSE 夹具覆盖实时快照、SSE 断开、503 重试上限、保留旧快照、重连去重、legacy `/api/v2` 降级、workspace/URL/窗口身份冲突、无凭据与无发送副作用检查。场景通过。

测试脚本的截图等待在 Electron 字体加载阶段可能卡住，已改为非阻塞证据。失败时仅把 `failure.json` 复制到 `.local/acceptance-diagnostics`，完整夹具始终在进程关闭后清理。现场目录统一位于项目 `.local/test-fixtures`。

该证据只覆盖观测重连边界，属于离线产品路径验证，不代表 Python 后端安装态、真实模型或同 Run 写入恢复已通过。

同日尝试运行 `desktop/tests/run-observation-installed.electron.mjs`，在进入观测前以 `BACKEND_STARTUP_TIMEOUT` 退出，后端进程收到 SIGTERM，未执行安装态取消、重开和 55 条输入持久化断言。该结果记录为 R1a 启动前置阻塞，不计入 R3 通过。

后续重建包含 Skill schema 修复和 SchemaCatalog 生命周期复用的 runtime 后，带历史数据的实际安装态 Electron 场景通过。验证了持久快照/SSE、分页、重开、取消、55 条输入保持未应用、终态结果分页和控制能力关闭边界。后端同构造启动基准约 12.4 秒，低于 20 秒门。
