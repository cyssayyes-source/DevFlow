# R2 单文件 Python 修复

2026-12-11。以 `94c53ed` 为诊断起点。R2 修复、自动历史 v3 契约与 Memory 在制代码在 `main` 原工作树合流。R1a 启动和 R1b 性能整改暂缓。

P03 用临时 Python 小项目复现 `calculator.py` 的 `add()` 错误地执行减法。唯一补丁将减法改成加法并保留用户注释。工作区配置使用该项目独立的 `.venv/Scripts/python.exe`，运行 `test_calculator.py` 中的一个用例。固定模型序列为计划、读取、补丁、测试、提交步骤、评估和正式报告。补丁与项目测试各用原审批流程。P04 在同一次读文件和补丁提案后拒绝，沿用 R0 冻结的三次模型响应和 `MODEL_LOOP_LIMIT_REACHED` 终态。反例单独检查同一审批回执重试、用户内容保留以及项目测试失败。

原 20 秒门下，源码 Electron 回放曾在桌面组合工具准备期间触发 `BACKEND_STARTUP_TIMEOUT`。源码诊断允许通过 `DEVFLOW_ACCEPTANCE_STARTUP_DIAGNOSTIC=1` 为测试启动器设置 120 秒的观察窗口，生产代码继续使用原门槛。鉴权、进程归属、工具、审批和持久化均走原入口。

桌面原来的默认排除项顺序不符合后端要求，报告目录也必须被准确排除。修正后，Electron 已跑通测试范围保存、真实读取、输入框上方补丁审批、同一批准回执重试和一次补丁，原文件中的用户注释保留。

项目测试准备随后返回 `FILE_ACCESS_DENIED`。新建范围改用 `.devflow-validation` 保存报告。清单排除项只表达跳过哪些路径，允许声明排除 `.git` 等受保护目录。实际访问仍适用原路径权限检查。Conda 的隔离回放解释器补齐了该发行版放在 `Library/bin` 的运行库。

回放复用测试选择器和已记录执行命令的原始绑定校验，核对该请求的同 Run 归属与实际内容。终态验证按 Run 版本、业务字段和既有证据围栏复核，计量事件单独推进的游标可以在观察期间变化。

在合流前的诊断树 `405ab2fa` 上，源码 Electron 正向场景为 `succeeded`、`validation_status=passed`，并显示正式答复。拒绝场景为 `failed`、`MODEL_LOOP_LIMIT_REACHED`，目标文件字节未变，无补丁授权和项目测试执行。两项分别用时 218.812 秒和 122.207 秒，均含临时夹具准备和退出，使用固定离线模型响应。

合流提交 `ab71f55` 通过完整桌面构建、244 项契约测试、41 项桌面定向测试及 35 项后端定向测试。同一候选的三条源码 Electron 诊断均完成夹具断言。耗时包含建库、夹具和退出。

| 场景 | 耗时 | 实际结果 |
| --- | ---: | --- |
| 批准 | 485.913 秒 | 七次离线响应。批准回执重放，补丁执行一次。项目解释器运行 1 项测试并通过，显示正式答复。 |
| 拒绝 | 234.719 秒 | 三次离线响应。进入 `MODEL_LOOP_LIMIT_REACHED` 失败终态，原文件字节保留，未执行补丁或测试。 |
| 项目测试失败 | 219.964 秒 | 七次固定离线响应。报告验证了 1 项失败，Run 以 `failed`、`REQUIRED_VALIDATION_FAILED` 和 `validation_status=failed` 结束。已批准补丁保留，claim 释放，正式答复明确说明测试失败且不宣称修复成功。源码 Electron 使用诊断启动观察窗口，未放宽生产启动门。 |

失败终态修复提交为 `04f81f3`、`80552eb`、`a2fb131`、`bf1b387`、`333efaf` 和 `31a3560`。失败结算 10 项、验证成功终结 3 项及进程验证 15 项后端定向测试通过，失败场景 Electron 回放通过。安装态桌面、最终 Diff 和测试记录展示、真实 Provider 仍待验收。

`c371bbc` 将源码 Electron 临时现场移入项目 `.local/test-fixtures`，默认在进程关闭后清理。失败时仅保存启动/传输/错误记录与截图到 `.local/acceptance-diagnostics`，完整现场需要显式设置 `DEVFLOW_KEEP_TEST_FIXTURE=1`。清理后的项目测试失败场景再次通过，用时 211.307 秒。随后用无效桌面产物路径触发验收脚本失败，确认诊断日志保留、完整夹具目录清空，且没有该夹具对应的 Electron/后端进程。

在仓库根目录运行 `node desktop/tests/logical-send-source.electron.mjs --repair`。拒绝与测试失败分别用 `--repair-deny` 和 `--repair-test-fails`。已安装桌面、最终 Diff 和测试记录展示、真实 Provider 仍待验收。

2026-12-14。增加 `--repair-live` 的受限 DeepSeek 验收夹具。live transport 只允许 `https://api.deepseek.com/v1/chat/completions`，底层 HTTP 与 SDK 重试均为 0，最多 10 次请求，持久化记录只含请求/响应字节数、SHA-256、HTTP 状态和 token 用量。离线正向场景已完成审批、单次补丁、项目解释器测试和正式答复。截图等待曾导致离线脚本末尾超时，已将证据截图等待上限调整为 60 秒。

真实 Provider 验收未形成有效响应。用户授权的一次 DeepSeek `deepseek-flash` 验收期间，受限 transport 记录了连接尝试但没有收到 HTTP 响应，Run 停留在模型阶段并由验收超时清理。此前两次启动前的尝试因本地网络审计规则拦截而未到达 Provider。未继续重试付费请求，因此真实模型成功、失败处理和费用结果仍待后续单独授权。live 配置已修正为生产 adapter 所需的 `https://api.deepseek.com/v1` 基地址。该结论不替代受控离线验收。

后续源码核对确认，桌面 Provider 目录原先把 DeepSeek 默认地址写成 `https://api.deepseek.com`。生产 SDK 会在基础地址后追加 `/chat/completions`，因此会生成缺少 `/v1` 的请求地址。live 夹具此前按 DeepSeek 官方 OpenAI 兼容地址校验为 `/v1/chat/completions`，这解释了验收中反复出现的本地 `AssertionError` 和零响应记录。目录默认值已改为 `https://api.deepseek.com/v1`。已有用户配置仍需在设置页重新保存为带 `/v1` 的地址后才会使用修正值。
