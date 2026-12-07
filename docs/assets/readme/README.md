# README 截图来源

以下图片从本地已有验证产物原样复制，不修改界面内容或拼接任务结果。截图中的数据与能力范围按对应验证记录解释。

| 文件 | 原始验证产物 | 场景与复现入口 |
| --- | --- | --- |
| `workbench.png` | `output/playwright/workbench-installed-desktop.png` | Electron 安装态持久工作区/会话测试；[`workbench.electron.mjs`](../../../desktop/tests/workbench.electron.mjs) |
| `run-records.png` | `output/playwright/run-facts-desktop.png` | 固定契约测试数据下的任务记录与预算；[`run-facts.browser.mjs`](../../../desktop/tests/run-facts.browser.mjs)、[验证记录](../../../desktop/docs/session-c-run-facts.md) |
| `tool-approval.png` | `output/playwright/human-interaction-approval-dark.png` | 固定契约测试数据下的审批与脱敏展示；[`human-interaction.browser.mjs`](../../../desktop/tests/human-interaction.browser.mjs) |

这些截图用于展示已实现的界面及验证场景，不作为真实模型任务成功率或完整代码修复流程的证据。原始 `output/playwright/` 是忽略目录；此处保留用于 GitHub README 展示的副本。
