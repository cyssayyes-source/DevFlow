# A2 项目规则与工作区快照

`ProjectRuleSource` 接收可信调用方提供的 Workspace ID、已注册根目录身份、路径授权检查和取消检查。给定工作区内的目标文件，它通过现有 Windows 文件句柄读取根目录到目标父目录的 `AGENTS.md`。调用方可传 `.` 只读取根规则。快照记录目标、Workspace 身份、格式版本，以及每条规则的路径、作用域、原文 SHA-256 和读取状态。仓库文本以原文数据交付。模型接线时须继续使用已有角色权限和工具授权。

当前范围支持最多 16 层目标路径、每文件 32 KiB 原始字节及每快照 64 KiB UTF-8 文本。遇到总量上限时优先保留更具体的规则，返回顺序仍从根到叶。缺失、拒绝、不可读和超预算均有独立状态。重复验证会重新检查授权和适用规则集合，规则新增、改写、删除或工作区更换都会使旧快照失效。

## 验证

- Windows 原生工作区、项目规则和现有索引共 40 项测试通过。六项项目规则测试覆盖祖先路径、字节上限、读取期间权限撤销、内容新增/改写/删除和根目录身份更换。现有索引回归含旧 hash、解析过程文件变化、跨作用域和不可用索引场景。strict mypy 通过。
- `app/api/handler.py` 固定语料只选三份祖先规则，返回 108 字节原文，排除 `app/other/AGENTS.md`。Windows 本地同一进程 30 次采样，捕获 wall time 中位数 4.857 ms，重新核验中位数 4.579 ms。CPU 时间低于该采样设置的稳定分辨率。测量范围为规则读取与核验，模型输入和任务效果待接线后评估。

## Actor 上下文接入

运行时使用同一 Run、执行 epoch、计划版本、步骤和输入水位中最近一次已采纳、已登记回放的 `native.read_file` 作为目标依据。配置含 `workspace_read` 时才读取该路径的规则。规则用现有受限原始产物和来源版本登记，作为 Actor 的完整可选单元参与模型容量选择。单元的规范 JSON 和说明总计最多 32 KiB。超限或缺少可读规则时沿用现有上下文。

选入后，发布和当前请求校验重新核对文件。规则变化导致当前来源校验拒绝，并保留原快照用于历史审计。规则包装在模型的引用数据消息中。它不会改动工具 schema、审批或工作区权限。

Windows DeepSeek 离线 SDK 场景验证一次原生读文件、五次模型请求和正式结果。只在读文件后的 Actor 请求中见到适用规则。兄弟目录规则未进入请求，工具列表保持一致，原工具调用与结果仍按 ID 配对。改写规则后，当前来源复核拒绝旧快照，历史来源校验仍可回读。既有 Builder、工作区和索引回归共 79 项通过。

## 工作区快照

以 `DEVFLOW_WORKSPACE_SNAPSHOT=1` 启动桌面或后端可在受控环境启用。Actor 采纳原生文件读取后，按目标扩展名查找对应生态的构建入口。只探测工作区根和至多两级最近父目录中的固定文件名，最多探测六个路径，每个文件读取上限为 16 KiB。没有读到构建入口时沿用项目规则和工具上下文。快照记录已注册 Workspace ID、根目录及身份、目标、语言提示、构建入口路径及 SHA-256、适用规则引用。模型投影使用工作区相对路径，保留构建入口大小与哈希，快照说明和 JSON 总计最多 8 KiB。

项目规则与快照共用一个可裁剪的 Actor 单元。原始产物记录具体版本并支持历史审计。当前请求重新读取适用入口及规则，文件变动或权限收回时拒绝旧来源。关闭开关时使用现有的项目规则产物，历史规则产物继续按原格式复核。

现有 Git 观察器要求受监管的执行预留，并在运行命令前遍历整棵工作区。当前 Actor 的读取授权范围排除 `.git`。快照报告 `git.status=unavailable`，仓库根、分支、detached 状态和脏状态均待接入有界且已授权的 Git 观测。这一限制也适用于无 Git 的工作区。

### 固定语料成本

目标为 `app/hello.py`，工作区根含 93 字节的 `AGENTS.md` 和 36 字节的 `pyproject.toml`。开启快照增加四次固定路径探测，其中一次读到入口。单次捕获读取的文件内容从 93 增至 129 字节，模型消息文本从 626 增至 1,151 字节。Windows 本地运行 30 次，捕获中位数从 5.263 ms 增至 12.835 ms，复核从 4.938 ms 增至 12.926 ms。CPU 计时粒度约 15.625 ms，无法可靠比较这组样本。数据覆盖来源捕获和复核，端到端构建耗时及在线模型任务收益待评测。

本轮 Windows 工作区测试 40 项通过，Builder、索引失效及快照选定回归 40 项通过，其中快照测试有 3 项重合。两项 Windows DeepSeek 离线 SDK 集成通过。包含快照的固定任务完成一次原生文件读取和五次模型请求，快照只出现在读取后的 Actor 请求中。构建入口和规则分别改写后，当前复核均拒绝旧来源，历史审计仍可回读。工作区快照四个生产 Python 文件通过 strict mypy，Electron TypeScript 检查通过。

