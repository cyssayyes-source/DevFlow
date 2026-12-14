# DevFlow Skill 系统接入设计与实施方案

状态：部分实现。S1 本地包加载器已实现为独立模块，尚未注册 Skill root、接入模型目录或工具调用，也不是已发布功能。本文余下内容继续作为接入规范。依据[上下文工程规格](context-engineering-implementation.md)、[记忆管理规格](memory-management-implementation.md)、[工具框架](../design/13-tool-harness.md)及当前 Registry/Executor 实现制定；保留现有 LangGraph 编排与工具授权边界。

## 1. 目标与非目标

Skill 是可复用的工作方法包：用名称和描述帮助模型发现适用方法，用 `SKILL.md` 说明步骤，用参考资料和可选脚本承载细节。目标用例是“按项目约定诊断失败测试、实现小修改、验证并解释结果”，不是为每个任务增加一个固定的规划/审批流程。

用户输入后，运行时组装必要上下文并交给模型；模型可以直接答复、调用普通工具，或先读取相关 Skill。用户显式指定 Skill 时优先解析该引用。没有匹配项、没有启用 Skill 或只是普通问答，不额外调用一个模型做分类，也不要求加载 Skill。

首版不做插件市场、远程自动安装、热更新工具目录、Skill 依赖包解析、任意 Python import、Skill 自带子 Agent、自动启动 MCP 或 Hook、自动把 Memory 转为可执行 Skill。Skill 不引入新的调度服务、数据库、Agent 框架或独立状态机。

## 2. 现状与复用点

S1 已新增 `backend/src/devflow/skills/models.py` 和 `loader.py`，使用直接依赖 PyYAML 6.0.4。加载器只接受调用方提供的 source ID、root 与注册 root identity。root 配置持久化、发现结果登记、Agent 及桌面接入仍未实现。以下现有能力继续作为后续接线入口。

| 入口 | 复用方式 |
| --- | --- |
| `tools/registry.py` | 管理工具不可变定义、固定目录和 availability；只注册读取 Skill 的工具，不为每个 Skill 注册一个执行工具 |
| `tools/executor.py` | 分派具有有效 reservation 的读取操作；不直接执行 Skill 声明的脚本 |
| `runtime/tools.py`、`runtime/native_agent_catalog.py` | 接入工具身份、权限、调用账本及版本化目录，不另开调用通道 |
| `context/builder.py`、`builder_v2.py`、`runtime/ports/context.py` | 消费 Skill 元数据/正文的有界投影，沿用 ContextUnit、SourceVersion、SourceGuard 和输入计量 |
| `runtime/agent_sources.py` | 集成经授权读取的来源；先核查 active profile 的实际调用链，不在 Builder 里扫描磁盘 |
| `infrastructure/artifacts/`、`infrastructure/workspace/` | 保留读取字节、来源 hash 和安全文件访问；包外路径不能绕过既有文件边界 |
| `bootstrap.py`、桌面 `main/preload/shared` | 由单一集成写者装配服务、暴露有界管理接口；renderer 不直接访问磁盘 |

新增模块建议为 `backend/src/devflow/skills/`，先只放 `models.py`、`loader.py`、`catalog.py`：分别负责不可变值类型、格式/资源读取、目录发现与查找。需要 Gateway handler 时在 `tools/` 增加薄适配器。名称是建议，不要求创建空层或每个文件对应一个 Manager/Repository。

## 3. 与其他机制的关系

| 机制 | 职责 | 对 Skill 的约束 |
| --- | --- | --- |
| 系统策略/当前用户要求 | 决定本次任务边界 | Skill 不得覆盖它们或授予权限 |
| AGENTS.md | 适用路径的项目规则 | 不由 Skill 静默替换；冲突影响任务时澄清 |
| Skill | 可按需采用的方法、资料和模板 | 不是当前任务事实、执行结果或必经流程 |
| Tool Registry/Gateway | 可调用动作、版本、权限与副作用 | Skill 只能建议调用已有、已曝光的工具 |
| Context | 选择、预算、序列化和来源有效性 | 决定具体加载内容，Skill 不返回预拼好的 system prompt |
| Memory | 历史偏好、项目约定与经验 | 可以提示相关方法，不能自动安装/启用 Skill |
| LangGraph | 执行顺序、角色、暂停与恢复 | 仍由 DevFlow 定义，Skill Markdown 不能变成可执行图配置 |

