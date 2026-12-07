# Local index implementation and desktop provisioning

Date: 2026-12-07. T owns both real engines following the user's clarification.
No B engine, context service or graph change is required. Registry/Executor and
the existing ordinary query ports remain the invocation boundary.

## Product behavior fixed by the user

- Semantic/vector search defaults off. Disabled settings return no embedding
  provider and do not touch model files. Do not expose a working semantic tool
  merely because a schema or a model download exists.
- Enabling with no verified model offers two choices: download the offline
  model, or select an already downloaded model directory/weight file.
- Before downloading, show the model name and approximately **252 MB** download
  size (252139978 bytes, about 240 MiB including tokenizer/configuration).
  Download requires explicit confirmation, with progress, cancellation and
  retryable failure. Cancelling leaves the feature unavailable and must not
  silently download later during a query.
- Suggested prompt: `需要联网下载离线模型，约 252 MB。下载完成后，代码和查询均在本机处理。`
  Commands: `下载模型` and `选择本地模型`.
- Manual selection accepts the directory or `model_optimized.onnx`. The six
  pinned files listed in local-embedding-v1.json must be present together.
  A lone ONNX file, changed digest, unsupported package or missing tokenizer
  stays unavailable with a specific model-readiness error.
- Keep user intent, model readiness and workspace-index readiness distinct.
  Enabling/download completion does not implicitly grant a full-workspace scan.
  Index build/update uses an explicit authorized and bounded runtime job.
- Inference always uses the installed local CPU model. Query cannot download,
  fall back to a hosted embedding service, rebuild an index or scan sources.
  Disablement blocks future admission via existing availability management.

`SemanticSearchSettings(enabled=False, model_path=None)` and
`offline_model_options()` in tools/local_embeddings.py implement the backend
default, accepted paths, exact size, confirmation flag and pinned download
metadata. They are plain composition inputs, not a second settings database.

## Concrete desktop/runtime consumption

| Owner | Existing boundary / required change |
| --- | --- |
| C | Desktop settings add the off-by-default switch and the two provisioning choices above, using backend metadata. Show download/validation/index progress separately and preserve cancellation/error state. Existing desktop settings files are not concurrently edited by T. |
| A/C | Add explicit model provisioning to existing trusted configuration/job paths. Download only the manifest repository/revision/files; stage outside workspace, verify every size/SHA-256 and publish the completed model path atomically. Do not place network download in a tool query. No such download UI/service is claimed by this commit. |
| A | Compose explicit LocalSemanticIndex.build(workspace, sources, model, control, access_guard=...). Source snapshots must come from the original WorkspacePort after current sensitive/ignore/read checks, with original hashes. Re-check source freshness before publishing; the consumer also filters changed hits. Persist snapshots through existing artifact ownership; restore requires that trusted artifact's SHA-256. |
| A | Inject LocalSemanticIndex/TreeSitterSymbols and their exact profiles into IndexQueryTools, then publish the independent definitions through the original reserved Gateway. Symbols need no model download and can be evaluated independently. |
| B | Consume normal fixed ToolRefs, exposure and results. No special graph node, status/interrupt change, engine implementation or second executor is needed. |

The present Gateway has a real remaining extension limitation, not an engine
dependency: runtime/tools.py ReadOperation/NativeReadBinding and named dispatch
accept only list_files/read_file/search_text. A should add one trusted generic
observation-binding extension with exact ToolRef/schema/profile/handler binding,
using the same prepare/reserve/claim/result persistence path. Adding every tool
name to Agent or repeatedly expanding this read whitelist is not the target.
Writes and shell/resource effects continue to use their existing journal and
process semantics. T has not concurrently changed A's Gateway implementation.

## Verified model and dependencies

Model: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2, quantized
ONNX CPU, 384 dimensions, maximum 128 model tokens. The pinned source is
Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q at revision
faf4aa4225822f3bc6376869cb1164e8e3feedd0. Sizes and SHA-256s for all six files
are committed in tools/local-embedding-v1.json.

Development download completed via the official huggingface_hub
snapshot_download with the exact revision and allow_patterns from the manifest,
token=False. Files are outside Git at:
`C:/Users/24586/.codex/tmp/devflow-t-index-model`.
This is developer provisioning evidence, not a product auto-download path.

Isolated environment: `C:/Users/24586/.codex/tmp/devflow-t-index`.
No shared pyproject.toml or lock changes were made by T. For A's reviewed
optional dependency publication, exact direct engine versions used here are:

| Package | Version |
| --- | --- |
| tree-sitter | 0.27.0 |
| tree-sitter-python | 0.25.0 |
| fastembed | 0.9.1 |
| lancedb | 0.42.1 |
| pyarrow | 26.0.1 |
| onnxruntime | 1.32.0 |
| tokenizers | 0.23.3 |
| numpy | 2.5.5 |

Optional packages are loaded only by explicitly selected engines. Frozen
contracts and old tool definitions are unchanged. The production implementation
profile must include these module/manifest bytes and reviewed dependency hashes.