## Skill 本地加载器

完成 S1 本地包加载模块。只有可信调用方显式构造 `LocalSkillLoader(source_id, root, root_identity)` 后才会读取指定 root，不发现默认目录，也不提供持久化登记或启停配置。发现仅检查 root 的直接子目录，限制 100 个包、10,000 个目录项和 5 秒；只读每个候选的 `SKILL.md`，文件上限 64 KiB、frontmatter 上限 8 KiB。

YAML 使用直接锁定的 PyYAML 6.0.4 SafeLoader，并拒绝重复键、alias、自定义 tag、过深结构和未知字段。含有 `allowed-tools`、`hooks`、`model` 或 `agents` 的定义显示为 unsupported，不产生行为。正文和资源只接受 UTF-8。正文读取须匹配发现时的 SHA-256。资源必须由调用方指定包内相对路径，单文件上限 1 MiB，每次返回最多 64 KiB，按行范围投影并记录原文件哈希和截断状态。读取均通过现有 Windows workspace handle adapter，并核验注册 root 身份。

当前模块没有接入 AgentSourceService、Run 目录、ToolGateway 或 ArtifactStore，因此它尚不支持模型搜索/读取 Skill、跨 step 来源撤销或桌面管理。S0 已确认没有可复用的 Skill root 配置入口；后续 S2 必须先提供显式受管来源和版本化只读工具，不应把这个模块视为已发布功能。Windows 本地加载器测试 5 项通过，严格类型检查通过；工作区快照回归 3 项通过。在线 Provider 收益和 Skills 闭环仍待验收。

### L0 元数据目录

目录投影最多返回 20 个可用条目，规范 JSON 的 UTF-8 元数据预算为 16 KiB。排序稳定，并允许把用户显式指定的 qualified skill ID 提前。省略数量和 root 扫描是否完整分别保留，因此无法看到完整目录时不会报告完整覆盖。元数据查询只匹配名称和描述，支持中文连续关键词，不读取正文或资源，最多返回 20 条并报告尚未返回的匹配项。

加载器与目录投影的 Windows/纯函数测试共 10 项通过。目录 DTO 与选择逻辑通过 strict mypy，技能模块和测试通过 compileall。L0 已进入本轮的 Run 级目录 Artifact 与 Context 投影，模型 search/read 工具和实际选择效果仍待实现与评测。

目录解析支持 qualified skill ID 的精确匹配。短名称只有在当前目录唯一时才解析，多个来源同名会返回 `SKILL_AMBIGUOUS`，未知引用返回 `SKILL_NOT_FOUND`。新增解析负例后，技能回归共 11 项通过，目录模块 strict mypy 仍通过。

### S2 来源快照准备

Run 目录 DTO 已扩展为最多 16 个显式来源的不可变快照集合。搜索合并来源结果时使用稳定排序并保留匹配数量与目录截断状态；读取必须使用 Run 快照中的 qualified ID 和定义哈希，再由可信调用方解析当前启用的来源。来源撤销、root 身份变化或正文哈希变化会拒绝读取。目录 ContextUnit 使用实际登记来源 ID，避免把模型可见的 skill ID 当作已登记 SourceVersion。

L0 预算按最终说明文本和规范 JSON 的完整 UTF-8 字节计算。新增覆盖多来源同名隔离、Run 创建后新增包不可见、停用和正文变更拒绝、上下文来源 ID 及哈希校验。Windows Skills 测试共 14 项通过，Skills 模块 strict mypy 通过。此 DTO 尚未持久化为 Run Artifact，也未接入工具账本或 AgentSourceService，不能据此宣称模型闭环已完成。

### 显式来源配置存储

新增业务 SQLite 迁移 `0055_skill_sources.sql` 和 `SkillSourceStore`。来源只在可信管理调用显式登记后存在；记录用户级或 Workspace 级 scope、root 定位、已验证的文件身份、启用状态及 CAS 配置版本。停用保留记录并递增版本。按 Workspace 查询时只返回启用的用户来源及该 Workspace 来源，不扫描目录。

SQLite 来源存储回归 3 项、Skills 回归 14 项通过，相关模块 strict mypy 通过。后续逐步接入设置/API、Run 目录 Artifact、工具账本和实时撤销。

来源配置增加了可信注册协调器 `SkillSourceRegistry`。注册时由现有 Windows 文件句柄适配器取得 root 身份；每次发现目录或解析读取 loader 前再次核对身份，替换后的目录会拒绝使用。注册本身不扫描包，目录只在显式 Run 准备调用 `discover_for` 时扫描。Windows 回归现为 17 项 Skills 测试和 3 项 SQLite 存储测试通过，strict mypy 通过。测试同时发现并修复了 frontmatter 对 CRLF 文件的误拒绝。

### 后端来源管理入口

