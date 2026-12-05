# 通用工具框架与十二项原生工具

版本：设计草案 v1。日期：2026-12-05。状态：工具框架、扩展目录与接口类型设计；尚未实现 Registry、Executor、MCP Client 或十二项工具执行。

本文拥有工具注册与发现、schema 分派、扩展适配、Hooks 和工具追踪的规则。[04](04-tool-file-protocol.md) 继续拥有文件操作、journal 与验证证据，[06](06-sandbox-security.md#permission-presets) 拥有三档权限，[02](02-runtime-state.md#execution-admission) 拥有启动准入和恢复。下列类型不是对已冻结 v1/v2 机器契约的修改。

## 1. 交付重点与边界

目标是新增工具只需新增定义、处理器、schema 与适用的能力/恢复 profile，再通过验收注册；Agent 核心不增加按工具名称判断的分支。新能力涉及新的权限或恢复语义时，仍须扩展相应策略及验证器，不能以“插件化”为由默认授权。

十二项是目标能力目录，不是一次发布必须全部启用的清单。当前仓库已发布六个工具的离线契约，尚无真实执行器；它们与本目录的名称映射见第 4 节。首个可运行交付优先完成统一链路，再逐项接入工具。

```mermaid
flowchart TD
    MODEL[ModelGateway 固定工具暴露快照] --> PLAN[模型输出解析为 PlannedCall]
    PLAN --> GW[ToolGateway]
    REG[Tool Registry / 不可变定义与目录] --> MODEL
    REG --> GW
    GW --> VALID[Schema 校验 / 参数规范化 / 路径与前提核实]
    VALID --> HOOK[受信 before_call / 仅可否决]
    HOOK --> POLICY[现有权限策略与审批用例]
    POLICY --> ADMIT[RunManager.begin_tool]
    ADMIT --> EXEC[Tool Executor / 处理器分派]
    EXEC --> NATIVE[原生适配器]
    EXEC --> MCP[MCP Client Adapter]
    NATIVE --> SAVE[校验结果 / 保存证据 / 提交账本]
    MCP --> SAVE
    SAVE --> AFTER[受信 after_call / 观察投影]
    SAVE --> TRACE[本地审计事件 / 可选脱敏导出]
```

图只展示放行路径；拒绝、等待、过时和 unknown 仍走 [ToolCycleGraph](12-graph-state-typeddict.md#tool-permission-flow) 原分支。MCP 不另开审批通道；Hook 也不能自行调用执行器。

## 2. 各组件的职责

| 组件 | 负责 | 边界 |
| --- | --- | --- |
| Tool Registry | 注册、查找、命名空间、版本、schema/profile、目录快照、启停与撤销事实 | 不批准调用；不加载仓库提供的 Python 模块或任意入口 |
| Schema Catalog | 离线校验 schema、参数和结果；约束引用、大小、复杂度及供应商投影 | 不联网解析 `$ref`，不把合法 JSON 当作获准执行 |
| ToolGateway | 固定调用、规范化、策略/审批、Hooks 编排、账本和结果提交 | 使用现有 RunManager 事务；不实现文件/进程平台细节 |
| Tool Executor | 按不可变工具身份选择处理器、超时/取消协作、异常归类、结果封装 | 仅接受匹配的启动预留；无业务数据库写权限，不决定 Run 成败 |
| Permission Manager | 现有 runtime 权限策略、ApprovalService 和 begin_tool 的协作职责 | 不新增第二个授权服务或另一套 Run 状态机；本机工作区校验不等于 OS 隔离 |
| MCP Client Adapter | 协商、分页发现、调用、传输取消和远端证据映射 | 使用官方 Python MCP SDK；服务端提示不具有授权效力 |
| Tool Hooks | 受信执行前检查和执行后观察、内建结果投影 | 不能提权、变更已绑定参数、复写证据或绕过必需校验 |
| Tool Tracing | 关联调用阶段、耗时、错误及脱敏参数/结果投影 | 调用账本才是恢复事实；远端观测不可用不阻断收尾 |

沿用模块化单体：定义/规范化器/处理器在 `tools`，执行用例和 Hook 编排在 `runtime`，MCP/观测供应商适配在 `integrations`，进程监管在 execution adapters。由 bootstrap 注入接口，不建工具微服务、通用插件沙箱或与现有 Executor 并行的执行入口。

## 3. 注册、Schema 与模型工具暴露

<a id="registry"></a>

### 3.1 不可变定义和可变可用性

工具身份为 `ToolRef(tool_id, version, definition_digest, definition_ref)`。`tool_id` 由受信注册用例分配；原生与不同 MCP server 使用独立命名空间，不将远端名字直接作为本地唯一键。定义正文包含自身 tool_id/version、来源、用途、输入/输出 schema、能力、权限/效果 profile、恢复类别/验证器、执行模式、取消方式和限额。

先对定义正文规范序列化、保存不可变 artifact，再建立 ToolRef；正文不包含自身 definition_ref/digest，避免循环 hash。schema、说明、处理器实现及安全 profile 的改变都需要新版本/摘要。相同身份与相同摘要幂等注册；同一 tool_id/version 对应不同摘要时拒绝，不能原地替换。旧定义保留用于历史核实；旧实现不可用时不借用新实现执行旧调用。

注册先处于待验证状态；schema、能力、处理器、恢复证据和信任来源通过后才能启用。MCP 发现结果默认未启用，模型和仓库都不能注册/启用工具。管理命令需要后端鉴权、配置版本 CAS 与审计；无效注册不产生半份可见定义。

启用、停用、撤销与不可用由独立 `ToolAvailability` 记录版本和原因，不修改定义。创建 Run 时固定 `ToolCatalogSnapshot`，清单含获准的 ToolRef、schema/profile 版本和限额；该目录参与执行策略摘要。目录只允许该 Run 使用已选工具，不是批准所有调用。

管理端停用/撤销即时阻断后续预留，即使工具仍在旧目录中。已预留调用按 02 的在途协议处置，不推断“停用即撤销副作用”。新发现/启用版本只进入后续 Run；当前 Run 不热替换工具、扩大目录或重置权限。刷新目录需要新 Run，旧模型 step/批准不能绑定新定义。

### 3.2 Schema 校验与限额

采用现有 JSON Schema Draft 2020-12 与离线解析方式。原生工具参数默认闭合对象、显式必填、明确边界；JSON 禁止重复键、非有限数等不稳定输入。schema 本身先经元 schema 和支持子集检查，再编译并按内容 hash 缓存。

所有工具至少限制参数字节、schema 大小/深度/节点数、字符串和集合长度、结果与 artifact 字节、条目数、执行及解析时间。禁止外部引用、任意代码验证器和远端 schema 拉取。复杂正则/引用不得在控制事件循环无限计算；不支持的 schema 明确拒绝接入，不删除约束后假装兼容。MCP 接入只允许已验证的 schema 子集和明确上限，不能因为来源为 MCP 就接受无界结构。

输入先按原 schema 校验，再按工具的版本化规范化器处理，处理后重新校验，固定参数 hash。路径、身份、文件前提和能力由可信适配器核实；字符串清洗不是安全边界。预检读取也须有对应读取权限，不在待审批前偷偷读取/保存敏感内容。规范化、前置 Hook 和执行器不能在批准后换参数。

工具结果同时核对通用封装、工具专用 schema、call/ToolRef、原参数和必要执行证据。结果错误发生在可能副作用之后时保存原始证据并按 unknown/恢复处置，不能简单包装成“参数错误，可重试”。截断/投影与原件使用不同引用；限额超过且无法保全必要证据时停止后续操作。

### 3.3 模型看到的是固定子集

Context Builder 按角色、Run 目录、供应商 profile、可用能力和输入 token 预算生成 `ModelToolExposure`，固定 provider_name -> ToolRef 映射与供应商 schema 投影。首版仅 actor 暴露执行工具，其他角色 entries 为空；所有角色请求仍绑定同一目录与其实际 exposure 引用。

provider_name 是符合当前供应商约束的短 ASCII 标识，不是业务身份；映射必须无碰撞，和模型输入一起保存/hash。原定义是后端校验依据，供应商 schema 只是经过兼容检查的投影；无法无损表达所需约束时不暴露该工具，不能让投影扩大参数范围。

模型只返回本次暴露的名字和参数。解析器使用**该 model_step 固定映射**解析 ToolRef，经 Registry 验证后才产生 PlannedCall；拒绝未知名字、自报版本/digest、跨 server 冒名及未暴露工具。不要按当前最新目录重新解析旧模型响应。暴露定义也计入上下文容量，避免把所有 MCP 工具都塞进每个 prompt。

## 4. 十二项原生工具的目标契约

<a id="native-catalog"></a>

以下为字段与行为设计，不是已发布 schema；默认路径都相对于该 Run 的真实 execution workspace。列表/检索结果有界并带覆盖范围，读结果绑定原字节 hash。读取通常为 read_only，写入为 verifiable_write，Shell/终止进程为 non_replayable；权限始终按具体操作分类，不能从恢复类别直接推断。

| 工具 | 必需输入/选项 | 输出与关键约束 | 与当前六工具关系 |
| --- | --- | --- | --- |
| read_file | path、start_line、line_count、可选 expected_hash | 原始字节 hash、实际行范围、编码与截断信息；未知编码拒绝 | 已有 v1 范围读取契约可复用，不原地新增字段 |
| write_file | path、content、create/replace、存在前提、expected_before_hash、编码/换行策略 | 变更集、before/after hash、写后核实；create 必须不存在，replace 必须匹配当前字节 | 新工具名；复用 apply_patch 的变更用例和 WorkspaceAdapter，不使用无前提覆盖 |
| edit_file | path、old_text、new_text、expected_hash、expected_matches | 单文件变更集及匹配证据；默认要求唯一匹配，零次/歧义拒绝，不做模糊替换 | 新工具；精确替换生成固定写后字节，再复用同一 journal |
| list_directory | path、max_depth、max_entries、可选 cursor | 有界树/条目、目录范围和不完整原因；不跟随越界链接 | 对应 list_files；新名称发布新定义，不静默重命名旧记录 |
| glob_search | scope、patterns、max_results、可选 cursor | 匹配相对路径；固定 glob 语法、大小写/忽略规则，限制递归/模式长度 | 新工具，不把 pattern 交给 Shell 展开 |
| grep_search | scope、pattern、literal/regex、case_sensitive、context_lines、max_matches | 路径、行号、有界片段及文件 hash；固定 rg argv，`--` 隔离模式/路径 | search_text v1 仍仅字面检索；正则需要新工具定义 |
| semantic_search | query、scope、top_k、可选 index_revision | 定位片段、分数、文件 hash、索引/嵌入 profile 与覆盖；当前文件再次核实 | 后置，默认禁用；不是旧 search_text 的透明实现替换 |
| get_symbols | path、受支持 language、symbol_kinds、max_symbols | 符号名/种类、层级、行范围、原字节 hash、解析诊断/profile | 后置，先支持单一语言；不承诺类型解析或调用图 |
| execute_shell | 显式 argv 或 shell 模式、cwd、timeout、输出限额；background 需专用能力 | 前台返回退出/停止证据；后台返回 process_started 及受管资源引用 | 不重解释 execute_process v1；后台需要新结果/资源协议 |
| manage_process | query/terminate、受管 resource_id、日志 cursor/条数 | 状态、输出游标或停止证据；query 和 terminate 分别判定权限 | 新工具；只能操作当前 Run 所有的受管资源，不能任意 PID kill |
| git_status | paths、条目上限 | staged/unstaged/untracked、HEAD/索引指纹、覆盖 | 复用 git_observe 的固定 status profile，不执行普通 Git 命令 |
| git_diff | worktree/index、paths、输出上限 | 原始差异引用、比较基准与内容/范围证据 | 复用 verified Git profile；禁 external diff、textconv、pager 等隐式执行 |

write/edit 不能关闭前像、journal、敏感证据授权或版本校验；同样保留编码、BOM、换行和用户已有修改。首版只支持明确验证过的文本编码；覆盖和替换的最终原始字节/hash 在授权前固定，歧义/冲突先失败，不能用重读后重试掩盖并发修改。edit 的 expected_matches 必须为受限正整数，批量替换明确固定全部目标，不默认为 replace-all。

glob 使用成熟匹配库，固定并测试 `**`、隐藏文件、Windows 大小写、分隔符及忽略语义。grep 使用固定版本 Rust regex 引擎的 rg，不开放 PCRE2/任意 flags、预处理程序、跟随链接或 shell 插值；限制搜索文件数量/大小、超长行、输出和运行时间。rg `exit=1` 是无命中，语法错误和扫描部分失败不能伪装成空结果；输出按结构化格式解析。

Git 专用工具必须通过 [Git 观察验收](06-sandbox-security.md#git-observation)；非 Git 工作区返回明确结果，不能偷偷初始化仓库。文件差异不是 Agent 全部变更的归因证据。

### 4.1 语义检索与符号索引

索引归 `context`，工具只是经过 Gateway 的查询入口。LanceDB/嵌入模型须在精确检索基线上评测后接入；Tree-sitter 使用固定库、grammar 和查询 profile，语法树不等于类型事实。解析运行在有内存/时间上限的工作单元，不阻塞事件循环；不支持的语言或语法错误明确标注，不能返回看似完整的空符号表。

索引绑定真实 Workspace/执行副本、文件原字节 hash、chunk/grammar/embedding profile、索引 revision 与覆盖清单。忽略和敏感规则同时作用于扫描、存储、检索及输出；删除/纠错/权限撤销使条目失效，旧索引不能恢复被排除的内容。检索后仍通过获准读取核实当前文件；旧命中标为 stale/过滤并说明覆盖，不能当成当前代码。

初次查询不隐式构建整个索引或调用付费嵌入服务。建立/更新索引使用显式受管作业、范围/资源预算及必要的数据外传授权；远端嵌入不能因 allow 就自动上传仓库。索引未就绪返回 INDEX_NOT_READY，不把关键词检索伪装成 semantic_search 成功；可以由 Agent 明确选择另一工具。

### 4.2 后台进程是受管资源

首个闭环保持前台执行。启用 background 前必须发布 `process_started` 结果、ManagedProcessRef、资源查询/停止与恢复协议；不能沿用 execute_process v1 的“进程已停止且退出码为零才成功”契约。

后台调用只证明**启动动作**与资源身份已确认，命令结果仍未完成；不得生成测试 passed、伪造 exit_code=0 或把它当作最终验证证据。身份包含稳定 resource_id、Run/Workspace、启动 call/epoch、backend 与身份 artifact；Windows 身份证据含 PID/创建时间/Job，容器或远端身份按后端核实。模型不能提供任意 PID、Job 或目录代替资源引用。

查询和日志读取仍有范围/条数限制，受管进程数量、存活时间和轮询频率也有上限；terminate 是作用于该资源的独立授权调用，目标身份变化时拒绝。用户取消、Run 截止时间、存储故障引发的可信清理属于现有 RunManager/ProcessSupervisor 控制用例，不依赖模型再调用 manage_process，也不能被 deny 预设阻断。

Run 预算、超时、输出配额和进程监管覆盖后台资源；日志写入/收集任务也属于受管写者。正常完成、取消、备份、退出、恢复均须核实资源和写者已停止/处置。不存在“工具返回即释放 claim”或跨 Run 留下无人管理的开发服务器；需要长期服务的用例另行设计。

后台写者会改变现有“一个完整工具结束后才应用新输入”的假设，因此仅增加结果类型不足以启用后台执行。当前 StateGraph 仍拒绝 background；后续须实现资源管理执行段、恢复位置及准入门。最低约束是资源未停止时仅允许其有界 query/terminate，阻断其他文件/执行工具、步骤验收、输入应用和完成提交；暂停 requested 等待资源与写者达到安全边界。无法证明停止时保持恢复阻断。资源结算后才能重新观察文件版本并继续原计划，不允许后台写入与下一普通工具交错。

## 5. 执行、Hook 与追踪的顺序

<a id="execution-pipeline"></a>

1. 解析当前 Run 目录中的精确 ToolRef，核实定义、当前可用性、处理器和模式能力。
2. 校验/规范化参数，固定 hash、目标/前提与效果 profile；生成稳定 call 计划。所有必要读取遵守权限，不在参数阶段运行任务脚本。
3. 执行有界 before_call；它只能 continue 或 veto。continue 只表示通过该 Hook，仍执行强制权限策略、专项审批和统一准入。
4. 按 06 判定 allow/require_approval/deny；审批返回仍重新检查原绑定。Hook 若使用可变外部事实，预留前重新核实，不能无限期缓存检查结果。
5. 在现有静态边界后调用 begin_tool，核对当前状态、输入、epoch、工具撤销、策略、审批和限额，原子登记预留。未提交成功不进入 Executor。
6. Executor 核实计划/预留，实际启动前再看停止信号和环境；按 handler_key 或 MCP origin 分派。超时使用单调时钟，跨重启 deadline 与已耗预算保留；超时触发停止并核实，不只 `wait_for` 后遗弃任务。
7. 按适配器结果分类，保存原始证据、验证专用 schema/后置条件，由 runtime 提交账本与工具观察；未知副作用进入恢复，所有异常不默认可重试。
8. 在已持久结果上运行 after_call 和输出投影，发送有界追踪事件；不得修改原始结果、journal、授权或 observed_result。

必需步骤为 Gateway 内建逻辑，不是可从设置中关闭的 Hook。首版 Hook 仅由受信 bootstrap 注册，不运行仓库脚本、不执行模型提供的代码；Python 接口限制不是对恶意插件的隔离沙箱。Hook 不持有执行器、凭据或业务表写接口，不允许嵌套工具调用；确需新操作时创建新 call 并走完整链路。

before_call 异常/超时在副作用前阻断并记录原因；重复进入使用固定 call/Hook 版本读取原决定，依赖事实变化时重新检查。after_call 异常发生在结果保存后，只记录处理故障，不撤销真实成功、不自动重跑工具，也不得阻断取消和结果收尾。承担必要 journal/安全证据保存的代码不放进可失败的观察 Hook。

追踪字段包括 trace/span、Run/step/call、ToolRef/目录摘要、阶段、策略原因、耗时、结果/错误及投影引用；参数/结果正文默认不外发，环境只保留非秘密 profile 引用。使用稳定阶段事件 ID 去重，排队和审批等待耗时与实际执行耗时分别记录，跨重启不直接相减两个单调时钟。

本地账本与必要审计事件仍在同一业务事务提交；它们失败走存储故障协议。可选 Langfuse/OpenTelemetry 导出使用有大小上限的队列、超时、重试上限与丢弃计数；导出失败不阻断已完成操作的收尾。Tracing 不作为授权、恰好一次执行或恢复证据的替代。

## 6. MCP 接入规则

<a id="mcp"></a>

服务配置由用户在受信界面建立并经后端校验，凭据仅保存引用。使用官方 SDK 完成初始化和协议/能力协商、分页 tools/list 和 tools/call；仅支持经过验收的 stdio/Streamable HTTP profile。stdio 服务器本身是程序，只能由受信管理面按已授权配置启动及监管，不能让模型从文档复制命令启动 MCP server。

发现、连接和 schema 大小均有超时/数量限制。远端 tool name、description、schema 和 annotations 全是不可信内容；描述只能进入有来源的工具说明，不能变成 system 指令。readOnlyHint/destructiveHint/idempotentHint 不能替代本地效果和权限策略；无可信只读证明按外部副作用、non_replayable 处理。模型能看到的工具来自已批准的注册快照，不来自任意服务器即时返回的列表。

首版不协商 sampling、elicitation 或自动 roots/resource 访问，拒绝服务器借回调额外请求模型、发布人工交互或获取本机目录。后续启用须走既有 ModelGateway 预算、唯一等待及显式文件范围协议，不能隐藏在 tools/call 内绕过这些规则。JSON-RPC request ID 仅用于传输关联，不是 call_id、幂等键或可核实的远端执行 ID。

本地 tool_id 绑定 server_id、remote_tool_name、服务配置/端点身份和定义摘要；同名跨 server 不冲突。服务端 tools/list_changed 只触发重新发现并登记候选新定义，不在运行中覆盖 ToolRef。重连重新核对身份/协议及定义；凭据/端点变化使旧绑定失效，不能把旧批准发送到新服务器。

网络请求限于用户配置端点，限制重定向、代理及 DNS/目标地址变化；未经授权的回环、私网和云元数据目标拒绝，显式配置的本机 MCP 服务只获得该精确端点范围。MCP 返回的 resource URI、链接、图片和文本不自动下载、读本机文件或渲染可执行内容；后续读取仍走受管能力与授权。

结构化结果按注册 schema 校验；isError 明确映射为工具失败，混合内容按已支持类型转为有界 artifacts。连接中断、取消确认或 HTTP 超时不证明远端副作用停止；调用发出后结果不明时记 unknown，保留 claim 并查询可信执行 ID/人工核实。只有接口明确支持幂等且有对应本地恢复 profile 时才讨论自动重试，不能直接信任服务端 hint。

## 7. TypedDict、端口与 StateGraph

类型参考位于 [tool_harness.py](reference/tool_harness.py)，共用身份位于 [graph_state.py](reference/graph_state.py)。对应的未发布 JSON Schema 位于 [tool-harness.schema.json](reference/tool-harness.schema.json)，独立于 `contracts/` 的发布目录和基线；它覆盖框架数据边界，十二项工具的专用参数/结果仍按第 4 节逐项发布。只保存 JSON 兼容值和 artifact 引用；Protocol 实例、连接、进程句柄、校验器缓存和 SDK 对象经依赖注入提供，不进入 checkpoint。

| 类型 | 作用 |
| --- | --- |
| ToolIdentity / ToolRef | 开放命名空间的稳定身份、版本及不可变定义引用；不写死六个或十二个名称枚举 |
| ToolCatalogSnapshot / ToolCatalogManifest / ModelToolExposure | Run 固定目录、其清单及某次模型请求的 provider_name 映射；大清单存 artifact |
| ToolDefinition / ToolAvailability | 不可变来源/schema/能力/限额与可变启停/撤销分开 |
| ReservedInvocation | Run/Workspace/epoch/call、精确 ToolRef、参数/策略、预留、执行副本、deadline 和有效限额 |
| AdapterResult | completed / process_started / unknown 标签联合；只有 completed 有终结 outcome，后台启动不携虚假退出成功 |
| ManagedProcessRef | 受管后台资源身份，不能用原始 PID 代替 |
| HookView / HookDecision | 有界脱敏输入，continue/veto；不表达人工批准 |
| ToolTrace | 调用阶段与脱敏投影，不能作为调用账本 |

ToolRegistryPort 提供注册、带配置版本的启停、目录冻结、快照解析与当前可用性；管理方法仅供受信管理用例使用，注册后默认不启用，审批/策略仍在 runtime。ToolExecutorPort 只处理 ReservedInvocation；Hook 和 TraceSink 端口分别表达否决/观察与有界导出。TypedDict/Protocol 仅验证结构和依赖方向，不验证 hash、schema、归属、线程安全、真实监管或事务。

Schema 草案复用已发布 ArtifactRef/ID/hash 类型，离线解析引用并拒绝未知引用；JSON 对象默认拒绝未知字段。草案协议上限为目录 1024 项、单次曝光 128 项、参数/结果各 1 MiB、单个 artifact 64 MiB、条目 10000、单次超时 1 小时；当前 Run、工具和供应商 profile 必须取更严格上限，不代表自动分配这些额度。provider_name/目录内 tool_id 的唯一性、目录成员关系、原件 hash、实际 body 大小、预留/归属/权限绑定仍需应用校验，不能只依赖 JSON Schema。

结果联合明确区分完成、后台启动和未知；失败/取消完成结果需要 error_code，成功不能携错误码。Hook/Trace 投影引用必须标为 redacted_projection，Hook continue 不能附带 approved 或 reservation。草案验收入口：

```powershell
.\.venv-contracts\Scripts\python.exe -m unittest docs.design.reference.test_tool_harness_contract -v
```

[离线测试](reference/test_tool_harness_contract.py) 检查类型与 schema 字段一致、开放工具身份、命名空间/验证器约束、角色曝光、结果联合、投影、限额和外部引用拒绝；不执行工具，也不证明跨字段业务绑定或事务正确。

图拓扑继续使用 `validate_call -> approval? -> reserve_tool_start -> execute_one_tool -> persist_tool_observation`，不为每个工具建节点。RunInput/GraphFrame 携固定 tool_catalog；ModelRequest 加 tool_catalog/tool_exposure_ref；PlannedCall 和 ToolPermissionBinding 携完整 ToolRef。解析、权限、执行与恢复都按该引用查注册定义，而非 `if name == ...`。

接入现有机器契约前须发布支持通用调用、新工具、后台资源与曝光快照的新版本；保留冻结六工具及其历史读取入口。read_file 若使用原结构可显式复用，其他重命名/能力扩展不是旧名称的无损别名。新图/state schema 版本须随字段变化演进，旧 checkpoint 不猜补目录、server 来源或后台资源身份。目录变化不推进人类输入的 context_revision。

工具目录大小、单次请求暴露工具数与每轮模型调用组数量是不同限额。现有 v1/v2 schema 的工具名称/曝光数量仍是冻结基线，新目录不得直接注入；本设计扩展身份和目录，不改变当前每组最多六个 call 的串行执行约束。启用后台资源还需要上一节的图与准入扩展，不能仅因 AdapterResult 包含 process_started 就提前接受该结果。

## 8. 实施顺序与验收

先实现离线 Registry/schema、固定目录和 provider 名字映射，再把现有六工具接入统一 Gateway/Executor；用普通读、补丁、前台测试完成真实闭环。随后接入 write/edit/list/glob/grep 与 Git 专用入口，最后按原型验证结果启用后台资源、Tree-sitter、语义索引和 MCP。Hooks/本地审计随基础链路接入，可选远端追踪随后接入；不先搭一个与恢复/审批脱节的工具演示服务。

| 验收 | 必须观察到的结果 |
| --- | --- |
| 新增第十三个测试用工具 | 仅新增定义/处理器/schema/测试和注册配置；相同图完成暴露、校验、审批、预留及结果提交，无 Agent 名称分支 |
| 重复注册、版本冲突、错误 schema/远端引用 | 幂等或拒绝，无半份目录；同版本不被覆盖，不发生网络 schema 读取 |
| 工具停用与 begin_tool 竞争、旧模型响应/旧批准 | 按事务先后处置，旧 ToolRef/目录/映射不偷换，新调用无法越过撤销 |
| 三档权限、敏感文件、MCP 假只读提示 | 仍遵守 06，Hook continue 和工具描述不能授权 |
| write/edit 的匹配歧义、脏文件、并发修改、部分失败 | 写前拒绝或保存逐项证据，无无前提覆盖/自动 reset |
| rg 特殊模式、无命中、部分错误、路径链接与输出洪泛 | 固定 argv、正确退出语义、范围/时间/大小限额，不执行注入命令 |
| 索引落后/删除/改权限、解析不支持或损坏文件 | 当前内容再核实、过期与覆盖明确，不能泄露已排除内容或伪造完整符号表 |
| 超时/取消、后台启动后崩溃、伪造或复用 PID | 核实资源真实身份及停止，保留未知证据，未处置资源阻断终结 |
| Hook 失败、追踪断网/队列满、结果持久化失败 | 前置阻断、后置不重跑、观测有界降级；必要存储失败关闭准入 |
| MCP 同名/变更/重连、断线和未知远端副作用 | 显式 server/定义绑定，未审候选不启用，未知结果不自动重放 |

离线类型检查与图编译只证明设计可表示。上述验收须在真实 Registry、业务事务、执行器、MCP 测试服务及故障注入中完成；当前不将它们标为已实现。