Skill 正文是来源明确、权限不变的方法材料。登记的用户方法可指导任务步骤，但不因为进入 Context 就提升为系统权限。仓库包和外部资料可能包含提示注入，保持原有信任边界。

## 4. 包格式与加载规则

建议采用常见的 `SKILL.md + YAML frontmatter` 文件布局，首版只承诺本文列出的子集，不声称兼容所有外部 Agent 的扩展字段。

```text
fix-tests/
|-- SKILL.md
|-- references/
|   `-- test-conventions.md
|-- assets/
|   `-- report-template.md
`-- scripts/
    `-- inspect_tests.py
```

```markdown
---
name: fix-tests
description: 定位并修复已有测试失败，保留用户改动并验证受影响用例。
---

# 修复测试

1. 读取项目规则，确认失败命令和工作区已有改动。
2. 定位失败原因；需要项目约定时读取 references/test-conventions.md。
3. 做满足要求的最小修改，通过已有工具运行相关验证。
4. 按 assets/report-template.md 整理结果，区分已验证和未验证内容。
```

解析要求：

- `name`、`description` 为必填字符串；name 使用 1-64 字符的小写 ASCII 字母、数字及中划线，不能首尾中划线。用户可见标题可先直接用 name，描述允许中文。
- `description` 最多 1024 字符，正文按 UTF-8 字节限制。相同源中重名不静默覆盖；拒绝冲突条目并显示具体诊断。
- 使用成熟 YAML 安全解析器，不用正则手写 YAML。当前项目没有声明直接 YAML 依赖；实施时显式固定兼容版本并更新锁文件，禁止依赖某个 SDK 的间接安装。拒绝重复 key、自定义 tag、别名/递归结构和无界嵌套。
- `license`、`compatibility`、简单 metadata 可作有界描述读取。`allowed-tools`、`model`、`hooks`、`agents` 等外部执行扩展不产生行为；目录标注不支持，依赖这些扩展才能工作的包标为不可用，不能假装完整兼容。
- Markdown 不运行 HTML/JavaScript，也不展开环境变量、模板表达式、shell substitution 或远程 include。引用的链接只作为文本，加载正文不联网。
- 读取 references/assets/scripts 均显式按需，不递归加载全部引用。脚本读取只返回文本，不运行脚本或安装依赖。

建议首版硬上限：每个登记 root 最多 100 个包；只扫描 root 的直接子目录中的 `SKILL.md`；单个 SKILL.md 不超过 64 KiB，frontmatter 不超过 8 KiB；每次资源读取不超过 64 KiB，文本资源最多 1 MiB，超出时要求拆分资料。首版只读取 UTF-8 文本，图片/PDF/二进制素材标记为不支持；后续复用媒体工具单独接入。所有限额进入版本化配置并记录截断/拒绝原因，不将缺失内容当成功读取。

## 5. 来源、发现与启停

首版支持两类显式登记的来源：

1. 用户配置选中的本机 Skill root；可推荐应用用户配置目录下的 `skills/`，但只有用户确认并登记后扫描。不得默认扫描 Codex/Claude 等其他产品的私有目录。
2. 真实 Workspace 内的 `.devflow/skills/`；只有用户对该 Workspace 启用后发现。不会因克隆仓库就自动信任、执行其中内容。

设置页选择目录只表示授权对该 root 进行受限 Skill 元数据/资源读取，不授予通用文件读取、写入或进程执行。发现目录必须有显式范围、大小和时间上限；不扫描整个 home、磁盘或仓库。

`source_id` 是受控 root 配置的稳定身份，`skill_id = source_id + name`（逻辑组合，不暴露本机路径给模型）。不同来源同名显示 qualified name；显式短名称有歧义则要求用户选具体项，自动匹配保留来源标签，不按扫描顺序覆盖。

root 配置与启用/禁用设置只有一份权威记录，复用当前后端配置生命周期；实施 S0 核实其存储入口。若必须新增持久记录，只在业务 SQLite 中记录 source_id、root 受管定位、scope、enabled、配置版本；不得建 Skill 专用数据库。目录和解析缓存是可删除重建的派生物，包文本仍以本机文件为源，已执行调用的读取原件由 ArtifactStore 固定。

刷新是显式操作或创建新 Run 时的有界检查，不每个模型 step 重扫目录，不常驻文件 watcher。无 Skill 时返回空目录，不影响普通 Agent。坏包单独隔离；不让一个 frontmatter 错误阻断后端启动。

## 6. 渐进加载与模型决策

