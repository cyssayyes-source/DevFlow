# Index query tool boundary proposal

Date: 2026-12-07. Candidate ordinary ports and tool consumers implemented.
No vector engine, Tree-sitter engine, index job, production catalog or Gateway
installation is delivered by this component. Existing context/ has no index or
parser query port as inspected this round. These tools remain disabled.

## Exact component boundary

`tools/index_queries.py` provides `IndexQueryTools.semantic_search(arguments,
control)` and `IndexQueryTools.get_symbols(arguments, control)`, returning
`NativeObservation`. Trusted composition supplies the original WorkspacePort,
`IndexWorkspace`, current invocation read/list guard, pinned profile and optional
ordinary provider. There are no default engines, paid services, index builders,
repository imports, network clients or detached workers.

`SemanticIndexPort.query(SemanticQuery, ExecutionControl) -> SemanticPage | None`
queries an existing index. Its request binds Workspace ID, execution workspace
artifact hash, root identity, complete query hash, optional revision and exact
index/embedding/chunk profile hashes. Candidate v1 uses cosine similarity with
finite scores in [-1,1], descending order, and at most the requested top_k.
The provider must enforce current sensitive/ignore rules during storage and
retrieval, query only a preexisting validated local embedding/index profile, and
never implicitly build/update or perform remote embeddings. None produces
INDEX_NOT_READY. The interface does not authorize an index job.

Semantic hits carry only path, raw-byte SHA-256, line range and score. They do
not carry cached source text. The tool verifies scope, current read permission,
live Windows file/root identity and raw bytes before extracting each snippet
from current authorized text. Deleted/changed hits are filtered and counted as
stale. Denied or unreadable files cannot leak paths or cached bodies through
match/evidence output. A late read-scope revocation filters retained matches
again. Index/coverage manifest hashes and revision remain in the result.
Incomplete source coverage or filtering/limits make complete=false and truncated=true.

`SymbolIndexPort.parse(SymbolQuery, ExecutionControl) -> SymbolPage | None`
receives the already authorized exact source bytes and SHA-256, pinned parser/
grammar/query profile hashes, Python language, selected kinds and output limit.
B must run its fixed Tree-sitter grammar/query in a worker with memory and time
limits. The tool re-reads and reauthorizes the same file after parsing; changed
bytes or identity fail INDEX_STALE. Ranges must fit the original source, parent
name lists are bounded, and kinds must match the request. Candidate v1 supports
class/function/method definitions and parent names, not types or a call graph.

Unsupported language returns LANGUAGE_UNSUPPORTED, and missing provider/parser
returns INDEX_NOT_READY. syntax_error/unsupported_construct/worker_limit
diagnostics require complete=false. Such a result can contain verified partial
symbols with diagnostics, and cannot resemble a complete empty symbol table.
Symbols after source deletion, read revocation or profile/hash mismatch fail.

All ports are plain frozen dataclasses and Protocols, with no LangGraph, SDK or
platform objects in their payloads. They are candidate types in tools/ to avoid
changing shared published ports before B/A consumption review. A DTO is not
authorization or proof that an engine fulfills its contract.

## Limits and schemas

`index_query_schema("semantic_search" | "get_symbols")` supplies independent
closed v1 Draft 2020-12 input schema proposals using the existing supported
SchemaCatalog subset. Arguments are bounded to 32768 canonical bytes. Semantic
query text is at most 4096 characters, top_k is 1..100, paths are at most 1024
characters and an optional revision is at most 128 characters. get_symbols has
unique requested kinds, maximum 1000 symbols and maximum 100 diagnostics.
Counts reject booleans and integral floats as well as out-of-range integers.

Default source limits are 8 MiB per file and 16 MiB total semantic verification;
trusted composition may only select bounded limits. Snippets are at most 16384
characters and included only when the result plus file evidence fits its budget.
Default full observation limit is 220000 bytes. Parsing/coverage errors do not
become empty complete success. UTF-8/BOM and BOM-marked UTF-16 are read strictly;
line locations use LF or CRLF with no lossy decoder or bare-CR reinterpretation.
Observations explicitly state atomic_snapshot=false.

Before each semantic source read, remaining total budget must cover the configured
per-file observation maximum; otherwise TOOL_SCAN_LIMIT occurs without that I/O.
That maximum remains consumed when reading or decoding fails because the ordinary
port does not report bytes consumed on failure. Only a verified successful
observation releases the unused reservation; unreadable hits cannot bypass the
aggregate bound by returning no snippet.
Trusted composition must configure WorkspacePort's actual per-file byte cap no
higher than the tool's max_file_bytes. The ordinary inspect_file port cannot
retroactively bound a reader configured to read larger files. This conservative
reservation may reject a small file when its size cannot be known safely first.

## Owner consumption

| Owner | Minimum change / acceptance |
| --- | --- |
| B | Implement the two ordinary provider methods in context/, using a real evaluated vector index and fixed bounded Tree-sitter worker. Verify exact execution workspace, hashes, profile/revision, coverage manifest, current ignore/sensitive rules and cancellation cleanup. Review candidate DTO fields before shared-port publication. |
| A | Publish independent initially disabled native.semantic_search/native.get_symbols ToolRefs and output schemas. Inject only reviewed providers into a reserved Gateway/Executor handler. Keep original call/ToolRef/arguments/profile bindings and same-Run raw/projection artifact registration. |
| A/B | Index build/update must be explicit resource-budgeted jobs, with required egress approval for remote embeddings. None of the query code grants that permission or schedules such work. |
| C | Reuse original execution-workspace Windows identity and file adapters. No engine reads an unrelated source checkout, and file observation errors cannot be converted to stale empty success when the root identity changed. |

The handler should await the original provider operation with the Executor's
ExecutionControl. Providers must honor that deadline/stop gate and drain all
owned workers on cancellation; wrapping an unbounded provider in wait_for and
abandoning it is not an accepted implementation. Current graph topology and
Gateway reservation ownership remain unchanged. Input/output fixture acceptance
does not satisfy real index/parser/G3 acceptance.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest tests.tools.test_index_queries -v
.\.venv\Scripts\python.exe -m mypy --strict --follow-imports=normal backend/src/devflow/tools/index_queries.py
```

18 tests passed in 0.764s on actual Windows, without skips. Strict mypy passed.
Port fixtures are explicitly named as fixtures; no claim of vector retrieval or
Tree-sitter execution is made. Real file checks cover authorized snippets,
changed/deleted/denied/unreadable hits, exact profile/revision/query/workspace
bindings, invalid scores/ranges/coverage, read budgets, source changes during
parsing and post-parse permission revocation. Missing engines and unsupported
language remain errors. Existing tools and frozen shared contracts are unchanged.

Final read-budget review added repeated undecodable files and verified small
file refunding: failed reads keep their conservative reservation, so they cannot
trigger unlimited source I/O through filtered hits. All 20 index consumer cases
passed in 0.555s without skips and again in the 86-case affected component run.
The provider implementations remain fixtures; this is not real semantic or
Tree-sitter acceptance.
