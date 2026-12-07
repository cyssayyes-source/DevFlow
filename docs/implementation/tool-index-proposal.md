# Index query tool boundary proposal

Date: 2026-12-07. Ordinary ports, consumers and real local engines are implemented
by T. The user's follow-up moves engine implementation into this tool boundary;
no B implementation is required. Production catalog/Gateway and desktop settings
composition remain separate acceptance. Semantic search is disabled by default
as a product requirement even after engine acceptance.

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
T's TreeSitterSymbols runs a fixed Python grammar/query in a worker with memory
and time limits. The tool re-reads and reauthorizes the same file after parsing; changed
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
changing shared published ports before A consumption review. A DTO is not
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
| T | Implements both ordinary providers in tools/symbol_index.py and tools/semantic_index.py; maintains engine profiles and actual model/grammar tests. B consumes the existing ToolRefs/results without importing these engines or adding graph branches. |
| A | Publish independent initially disabled native.semantic_search/native.get_symbols ToolRefs and output schemas. Inject only reviewed providers into a reserved Gateway/Executor handler. Keep original call/ToolRef/arguments/profile bindings and same-Run raw/projection artifact registration. |
| A | Compose explicit index build/update through existing resource and budget ownership. LocalSemanticIndex.build accepts authorized source snapshots and ExecutionControl; it does not scan or schedule. All inference is local and query cannot download or build. |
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
Those earlier provider implementations were fixtures; the real-engine evidence
below supersedes that limitation without reclassifying the old tests.

## Real local engines and product provisioning

See [offline index handoff](tool-local-index-handoff.md) for exact dependency
versions, pinned model manifest, developer model path, commands and desktop
enablement behavior. No shared dependency file was changed by T.

TreeSitterSymbols uses tree-sitter 0.27.0 and tree-sitter-python 0.25.0, with
parser/grammar binary and extraction-profile hashes. It supports actual Python
class/function/method declarations, decorated/async/nested definitions, bounded
diagnostics and original-byte hashes for UTF-8/UTF-16 sources. The parse child
has a 256 MiB process limit and a maximum 60-second lifetime.

LocalSemanticIndex uses real FastEmbed CPU vectors and LanceDB exact cosine
retrieval. Authorized snapshots are chunked with actual tokenizer offsets,
96 tokens per chunk and 16-token overlap. The baseline bounds are 128 files,
8 MiB total source and 4096 chunks; exceeding them is an explicit error. Source
bodies are not stored in the derived cache. The manifest, profile, coverage,
file hashes and revision are verified on restore; native schema and vector
records are verified in the worker before retrieval. The caller must supply the
trusted artifact SHA-256, never a hash learned from an untrusted repository.
Current read scope is applied before ranking and rechecked before return.
IndexQueryTools still verifies snippets against live authorized source bytes.

Tokenization, embedding and LanceDB construction/retrieval run in fixed private
workers with a 1536 MiB process memory limit, one-process Windows Job, parent
death watchdog, at most two workers and at most 60 seconds per operation.
Cancellation joins the original child before returning. Model files and parent
directories remain locked against replacement while libraries consume them.
These are internal CPU workers, not managed shell background resources.

The first engine suite exposed missing coverage-count validation during cache
restore; a permanent forged-cache counterexample now passes. Moving build work
into a child exposed tokenizer thread-pool memory pressure under the hard Job
limit; tokenizer parallelism is now disabled and CPU library threads are capped.
Neither failed run was counted as acceptance.

## LanceDB selection correction

The system architecture, three-session-plan B7 and design/13 line 112 specify
LanceDB after evaluation. T's first sqlite-vec implementation departed from that
selection without approval. It has been replaced with pinned LanceDB 0.42.1 and
PyArrow 26.0.1; the ordinary ports, offline model and resource/authorization rules
are preserved. No sqlite fallback or old cache interpretation remains. LanceDB
stores actual fixed-size float32 vectors in a native chunks.lance dataset and
performs cosine retrieval with bypass_vector_index and prefilter=True. This
baseline deliberately evaluates exact retrieval; ANN indexes require separate
recall and performance evidence before changing the profile.

Snapshot artifacts contain bounded, uncompressed native Lance files and hashed
metadata. Queries materialize those preexisting files into a parent-owned
temporary directory, open the original dataset and clean it only after the
original worker exits. They do not reconstruct vectors or build a new table.
Source snapshots and snippets are not included in the persisted dataset.
Historical sqlite-vec test evidence above is not LanceDB acceptance. Current
LanceDB evidence and remaining production composition are recorded in the local
index handoff.