```mermaid
flowchart TD
    U[用户任务] --> P[运行时准备已授权来源]
    CAT[Skill 短目录快照] --> P
    P --> C[Context Builder 选择与计量]
    C --> M[原有模型调用]
    M --> A[直接答复]
    M --> T[普通工具提案]
    M --> R[读取 Skill 的工具提案]
    R --> G[既有 ToolGateway / Executor]
    G --> S[受限 Skill Loader]
    S --> O[有界正文 / 资源 / Artifact 引用]
    O --> C
    T --> G
```

三个披露层次：

- **L0 目录**：`skill_id/name/description/source_kind/definition_hash`，只纳入当前 scope 中启用且可用的条目。元数据也属于不可信来源并计入 Context 预算。默认最多展示 20 项、总 UTF-8 不超过 16 KiB，并标明 coverage；精确点名优先，其余用稳定词法排序。此数字是可调初值，无模型选择调用和向量检索。
- **L1 正文**：模型请求具体 `skill_id + expected_definition_hash` 后，读取完整有界 SKILL.md，返回 provenance、内容 hash、资源相对根标识、大小和兼容性信息。不得加载无关包。
- **L2 资源**：模型按具体相对路径和范围请求已加载包的参考资料/模板/脚本文本；结果按本次实际字节冻结。只能在该包根内读取，不跟随外链或自动再读取资源中的链接。

目录超出 L0 覆盖时，使用同一工具集里的有界 `search_skills` 查询补足，不静默断言“没有 Skill”。查询只做精确名称/描述关键词匹配；中文用固定测试集验证，不能假设英文分词即可满足中文任务。

用户显式指定 Skill 时，运行时可以在首次模型调用前经受控读取用例固定正文，计入相同上下文预算；这个读取是可记录、有授权的独立准备操作，不隐藏在纯 Builder 中。加载不额外弹一次“允许使用 Skill”确认；其后的写文件、运行命令仍按实际操作审批。

现有 role profile 可能只向 actor 暴露工具：首版保持这一边界，自动 `search_skills/read_skill` 仅在允许工具调用的现有节点使用。planner 可看到短目录/用户显式已加载内容，但不为它新增独立执行通道或强制调用 actor。需要 planner 自主读取时另评估角色工具协议；不能把它作为首版接入前提。

## 7. 窄接口和执行边界

以下为拟定接口语义，不是已发布 schema。优先使用普通 Python immutable DTO，生成公共机器契约时由单一集成写者定稿。

| 接口 | 输入 | 输出/边界 |
| --- | --- | --- |
| `discover_skills`（管理用例） | 已登记 source_id、配置版本、刷新限额 | 有界 catalog/包诊断；模型不能传任意 root |
| `search_skills`（只读工具） | query、受限 limit | 当前 Run 目录内匹配 metadata、覆盖信息；不加入新包、不加载全文 |
| `read_skill`（只读工具） | skill_id、expected_definition_hash；可选 resource_path、start_line、line_count | 正文或资源文本、实际 hash、范围、truncated、artifact ref；无脚本执行 |
| `set_skill_enabled`（管理用例） | 真实 scope、skill_id/source_id、expected_config_version、enabled | CAS 更新及明确失败；模型工具不可调用 |

`SkillDescriptor` 至少含 source/skill 身份、scope、name、description、definition_hash、compatibility status；`LoadedSkillSource` 再含内容 ArtifactRef/hash、资源相对路径（正文为空）、实际字节/范围及 SourceVersion 的映射。availability 是当前配置，catalog snapshot 是 Run 可见范围，两者不各存一套可写业务状态。

`read_skill` 是扩展现有能力目录的受限读取工具。注册新 ToolRef/schema/version、模型名称映射、预留/账本和消费回路，复用 ToolExecutor。现有通用 read_file 通常绑定 Workspace，不能用它直接读取用户级包的绝对路径；新 Loader 只接受已登记 source_id 派生的路径，不授予任意包外读取能力。

如 Skill 指示运行 `scripts/inspect_tests.py`：首版只允许阅读其内容。后续执行需经现有进程工具对允许的 cwd/argv/脚本路径执行独立授权；不能绕过工作区路径限制、自动复制到工作区、`import` 到后端进程或为了 Skill 扩大 allowed roots。用户级脚本与现有执行边界不兼容时明确返回不可执行，保留手动/普通工具完成任务的路线。

## 8. 快照、缓存、变化与恢复

