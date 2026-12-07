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
| sqlite-vec | 0.1.9 |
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

Latest real-engine run: 17 cases passed in 38.636 seconds, no skips. It executes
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

This bounded baseline loads the model per private operation. Reuse/caching and
larger index limits need separate lifecycle and performance evidence; no claim
of persistent warm-worker latency or whole-repository coverage is made here.
