# B1 显式记忆交付记录

## 基线与职责

- 工作区基线为 `195de15748b8983017694e17e82532b2b549dd8c`。自动会话历史提交为 `524ab4e4badc68dce37a3521bc35ed139fe6757d`，使用 `logical-run.v1` 的 `history_selection=automatic.v1`。既有交付记录列出了后端与 renderer/IPC 验证、生成契约不一致和待办桌面验收。见 [自动会话历史交付](automatic-history-frontend.md)。
- 本工作包拥有 `backend/src/devflow/memory/`、`tests/memory/test_memory_service.py` 和本交付记录。业务库正式版本仍为 50。DDL 提案位于 `memory/schema.sql`，临时测试迁移集以版本 51 应用；正式编号由合流负责人确定。
- 现有 DesktopSession 验证本次桌面启动的持有者令牌。用户作用域需要合流方提供稳定的本机身份，Workspace 作用域需要合流方传入已授权的 `workspaces.id`。本机用例要求可信调用方显式构建 `MemoryAccess`，并在同一数据库快照或写事务中验证 Workspace 仍然存在。

## 本机用例与数据

- `MemoryService` 提供保存、查看、列表、修订、停用、遗忘、搜索及作用域召回开关。所有写入要求明确的用户动作。保存、修订和开关持久化作用域内幂等回执，回执只保存请求摘要和操作所需的最小元数据。修订与停用校验预期版本。
- SQLite 保存三种记忆、不可变内容修订及摘要、用户操作来源、证据类别和有效期。B1 的来源只接受本机用户操作，使用操作引用和规范化请求摘要。用户陈述的核实时间为空。过期记录退出检索，仍可在管理用例中查看。写入校验拦截已知凭据格式和部分常见个人标识，不能证明自由文本已脱敏。
- FTS5 以活跃修订为索引。在同一事务维护索引和权威数据，按作用域、状态和有效期过滤搜索结果。遗忘删除所有正文及其索引项，仅保留最小撤销记录和无正文回执。原消息和历史备份依照各自的保留策略处理。
- 提案依赖支持 FTS5 和 FTS 安全删除配置的 SQLite。联调使用 SQLite 3.51.0。索引完整性检查与重建走 `rebuild_search_index()`。正式发布前需在发行包内验证 SQLite 能力、迁移和备份兼容性。

## 合流与效果验证

正式迁移和桌面后端入口的后续交付见[跨 Run 记忆合流](memory-integration-delivery.md)。

本机用例可在临时升级库调用。桌面入口需要合流负责人接线和验收。当前自动召回关闭。候选确认、Context 预算选择与 SourceGuard 复核属于第二批。

固定复测任务使用同一版本的 Python 工作区，要求在新 Session 运行项目实际使用的测试入口。第一轮由用户明确记录只在该工作区生效的项目约定。第二批接线后，固定模型配置、工作区、权限及请求前缀，分别启用和禁用召回，各复测三次。记录正确入口命中、探索工具调用、输入 token 及延迟，同时对同名 Workspace、已撤销版本和过期数据运行负例。真实桌面、Provider 与跨会话收益待测。

## 验证命令

Windows 11、Python 3.13.9、SQLite 3.51.0。

~~~powershell
$env:PYTHONPATH = 'backend/src'
& .venv\Scripts\python.exe -m unittest discover -s tests/memory -v
& .venv\Scripts\python.exe -m mypy backend/src/devflow/memory
& .venv\Scripts\python.exe -m unittest tests.storage.test_sqlite tests.storage.test_business_backup -q
& .venv\Scripts\python.exe -m unittest discover -s tests/storage -q
~~~

记忆测试 9 项全部通过，覆盖并发重复保存、作用域拒绝、工作区替换、显式用户动作、敏感文本、修订冲突、过期、遗忘后的重试、事务回滚、FTS 重建及旧库升级、重启和临时库备份。严格类型检查与定向存储回归的 50 项测试通过。

完整存储套件共 330 项，2 项断言失败、11 项报错、1 项跳过。独立解包基线 SHA 后复跑得到相同计数。涉及历史迁移夹具使用当前运行时查询缺失的压缩表，以及夹具仍依赖旧版 schema 形状。合流时仍需执行完整发布门。当前记忆测试入口为上面的独立命令。