1. 新 Run 固定已启用、适用 scope 的目录和 metadata/hash；目录持久引用复用现有受管 Artifact/来源机制。刷新或启用新包仅进入后续 Run，旧 model step 的目录不能热替换。
2. 初次读取正文必须匹配目录内 definition_hash，否则返回 `SKILL_CHANGED`，不把新正文塞入旧请求。资源按需读取才取得自己的 content hash，不为冻结包去预读所有文件。
3. 正文/资源读取结果作为普通已完成工具结果保留不可变原件，网络 attempt 重试和恢复复用原输入。原件说明“当时读到了什么”，不授权继续使用已撤销/变更的方法。
4. 后续新 step 使用已加载来源时，核对 scope、启用状态与已加载文件 hash；检查限于所选包/资源，避免全目录扫描。发生变更或禁用时，按已有 SourceGuard 失效路径拒绝旧依据，下一合法 step 省略它或明确要求新 Run 重新加载。已开始副作用沿账本收尾，不重做操作。
5. 缓存键至少含 source_id、规范相对路径、content hash、解析策略版本。修改时间只能辅助发现变化，不独自证明相同内容。重复正文在 Context 中只计入一次，工具消息配对仍完整保留。
6. L0 的稳定排序/规范序列化有助于 Prompt 前缀稳定；动态时间、召回计数、诊断不可插入前缀。缓存命中仅报告 Provider 实测字段，不能承诺仅靠 Skill 排序就提高命中率。

## 9. 文件安全、错误与诊断

所有读取使用真实 root 身份和安全文件 API 核实，限制普通文件及规范相对路径。拒绝 `..`、绝对路径、盘符/UNC、Windows ADS、包外 symlink/junction/reparse point，处理检查与打开之间的替换竞态；单纯 `startsWith(root)` 或先 resolve 后不验证打开对象不合格。若现有适配器不支持包 root 的同等安全保证，先补适配器能力再启用，不用字符串检查替代。

| 拟定错误 | 行为 |
| --- | --- |
| `SKILL_NOT_FOUND` / `SKILL_AMBIGUOUS` | 明确不存在或名称歧义；显式指定不能静默换成同名包 |
| `SKILL_INVALID` / `SKILL_UNSUPPORTED` | 单包隔离，设置页给出安全的字段/兼容性诊断 |
| `SKILL_DISABLED` / `SKILL_OUT_OF_SCOPE` | 不读取内容、不返回包外信息；新预留禁止使用 |
| `SKILL_CHANGED` | 不接受新字节替换旧快照，原请求不盲重试 |
| `SKILL_PATH_DENIED` / `SKILL_LIMIT_EXCEEDED` | 拒绝越界/超限，不标成空内容读取成功 |

只记录 source/skill ID、hash、读取范围、耗时、bytes、选择原因及错误码；不默认导出完整正文、路径、脚本、用户数据到 Langfuse。Skill 不能读取凭据库；敏感资源按已有读取/外传策略处理，不能因为位于包内就自动全部发模型。

## 10. 桌面接入

复用设置页增加一个简洁 Skill 列表：来源、名称、描述、可用/无效状态、启停开关、刷新与本机目录选择。启停配置必须走 main/preload/API 的版本化受限接口；renderer 不接触任意路径读 API。

主会话继续显示用户对话和正式结果。读取 Skill 可作为折叠过程的一项真实活动；右侧 Context/执行详情显示实际加载的 Skill、来源、hash 和省略原因。审批与问题继续出现在输入框上方，不新增 Windows 原生确认弹窗；选择目录使用既有系统文件夹选择能力。

首版可支持用户在请求中按 qualified name 指定 Skill；暂不新造斜杠命令解析器或可编辑历史来源选择器。启用 Skill 是能力配置，选择哪些历史进入上下文仍由 Agent 内部负责。

## 11. 分批实施与并行归属

Skill 属于上下文 A2 的子工作包，不归跨 Run Memory B 所有。保持两个工作会话：A 实施 Skill/Context，B 继续 Memory；不要把 Skill 再建成一个与 A 同时编辑 Builder 的第三写者。A 内部按以下次序做，每个包独立提交证据。

