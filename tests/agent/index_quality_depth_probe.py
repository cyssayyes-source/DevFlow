"""Offline ranking diagnosis on the unchanged B163 corpus; not a quality gate."""

import argparse
import asyncio
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from multiprocessing import active_children
from pathlib import Path
import tempfile
from time import monotonic

from contracts.validation import loads
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexWorkspace, SemanticQuery
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools.semantic_index import IndexSource, LocalSemanticIndex, _inspect_snapshot
from devflow.tools.validation import canonical_bytes, digest
from tests.agent.index_quality_probe import MANIFEST, PACKAGES, git, load_corpus


DEPTH = 100


def inspect_chunks(snapshot):
    """Read actual self-built rows, without reimplementing the chunker."""
    import lancedb

    metadata, payloads = _inspect_snapshot(snapshot, sha256(snapshot).hexdigest())
    with tempfile.TemporaryDirectory(prefix="devflow-b-index-rows-") as temporary:
        root = Path(temporary)
        for name, data in payloads.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        connection = lancedb.connect(str(root))
        try:
            rows = connection.open_table("chunks").to_arrow().select(
                ["ordinal", "path", "sha256", "start_line", "end_line"]).to_pylist()
        finally:
            connection.close()
    if len(rows) != metadata["chunk_count"]:
        raise AssertionError("Snapshot row count changed")
    return rows


def summary(results):
    ranks = [item.get("relevant_rank") for item in results]
    return {"queries": len(results), "errors": sum(item["status"] != "measured" for item in results),
            **{f"hit_at_{cutoff}": sum(rank is not None and rank <= cutoff for rank in ranks) / len(ranks)
               for cutoff in (1, 5, 20, DEPTH)},
            "mrr_at_5": sum(1 / rank for rank in ranks if rank is not None and rank <= 5) / len(ranks)}


async def measure(model_path, report):
    raw = MANIFEST.read_bytes()
    manifest = loads(raw)
    contents = load_corpus(manifest)
    report.update(manifest_sha256=sha256(raw).hexdigest(), corpus_revision=manifest["corpus_revision"],
        runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        source_head=git("rev-parse", "HEAD").decode().strip(),
        source_dirty=git("status", "--short", "--", "backend/src", "contracts").decode().splitlines(),
        packages={name: version(name) for name in PACKAGES},
        corpus=[{"path": path, "sha256": sha256(content).hexdigest(), "size_bytes": len(content)}
                for path, content in sorted(contents.items())])
    model = LocalEmbeddings(str(model_path.resolve()))
    report["model"] = {"manifest": model.manifest, "profile_sha256": model.profile_sha256}
    with tempfile.TemporaryDirectory(prefix="devflow-b-index-depth-") as temporary:
        root = Path(temporary)
        for path, content in contents.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        workspace = WindowsWorkspace(root)
        identity = IndexWorkspace("quality-corpus", sha256(canonical_bytes(report["corpus"])).hexdigest(),
                                  workspace.root_identity)
        guard = lambda path, operation: path == "." and operation == "list" or path in contents and operation == "read"
        sources = tuple(IndexSource(path, content, sha256(content).hexdigest())
                        for path, content in sorted(contents.items()))
        started = monotonic()
        index = await LocalSemanticIndex.build(identity, sources, model,
            ExecutionControl(monotonic() + 60, lambda: False), access_guard=guard)
        report["build_seconds"] = monotonic() - started
        try:
            snapshot = index.snapshot()
            chunks = inspect_chunks(snapshot)
            report.update(index_revision=index.revision, index_profile=asdict(index.profile),
                          index_snapshot_sha256=sha256(snapshot).hexdigest(), chunk_count=len(chunks))
            for query in manifest["queries"]:
                expected = query["expected"]
                start, end = expected["lines"]
                relevant = lambda hit: (hit["path"] == expected["path"]
                    and hit["start_line"] <= end and hit["end_line"] >= start)
                target_chunks = [chunk for chunk in chunks if relevant(chunk)]
                item = {"id": query["id"], "language": query["language"], "query": query["text"],
                        "expected": expected, "status": "error", "target_chunks": target_chunks,
                        "target_chunks_with_declaration": sum(chunk["start_line"] <= start <= chunk["end_line"]
                                                              for chunk in target_chunks)}
                report["results"].append(item)
                started = monotonic()
                try:
                    request = SemanticQuery(identity, index.profile, query["text"], ".", DEPTH,
                                            index.revision, digest({"query": query["text"], "top_k": DEPTH}))
                    page = await index.query(request, ExecutionControl(monotonic() + 60, lambda: False))
                    if (page.workspace != identity or page.profile != index.profile
                            or page.index_revision != index.revision or page.query_sha256 != request.query_sha256
                            or not page.coverage.complete or len(page.hits) > DEPTH):
                        raise AssertionError("Original query binding or coverage changed")
                    matches = [asdict(hit) for hit in page.hits]
                    previous = float("inf")
                    for hit in matches:
                        content = contents[hit["path"]]
                        if (hit["sha256"] != sha256(content).hexdigest()
                                or not 1 <= hit["start_line"] <= hit["end_line"] <= len(content.decode().splitlines())
                                or hit["score"] > previous):
                            raise AssertionError("Ranked candidate differs from original corpus")
                        previous = hit["score"]
                    rank = next((number for number, hit in enumerate(matches, 1) if relevant(hit)), None)
                    item.update(status="measured", relevant_rank=rank, matches=matches,
                                coverage=asdict(page.coverage))
                except Exception as error:
                    item.update(error_type=type(error).__name__, error_code=getattr(error, "code", None),
                                error=str(error))
                finally:
                    item["seconds"] = monotonic() - started
                print(json.dumps({key: item.get(key) for key in ("id", "status", "relevant_rank", "seconds")}), flush=True)
            report["metrics"] = {"all": summary(report["results"])}
            for language in sorted({query["language"] for query in manifest["queries"]}):
                report["metrics"][language] = summary([item for item in report["results"] if item["language"] == language])
        finally:
            index.close()
    if active_children():
        raise AssertionError("Original index workers have not exited")
    report["workers_reaped"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    if arguments.output.exists():
        parser.error("Output already exists; preserve previous evidence")
    report = {"format": "devflow.index-quality-depth.v1", "production_gate": False,
              "surface": "plain-semantic-port-diagnostic", "rank_depth": DEPTH,
              "status": "incomplete", "results": []}
    try:
        asyncio.run(measure(arguments.model_path, report))
        report["status"] = "measured" if not report["metrics"]["all"]["errors"] else "query_errors"
    except Exception as error:
        report.update(error_type=type(error).__name__, error=str(error))
    finally:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        with arguments.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=True, allow_nan=False)
            stream.write("\n")
    print(json.dumps({key: report.get(key) for key in ("status", "metrics", "error")}), flush=True)
    return 0 if report["status"] == "measured" else 1


if __name__ == "__main__":
    raise SystemExit(main())