桌面认证 API 新增 `skill-sources.v1` 能力，仅 Agent 运行时装配时发布。受控 POST 可登记由可信注册器核验身份的用户级或 Workspace 级 root，也可按期望配置版本启停；GET 只返回已启用来源的 ID、scope、显示名和版本，不返回绝对路径。后端不会自行选择默认 Skill root。API 回归 2 项及现有 HTTP server 回归 11 项通过，Active Desktop 启动回归 4 项通过。桌面 renderer/main 的目录选择 UI 和只允许主进程提交的 IPC 客户端尚未实现，因此此管理入口当前只有后端调用能力。

### 主进程目录选择与 IPC

Electron 主进程使用独立的一次性目录选择 broker。renderer 只能触发系统目录选择并得到选择票据与目录名称；登记时主进程消费票据，再通过携带桌面认证凭据的固定路径 transport 调用后端。路径不会经过 preload 返回值，也不会出现在来源列表响应。source ID、scope 和 CAS 版本在 IPC 边界做精确字段与格式校验，renderer 生命周期切换会撤销未消费票据并取消在途请求。设置面板和 Run Artifact/SourceGuard 已开始接入，search/read 模型工具仍未接入。

### Skill 来源设置面板与用户级空工作区

Settings 已加入来源登记和启停列表，目录选择保持在主进程并通过一次性选择票据提交。来源启停使用 CAS 版本，列表可显示停用来源以便重新启用。设置支持没有任何 Workspace 时仍列出和登记用户级来源；查询不需要伪造 Workspace ID，后端只返回用户级记录。已有工作区时仍按 Workspace 合并展示用户级与对应工作区级来源。Renderer 请求、主进程校验和 API 均允许明确的 user-only 列表请求。

验证包括 `tests.api.test_skill_sources`、SQLite source store 与 Skills 加载器/目录/注册器回归，共 23 项 unittest 通过；Electron 构建、renderer `tsc -b`、Skill 来源 IPC 测试及 HTTP 固定路由定向测试通过。全量 `desktop/tests/backend-http.test.mjs` 另有既存序列化状态断言失败，错误为 `observationProtocol` 被枚举，该断言不在本次来源管理改动范围内。

### Run 级 Skill 目录快照与 L0 接入

新增 `0056_run_skill_catalogs.sql`，每个 Run 只绑定一个受限原始 Artifact。目录在该 Run 首次准备模型上下文时由当前工作区可用的显式来源发现并冻结，后续 step 复用同一目录。每个 root 快照记录文件身份、配置版本、scope 和 descriptor metadata。Run 目录最多 16 个来源，Artifact 最大 1 MB；超限时明确拒绝快照。L0 列表最多 20 项且 UTF-8 Prompt 上限 16 KiB。无可用 Skill 时不注入额外目录消息。

L0 来源 ID 使用 Run Artifact ID，进入现有 `SourceVersion`、`SourceGuard` 与重放登记。当前校验重新检查登记是否仍启用、CAS 配置版本、scope、Workspace 绑定和 root 文件身份；停用、重新登记或 root 更换会使该 Run 的旧目录来源失效。正文内容 hash 仍由下一阶段的只读 Skill 工具在实际读取时核验。

Run DTO 规范序列化、拒绝非规范/损坏输入、多来源限定 ID 与 16 KiB 列表预算测试加入 Skills 回归。SQLite 全迁移及来源管理回归 29 项通过，Skills、来源 API 与加载器回归 23 项通过，Skills 包 strict mypy 通过。离线逻辑 Agent 的两项完整读文件、模型续接与正式结果测试通过，确认空目录可冻结且不改变既有工具回路。

### S2 固定版本 Skill 工具接入进行中

新增固定版本 `search_skills` 与 `read_skill` 目录定义，初始可用状态保持 disabled，并作为 `NativeAgentCatalog` 的正式工具发布。组合 Agent catalog 使用工具版本 2，避免与独立 Skill 组件版本 1 冲突。Observation Gateway 为不访问 Workspace 文件的观察器提供无路径 scope；Execution Owner 在可信装配时将 Skill 工具绑定到原始 `AgentSourceService`，搜索和正文/资源读取都只使用该 Run 冻结目录。读取前重新验证来源配置、root 身份和正文定义哈希。

已通过 `tests.runtime.test_native_agent_catalog.NativeAgentCatalogTests.test_every_definition_reference_is_republished_and_old_facts_are_preserved` 与 Skills 目录/加载器/注册器/工具观察器 23 项 unittest，以及相关文件 compileall。观察器测试使用 rooted Windows 文件句柄验证了搜索只返回 metadata、正文与指定资源读取、行窗口、来源停用拒绝及正文变更拒绝。新增 Windows 逻辑 Agent 集成测试已分别跑通 `search_skills` 和 `read_skill` 的真实模型工具调用、Tool Gateway 结果账本、正式结果和下一次模型请求续接。续接断言还在校正结果历史 envelope 的嵌套结构，尚未重新通过最终回归。定向 mypy 检查未报告本次 Skill 工具接入文件错误，但被 `workspace_protection.py` 既有 7 项错误阻断全量通过。仍未覆盖已发布决策期间的来源 CAS/root 身份变化拒绝。当前工具闭环接入尚未宣称完成，S2 还需完成续接断言和配置变化期间的决策拒绝测试。