| 包 | 交付 | 依赖与验收门 |
| --- | --- | --- |
| S0 定位与契约 | 复核 active profile、来源读取路径、root 配置存储、metadata 预算；明确 DTO、工具权限、精确文件所有权 | 消费 Context A1 的稳定来源接口；记录当前 SHA 和脏文件；不要求 Memory 已实现 |
| S1 本地包加载 | safe YAML parser、有界发现、冲突解析、受限资源读取、内容 hash、诊断 | 临时目录与真实 Windows 文件边界测试；无模型/进程执行；作为模块通过，不宣称产品已接通 |
| S2 Agent 闭环 | 版本化 search/read 工具、Run 目录快照、Artifact/SourceGuard、L0/L1/L2 Context 消费 | 同一构建跑模型请求 -> 读取 -> 续接 -> 正式答复；普通问答无额外模型分类调用；坏/变更包可恢复或明确停止 |
| S3 桌面与发布 | 设置目录/启停/刷新、右侧真实加载详情、重启与撤销体验、文档与打包资源 | Electron IPC 与桌面场景、旧数据升级、干净构建、两个 Provider 的工具协议回归 |

`skills/` 和 `tests/skills/`（拟新增）由 A 独占；Context Builder 仍由 A。共享 `bootstrap.py`、catalog publication、contracts/generated 文件、依赖锁和公共 UI，由 A 在约定合流时段串行修改，B 此时仅提供接口结果；这里的集成写者是 A 的合流职责，不额外要求第三个会话。工具当前版本/目录不可原地改定义，同旧配置不兼容时用现有版本发布流程处理。

S2 不要求自动记忆召回、复杂 compaction、新 planner 或 Skill-to-Memory 同步。记忆和 Skill 联动只留“经人工审核的经验可成为 Skill 提案”未来入口，不纳入本批任务。

## 12. 验收矩阵

| ID | 场景 | 必须观察到的结果 |
| --- | --- | --- |
| SK-01 | 未配置 root，问“你是什么模型” | 原有直接回答路径可用；零 Skill 读取、零额外分类模型请求 |
| SK-02 | 一个标准包与一个坏 YAML 包 | 标准包可发现，坏包单独诊断；应用仍可启动 |
| SK-03 | 目录有 30 个包 | L0 有界且标 coverage；search 能找到未显示项，不预载 30 份正文 |
| SK-04 | 显式选择 qualified Skill | 首次模型输入含该有界正文与 provenance；同名包不替换 |
| SK-05 | 模型自主选择相关 Skill | 经固定 ToolRef/Gateway 读取，完整工具结果续接；无隐藏 SDK 请求 |
| SK-06 | 按需 references/scripts | 只返回被请求文本；引用不会自动递归读取或执行 |
| SK-07 | 包尝试声明 allowed-tools/hooks | 无提权/启动/执行；不支持扩展有明确兼容性状态 |
| SK-08 | 包外路径、junction/ADS 与替换竞态 | 实际读取被拒绝，包外字节不进入 Artifact/Prompt |
| SK-09 | 目录冻结后正文被修改 | hash 不符明确失败，不热替换输入；旧 attempt 重试仍沿用原输入 |
| SK-10 | 加载后禁用/撤销，重启恢复 | 新使用被阻断；保留历史证据；不重放已发生副作用 |
| SK-11 | Prompt injection 或缺失工具 | Skill 不覆盖审批/用户目标；不能注册或调用未曝光工具 |
| SK-12 | 大文件、非 UTF-8、二进制与资源缺失 | 有界拒绝/标不可用，不用空文本伪装成功 |
| SK-13 | 开/关 Skill 的同任务对照 | 模型、Workspace、工具权限相同；报告成功/约束保持、token、请求/工具数、build 与 load 耗时 |
| SK-14 | 桌面加载/停用/刷新 | 对话不堆内部字段；右侧显示真实来源；刷新不改变既有 Run 的目录 |

S2/S3 至少使用“普通问答”“修复失败测试并遵循项目方法”“恶意 Skill 请求越权执行”三个固定用例。OpenAI/DeepSeek 分别核对工具曝光、读取结果配对和正式终态；受控传输回归与真实 Provider 测试分开报告，未执行的收费验证标为未测，不用组件通过替代发布。

放行看实际任务结果和额外开销，不以 Skill 数量或模块数量计进度。无匹配/关闭时不增加模型调用或目录扫描；有匹配时确认省去的重复探索是否覆盖读取成本。首个样例用临时 fixture，不预装大量通用 Skill。默认包与自动建议启用策略由上述评测决定。

## 13. 交付清单

每包提供：实际 SHA/变更文件、格式子集和限额、root 与 scope 策略、tool/schema/catalog 版本、迁移和锁文件变更（如有）、对应 SK 用例结果、单包失败行为、性能对比、旧 Run/重启兼容、未完成 Provider/桌面验证。README 只有在实际实现和验收后才把本功能从“接入设计”改为“可用能力”。
