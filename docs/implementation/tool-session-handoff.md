# Tool session T handoff

Date: 2026-12-07. No cross-chat messages are authorized. Coordination uses this file.

## Ownership and production gates

T edits tools/, tests/tools/, runtime/ports/tools.py, tool-side integrations/mcp/
and independent new-tool contract proposals only. A owns catalog persistence,
Gateway, journal, management CAS, dependency publication and bootstrap. B owns
model exposure policy and graph. Following the user's clarification, T now owns
the real local index/embedding/parser engines through the ordinary tool ports.
C owns Windows execution/files
and fixed Git profiles. L owns telemetry DTO/exporter. No frozen schemas change.

## Required consumption

| Owner | Exact boundary | Required before enablement |
| --- | --- | --- |
| A | runtime/native_catalog.py and ToolGateway trusted operation binding | Publish independent named tool definitions from T proposals; retain old refs and approvals |
| A | runtime/patches.py PatchService / journal | Accept fixed single-file PreparedPatch from write/edit preflight; preserve before-image and write evidence |
| A | runtime/native_process_catalog.py and processes.py | New execute_shell definition must reserve through Gateway and retain original stop/unknown evidence |
| A/B | Background resource ledger and graph execution gate | Durable same-Run resource identity/query/terminate, cleanup and blocked ordinary tools before manage_process/background |
| T/A | Ordinary query/parse ports and generic Gateway composition | T's real local engines are implemented; A composes exact profiles/providers and explicit authorized index jobs. B only consumes normal ToolRefs/results. |
| C | infrastructure/execution/windows.py fixed command profiles | Supervised rg requires explicit pinned binary/profile, authorized enumerated file scope and stop evidence |
| A | pyproject.toml and lock publication | Mature glob matcher and official MCP SDK require verified versions; no T edits to dependency ownership |
| L/A | committed runtime facts / bootstrap | Tool Hook is observation only, not substitute for committed telemetry publisher |

## Concrete component handoffs

| Item | Exact implementation and owner handoff |
| --- | --- |
| Fixed directory and native candidates | tools/registry.py catalog_tools/inspect_definition; tools/discovery.py TrustedToolDiscovery. A supplies exact trusted refs and commits accepted metadata; availability view is informational, begin_tool is authoritative. |
| write/edit | [Text write proposal](tool-text-write-proposal.md): TextWritePreflight returns existing PreparedPatch; A preserves original named arguments, exact images, approval, journal and evidence. |
| list/glob/grep | [Search handoff](tool-search-handoff.md): independent JSON schemas, pinned matcher/rg, exact manifest/spec. GrepInputOwner must be retained by A capture/drain until original stop and collection. |
| Git/foreground | [Terminal handoff](tool-terminal-handoff.md): independent schemas, original reserved execution. git_diff requires C/A real ExactGitDiffScope; current test lease is not production. |
| PowerShell priority | [PowerShell boundary](tool-powershell-handoff.md): user selected Windows PowerShell 5.1 and original-script/actual-exit-code behavior; fixed flags/profile exist in tool. C70/C71 experiments require explicit new PATHEXT/encoding semantics, production shell and A exact approval/process binding remain pending. |
| semantic/symbol | [Index proposal](tool-index-proposal.md) and [local engine/product handoff](tool-local-index-handoff.md): T implements real offline ONNX/LanceDB and bounded Tree-sitter. Vector search defaults off; enablement offers confirmed ~252 MB download or existing weights. A/C settings, explicit index-job and generic Gateway composition remain; no B engine dependency. |
| managed process | [Managed resource handoff](tool-managed-process-handoff.md): ManageProcessTool.observe consumes A ledger, original reservation and original resource identity; mock evidence only. |
| MCP | [MCP handoff](tool-mcp-handoff.md): official SDK 2.3.0 memory protocol component; no bounded authorized HTTP/stdio production transport exists. |

T changes Registry/Executor source but does not change sources included by current
native implementation digests (native_catalog.py lines 72ff, patch/process catalog
source lists). New tools require independent ToolRefs; A must evaluate harness
behavior/profile versioning before any release. Current native catalog/upgrade
regression passes; old definitions are never aliased to a new named tool.

No candidate is automatically enabled, no server is auto-started, and no unknown
side effect is automatically retried. T has not edited A/B/C/L runtime/platform
files or shared frozen schema/publication/dependencies.

Final review also requires A to preserve the complete MCP candidate digest in
the immutable definition's description_ref; input-schema equality alone is not
definition approval. Grep's retained owner covers original collection failure
even with verified stop. Semantic read failures consume their reserved byte
budget; new-tool integer fields reject integral floats before ordinary ports.
See each specific handoff for ownership and command evidence.

Final T verification: 248 tool tests (135.829s) and nine official MCP SDK protocol
tests (2.500s), all without skips; 27 published schemas/OpenAPI/six baselines and
145 contract tests passed. Strict normal-import checks passed for all twelve
non-MCP production files and the MCP client/Executor. This is a component handoff;
T5 and production enablement remain open as listed above. The received
tool-session-plan.md and other sessions' dirty files are excluded from T's commit.
T also independently consumed C's unchanged pinned Windows PowerShell 5.1
experiment: twelve cases passed in 13.502s without skips. Test-owned admission
does not enable the production shell or satisfy new-tool Gateway acceptance.

Earlier engine evidence: 17 actual Windows/Tree-sitter/ONNX/sqlite-vec tests
passed in 38.636s without skips, and the four new modules pass strict mypy.
The developer model is downloaded and verified. Product download UI/service
and new-tool formal Gateway acceptance remain unimplemented; engine evidence
does not substitute for them. The generic extension limitation currently in
runtime/tools.py and the precise one-time composition requirement are recorded
in tool-local-index-handoff.md; per-tool Agent name branches are not required.
Independent review's blocked-IPC cancellation and event-loop shutdown findings
are closed by real suspended-child/loop-shutdown regressions. Original query
consumer regression also passed 20 cases in 0.613s without skips.

LanceDB correction: the implementation plan and design/13 selected LanceDB. T's
sqlite-vec choice has been replaced, preserving the ordinary tool interfaces and
offline model. A's optional dependency publication must use lancedb==0.42.1 and
pyarrow==26.0.1 instead of adding sqlite-vec for this tool. Existing transitive
sqlite-vec required by LangGraph checkpointing is unrelated and remains owned
by A. See the local index handoff for new acceptance, snapshot format and limits.
Current LanceDB evidence: 19 real engine/lifecycle cases in 48.869s, 20 ordinary
consumer regressions in 0.584s, no skips, and four-module strict mypy passed.
This supersedes sqlite-vec engine evidence, not formal Gateway/desktop acceptance.
