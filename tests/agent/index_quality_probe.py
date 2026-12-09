"""Opt-in fixed-corpus retrieval measurement; no downloads or quality pass claim."""

import argparse
import ast
import asyncio
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from multiprocessing import active_children
from pathlib import Path
import subprocess
import tempfile
from time import monotonic

from contracts.validation import loads
from devflow.infrastructure.workspace.windows import WindowsWorkspace, validate_relative_path
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexQueryTools, IndexWorkspace
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools.semantic_index import IndexSource, LocalSemanticIndex
from devflow.tools.validation import canonical_bytes


REPOSITORY = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).with_name("fixtures") / "index_quality_v1.json"
PACKAGES = ("fastembed", "onnxruntime", "tokenizers", "numpy", "lancedb", "pyarrow")


def git(*arguments):
    return subprocess.check_output(["git", *arguments], cwd=REPOSITORY)


def symbols(content):
    result = {}

    def visit(nodes, prefix=""):
        for node in nodes:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + node.name
                if name in result:
                    raise ValueError("Ambiguous reference symbol: " + name)
                result[name] = (node.lineno, node.end_lineno)
                visit(node.body, name + ".")

    visit(ast.parse(content).body)
    return result


def load_corpus(manifest):
    revision = manifest["corpus_revision"]
    if git("rev-parse", revision + "^{commit}").decode().strip() != revision:
        raise ValueError("Corpus must bind an exact commit")
    contents = {}
    for query in manifest["queries"]:
        path = query["expected"]["path"]
        validate_relative_path(path)
        if not path.startswith("backend/src/devflow/") or not path.endswith(".py"):
            raise ValueError("Corpus path is outside the fixed code scope")
        if path not in contents:
            contents[path] = git("show", revision + ":" + path)
        query["expected"]["lines"] = symbols(contents[path])[query["expected"]["symbol"]]
    return contents


def metrics(results):
    count = len(results)
    ranks = [item.get("relevant_rank") for item in results]
    return {"queries": count, "errors": sum(item["status"] != "measured" for item in results),
            "hit_at_1": sum(rank == 1 for rank in ranks) / count,
            "hit_at_5": sum(rank is not None for rank in ranks) / count,
            "mrr_at_5": sum(1 / rank for rank in ranks if rank is not None) / count}


async def measure(model_path, report):
    raw = MANIFEST.read_bytes()
    manifest = loads(raw)
    if (manifest["format"] != "devflow.index-quality.v1" or manifest["top_k"] != 5
            or manifest["production_gate"] is not False
            or len({query["id"] for query in manifest["queries"]}) != len(manifest["queries"])):
        raise ValueError("Unsupported or duplicate quality manifest")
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
    with tempfile.TemporaryDirectory(prefix="devflow-b-index-quality-") as temporary:
        root = Path(temporary)
        for path, content in contents.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        workspace = WindowsWorkspace(root)
        identity = IndexWorkspace("quality-corpus", sha256(canonical_bytes(report["corpus"])).hexdigest(),
                                  workspace.root_identity)
        guard = lambda path, operation: path == "." and operation == "list" or path in contents and operation == "read"
        sources = tuple(IndexSource(path, content, sha256(content).hexdigest()) for path, content in sorted(contents.items()))
        started = monotonic()
        index = await LocalSemanticIndex.build(identity, sources, model,
            ExecutionControl(monotonic() + 60, lambda: False), access_guard=guard)
        report["build_seconds"] = monotonic() - started
        try:
            report.update(index_revision=index.revision, index_profile=asdict(index.profile),
                          index_snapshot_sha256=sha256(index.snapshot()).hexdigest())
            tools = IndexQueryTools(workspace, identity, access_guard=guard,
                                    semantic_profile=index.profile, semantic_index=index)
            for query in manifest["queries"]:
                item = {"id": query["id"], "language": query["language"], "query": query["text"],
                        "expected": query["expected"], "status": "error"}
                report["results"].append(item)
                started = monotonic()
                try:
                    result = await tools.semantic_search({"query": query["text"], "scope": ".", "top_k": 5,
                        "index_revision": index.revision}, ExecutionControl(monotonic() + 60, lambda: False))
                    hits = result.data["matches"]
                    for hit in hits:
                        content = contents[hit["path"]]
                        lines = content.decode("utf-8").splitlines()
                        if (hit["sha256"] != sha256(content).hexdigest()
                                or hit["text"] != "\n".join(lines[hit["start_line"] - 1:hit["end_line"]])):
                            raise AssertionError("Returned snippet differs from the exact corpus")
                    expected = query["expected"]
                    start, end = expected["lines"]
                    rank = next((number for number, hit in enumerate(hits, 1)
                                 if hit["path"] == expected["path"]
                                 and hit["start_line"] <= end and hit["end_line"] >= start), None)
                    item.update(status="measured", relevant_rank=rank, matches=hits,
                                coverage=result.data["coverage"], truncated=result.truncated)
                except Exception as error:
                    item.update(error_type=type(error).__name__, error_code=getattr(error, "code", None),
                                error=str(error))
                finally:
                    item["seconds"] = monotonic() - started
                print(json.dumps({key: item.get(key) for key in ("id", "status", "relevant_rank", "seconds")}), flush=True)
            report["metrics"] = {"all": metrics(report["results"])}
            for language in sorted({query["language"] for query in manifest["queries"]}):
                report["metrics"][language] = metrics([item for item in report["results"] if item["language"] == language])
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
        parser.error("Output already exists; preserve the previous evidence")
    report = {"format": "devflow.index-quality-report.v1", "production_gate": False,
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
