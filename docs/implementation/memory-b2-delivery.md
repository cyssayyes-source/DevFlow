# B2 记忆候选与受控召回交付记录

## 工作范围

- 开始时基线为 `195de15748b8983017694e17e82532b2b549dd8c`，验证时 HEAD 为 `338b199d5a200a28f44f88d54982a632d6adc751`。本工作包写入 `backend/src/devflow/memory/`、`tests/memory/test_candidates.py` 和本记录。B1 与 B2 两份 DDL 提案依次在临时迁移集中应用。业务库正式版本仍为 50，正式编号由合流负责人确定。
- 选择 B2 规格允许的显式同步路径。用户选定终态 Run 并提供一条简短的经验草稿。本机用例核对同 Workspace 的 `run.finished`、正式结果消息 ID、版本与 hash。成功、失败和取消保留账本中的真实状态。记录正文的证据类别保持为用户陈述。
- 每个 Run 和策略版本只提出一次候选。复投校验完整请求摘要。相同 Workspace 的同标题经历中，精确重复保留现有记录，冲突由用户决定保留旧版、替换、并存或遗忘两条。审查和记录修订在同一事务完成。完成审查后清除候选正文，保存来源和最小去重信息。

## 消费与时效

- `MemoryCandidateService` 提供提出、列待审查、确认、拒绝及已保存条目的来源查看。用户可编辑将要保存的修订。候选状态与活跃记忆分开，待审正文不进入 FTS。
- `MemoryContextSource` 首批提供已确认、与当前版本匹配的 Workspace 经验。调用方提供本次核实的适用工作区摘要。相同版本仍需检查已落库的终态和正式结果版本。过期、替换、停用、遗忘或摘要变化使条目退出召回。B1 用户偏好继续走显式查询。
- 召回优先精确标题或关键词匹配，再取 FTS 候选，应用条数上限和序列化字节预算。全局开关默认关闭，关闭时无查询。已选项为 `reference_only`，可投影到现有 `SourceVersion`。消费方应重新核对当前工作区并在发送及采纳前复核已选项。

## 验证与合流

候选 schema 的正式注册见[跨 Run 记忆合流](memory-integration-delivery.md)。

~~~powershell
$env:PYTHONPATH = 'backend/src'
& .venv\Scripts\python.exe -m unittest discover -s tests/memory -v
& .venv\Scripts\python.exe -m unittest discover -s tests/context -q
& .venv\Scripts\python.exe -m mypy backend/src/devflow/memory
~~~

固定语料在同一 Workspace 的两个 Session 中覆盖 Python 测试入口查找。启用后可取到已确认的历史经验，关闭时验证零数据库访问。使用现有确定性 Context Builder 验证可选来源被预算裁剪，使用现有 SourceGuard 验证撤销导致旧选项失效。同名 Workspace、过期、版本变化、冲突替换、遗忘及重试作为负例。另验证 B1 升级后保留原有正文和 FTS 命中。

B1/B2 共 19 项测试、完整 Context 套件 211 项测试及 Memory 模块严格类型检查通过。

产品合流仍需注册迁移、接入已授权的桌面用户入口、提供由当前相关文件和配置核实的摘要，并将来源核验接到运行时关口。自动召回默认关闭。真实 Provider 的任务表现、token 变化和工具调用收益待按已定义的开关对照测量。
