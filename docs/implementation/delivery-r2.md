# R2 单文件 Python 修复

2026-12-11。以 `94c53ed` 为诊断起点。R2 修复、自动历史 v3 契约与 Memory 在制代码在 `main` 原工作树合流。R1a 启动和 R1b 性能整改暂缓。

P03 用临时 Python 小项目复现 `calculator.py` 的 `add()` 错误地执行减法。唯一补丁将减法改成加法并保留用户注释。工作区配置使用该项目独立的 `.venv/Scripts/python.exe`，运行 `test_calculator.py` 中的一个用例。固定模型序列为计划、读取、补丁、测试、提交步骤、评估和正式报告。补丁与项目测试各用原审批流程。P04 在同一次读文件和补丁提案后拒绝，沿用 R0 冻结的三次模型响应和 `MODEL_LOOP_LIMIT_REACHED` 终态。反例单独检查同一审批回执重试、用户内容保留以及项目测试失败。

原 20 秒门下，源码 Electron 回放曾在桌面组合工具准备期间触发 `BACKEND_STARTUP_TIMEOUT`。源码诊断允许通过 `DEVFLOW_ACCEPTANCE_STARTUP_DIAGNOSTIC=1` 为测试启动器设置 120 秒的观察窗口，生产代码继续使用原门槛。鉴权、进程归属、工具、审批和持久化均走原入口。

桌面原来的默认排除项顺序不符合后端要求，报告目录也必须被准确排除。修正后，Electron 已跑通测试范围保存、真实读取、输入框上方补丁审批、同一批准回执重试和一次补丁，原文件中的用户注释保留。

项目测试准备随后返回 `FILE_ACCESS_DENIED`。新建范围改用 `.devflow-validation` 保存报告。清单排除项只表达跳过哪些路径，允许声明排除 `.git` 等受保护目录。实际访问仍适用原路径权限检查。Conda 的隔离回放解释器补齐了该发行版放在 `Library/bin` 的运行库。

回放复用测试选择器和已记录执行命令的原始绑定校验，核对该请求的同 Run 归属与实际内容。终态验证按 Run 版本、业务字段和既有证据围栏复核，计量事件单独推进的游标可以在观察期间变化。

在合流前的诊断树 `405ab2fa` 上，源码 Electron 正向场景为 `succeeded`、`validation_status=passed`，并显示正式答复。拒绝场景为 `failed`、`MODEL_LOOP_LIMIT_REACHED`，目标文件字节未变，无补丁授权和项目测试执行。两项分别用时 218.812 秒和 122.207 秒，均含临时夹具准备和退出，使用固定离线模型响应。

在仓库根目录运行 `node desktop/tests/logical-send-source.electron.mjs --repair`。拒绝与测试失败分别用 `--repair-deny` 和 `--repair-test-fails`。已安装桌面、最终 Diff 和测试记录展示、真实 Provider 仍待验收。