## Reproduction and evidence

```powershell
$env:DEVFLOW_TEST_MODEL_PATH='C:\Users\24586\.codex\tmp\devflow-t-index-model'
& 'C:\Users\24586\.codex\tmp\devflow-t-index\Scripts\python.exe' -m unittest discover -s tests/tools/index_sdk -v
& 'C:\Users\24586\.codex\tmp\devflow-t-index\Scripts\python.exe' -m mypy --strict backend/src/devflow/tools/local_worker.py backend/src/devflow/tools/local_embeddings.py backend/src/devflow/tools/semantic_index.py backend/src/devflow/tools/symbol_index.py
```

The optional engine suite fails if its required model or packages are missing;
it never silently downloads or skips. It is intentionally separate from default
tool discovery, as with the optional official MCP SDK tests.

Earlier pre-correction engine run: 17 cases passed in 38.636 seconds, no skips. It executes
actual Tree-sitter grammar and offline ONNX inference on Windows, English and
Chinese semantic ranking, independent exact-cosine comparison, live source hash
checks, permission filtering, forged cache rejection, original worker cleanup
on cancellation/deadline, model-path/default settings and locked-weight mutation
refusal. It is component/real-platform evidence, not formal Gateway, desktop UI,
packaged distribution or large-repository performance acceptance.

Independent review reproduced event-loop shutdown spinning on a cancelled
to_thread Task and blocked pipe writes bypassing cancellation. Both are fixed:
the caller retains the raw executor Future, the parent holds the limited Job,
and the original I/O thread is cancelled through pipe closure and joined after
native exit. Scalar handle transfer avoids a duplicated-pipe leak when the
child is killed before unpickling. Two actual Windows counterexamples suspend
the original child during a 1 MiB transfer and close asyncio.run with a pending
operation. The first repair trial exposed the required close-before-thread-join
order and was terminated as a failed run; the final 17-case run above passed.
Independent re-review confirmed both original blockers closed. The existing
20-case query-consumer regression also passed in 0.613 seconds, no skips.

That run used sqlite-vec and is not LanceDB acceptance. The current native
LanceDB implementation is described below.

This bounded baseline loads the model per private operation. Reuse/caching and
larger index limits need separate lifecycle and performance evidence; no claim
of persistent warm-worker latency or whole-repository coverage is made here.

## LanceDB correction and publication

The user identified that the agreed implementation plan selects LanceDB.
The initial sqlite-vec choice was a T deviation and is removed from this tool.
Architecture/01 line 156, three-session-plan B7 and design/13 line 112 remain the
selection authority; T does not rewrite those specifications to justify a
different store. A should publish the two pinned optional dependencies listed
above. No shared dependency/lock file is edited by T. The sqlite-vec lock entry
from langgraph-checkpoint-sqlite is unrelated and must remain.

Native LanceDB datasets store explicit ordinal/path/hash/line metadata and
384-dimensional float32 vectors, with no source bodies. Exact cosine retrieval
uses bypass_vector_index, a prefilter containing only validated integer chunk
ordinals and deterministic tie ordering. This evaluates correctness against an
independent exact-vector baseline. It does not claim ANN recall/performance or
large-repository acceptance.

The snapshot format is devflow.lancedb.snapshot.v1: an uncompressed, bounded
archive of native chunks.lance files and hashed metadata. Maximum total bytes,
entry count, paths, duplicates and per-file hashes are checked before extraction.
The original trusted artifact hash, workspace/profile/coverage and revision must
match. Native schema/row count/vector digest are checked inside the limited
worker before retrieval. Old SQLite bytes are rejected; there is no fallback.
Parent-owned ephemeral directories keep native files outside the execution
workspace and are cleaned after original child exit, including cancellation.
Persist this snapshot through existing artifacts, not arbitrary repository paths.

The first LanceDB run found its Windows asyncio background loop needed a local
socketpair after inference had disabled socket connects. LanceDB's local loop is
now initialized before embedding installs that guard; inference keeps its prior
connection restrictions. A separate path-traversal test was initially rejected
with WorkspaceError and now maps that rejection consistently to the index-cache
error. Neither failed test run is counted as acceptance.

Final LanceDB acceptance: the complete optional engine suite passed 19 cases in
48.869s without skips; current query-consumer regression passed 20 cases in
0.584s, and strict mypy passed all four index production modules. Evidence
includes actual persisted LanceDB vectors, independent cosine agreement,
English/Chinese ranking, prefiltering with top_k=1 under read denial, empty
native datasets, corrupted/traversing/duplicate/compressed/old-format cache
rejection, parent-owned directory cleanup and original worker cancellation.
These results supersede the old sqlite-vec component evidence only. Formal
Gateway/configuration/desktop/packaged distribution acceptance remains open.
Independent narrow review found no reproducible blocker. It separately checked
native dataset sealing/restoration, query cancellation with temporary-directory
cleanup and LanceDB prefilter top_k=1 using a fixed query vector. That additional
prefilter check is query-engine evidence only; real embedding acceptance remains
the full suite above.
