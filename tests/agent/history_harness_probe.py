"""Compare the fixed four-response Harness with selected history, without network."""

import argparse
import ast
import asyncio
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from threading import local
from time import perf_counter, process_time
import unittest
from unittest.mock import patch


def isolated_run(options):
    revision = options.baseline or "3947ff9"
    archive = subprocess.run(["git", "archive", revision, "backend/src", "backend/migrations", "contracts", "tests"],
                             check=True, capture_output=True).stdout
    with tempfile.TemporaryDirectory(prefix="devflow-history-probe-") as directory:
        root = Path(directory)
        with tarfile.open(fileobj=BytesIO(archive)) as bundle:
            for member in bundle.getmembers():
                target = root / member.name
                if not target.resolve().is_relative_to(root.resolve()):
                    raise ValueError("Archive path escapes fixture")
                if member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.extractfile(member) as stream:
                        target.write_bytes(stream.read())
        production = "backend/src/devflow/runtime/"
        if not options.baseline:
            (root / production / "sources.py").write_bytes(Path(production, "sources.py").read_bytes())
            # Overlay only this package's methods; concurrent replay/entry changes stay out.
            v2_path = root / production / "sources_v2.py"
            v2 = v2_path.read_text(encoding="utf-8")
            current_v2 = Path(production, "sources_v2.py").read_text(encoding="utf-8")
            current_nodes = {node.name: node for node in ast.walk(ast.parse(current_v2)) if isinstance(node, ast.FunctionDef)}
            lines = v2.splitlines(keepends=True)
            nodes = {node.name: node for node in ast.walk(ast.parse(v2)) if isinstance(node, ast.FunctionDef)}
            replacements = []
            for old_name, new_name in (("_fact", "_fact"), ("_current", "_current_source"),
                                       ("_validate_publication", "_validate_publication")):
                old, new = nodes[old_name], current_nodes[new_name]
                replacement = "".join(current_v2.splitlines(keepends=True)[new.lineno - 1:new.end_lineno])
                if new_name == "_current_source":
                    replacement = replacement.replace(
                        '            fact = self.replay.fact(tx, run, row["source_id"], now)\n'
                        '            if fact is not None:\n'
                        '                return self._current_fact(row, fact, now)\n',
                        '            self.replay.fact(tx, run, row["source_id"], now)\n')
                replacements.append((old.lineno - 1, old.end_lineno, replacement))
            for start, end, replacement in sorted(replacements, reverse=True):
                lines[start:end] = [replacement]
            v2 = "".join(lines).replace("RegisteredContext, _Fact, _json, _time",
                                       "RegisteredContext, _Fact, _HistorySelection, _json, _time")
            v2_path.write_text(v2, encoding="utf-8")
            edits = {
                "agent_sources.py": [
                    ("from devflow.runtime.sources import AcquiredSource, ContextPublication, RegisteredContext, _Fact",
                     "from devflow.runtime.sources import AcquiredSource, ContextPublication, RegisteredContext, _Fact, _HistorySelection"),
                    ("def _fact(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str, kind: str) -> _Fact:",
                     "def _fact(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str, kind: str, *,\n"
                     "              selection: _HistorySelection | None = None) -> _Fact:"),
                    ("return super()._fact(tx, run, source_id, kind)",
                     "return super()._fact(tx, run, source_id, kind, selection=selection)")],
                "agent_runtime.py": [
                    ('acquired.extend(self.sources.acquire(identity.run_id, row["source_message_id"],\n'
                     '            kind="historical_user" if row["role"] == "user" else "formal_result", server_now=now) for row in history)',
                     'acquired.extend(self.sources.acquire_many(identity.run_id, tuple((row["source_message_id"],\n'
                     '            "historical_user" if row["role"] == "user" else "formal_result") for row in history), server_now=now))')],
            }
            for name, changes in edits.items():
                path = root / production / name
                source = path.read_text(encoding="utf-8")
                for before, after in changes:
                    if source.count(before) != 1:
                        raise ValueError("Package hunk no longer matches baseline: " + name)
                    source = source.replace(before, after)
                method = "_fact" if name == "agent_sources.py" else "_acquired"

                def body(text):
                    return next(ast.dump(node, include_attributes=False) for node in ast.walk(ast.parse(text))
                                if isinstance(node, ast.FunctionDef) and node.name == method)

                if body(source) != body(Path(production, name).read_text(encoding="utf-8")):
                    raise ValueError("Measured package differs from working method: " + name)
                path.write_text(source, encoding="utf-8")
        identity = {"revision": revision, "implementation": "before" if options.baseline else "after",
                    "archive_sha256": sha256(archive).hexdigest(), "package_sha256": {
                        name: sha256((root / production / name).read_bytes()).hexdigest()
                        for name in ("sources.py", "sources_v2.py", "agent_sources.py", "agent_runtime.py")}}
        # The temporary fixture is not a Git checkout/worktree and never changes the source tree.
        worker = root / "tests/agent/history_harness_probe.py"
        worker.write_bytes(Path(__file__).read_bytes())
        environment = {**os.environ, "PYTHONPATH": os.pathsep.join((str(root / "backend/src"), str(root)))}
        result = subprocess.run([sys.executable, str(worker), "--worker", "--identity", json.dumps(identity),
                                 "--history", str(options.history), "--output", str(options.output.resolve())],
                                cwd=root, env=environment)
        raise SystemExit(result.returncode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline")
    parser.add_argument("--history", type=int, default=16)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--identity", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if not options.worker:
        isolated_run(options)
    from devflow.conversations.messages import MessageRepository
    from devflow.runtime.runs import RunService
    from tests.models.test_logical_owner_success import DeepSeekLogicalOwnerSuccessTests
    from tests.agent.validation_audit_probe import distribution
    from contracts.validation import loads

    report = {"source": json.loads(options.identity), "history": options.history,
              "notes": ["Four fixed fixture responses; model/network time excluded by offline transport.",
                        "Before/after use the same selected message content; generated Run/artifact IDs differ.",
                        "Test-body time includes fixture orchestration/assertions; setup and cleanup are separately timed.",
                        "Heartbeat is diagnostic; this single full-run sample is not a performance gate."]}
    create = RunService.create_profiled

    def create_with_history(service, session, request, **kwargs):
        if "source_message_ids" not in request:
            ids = [f"history_{index:04}" for index in range(options.history)]
            content = "Fixed offline history. " * 20
            with service._database.transaction() as tx:
                for identifier in ids:
                    MessageRepository(service._database).create(tx, {
                        "id": identifier, "session_id": session, "run_id": None, "role": "user", "status": "final",
                        "version": 1, "content": content, "content_hash": sha256(content.encode()).hexdigest(),
                        "content_offset": len(content), "created_at": "2026-12-06T00:00:00Z", "source_model_step_id": None,
                        "source_attempt_id": None, "source_input_entry_id": None, "based_input_seq": 0,
                        "context_revision": 0, "usage_class": "process", "superseded_reason": None})
                tx.commit()
            request["source_message_ids"] = ids
            report["history_content_sha256"] = sha256(content.encode()).hexdigest()
        return create(service, session, request, **kwargs)

    class Probe(DeepSeekLogicalOwnerSuccessTests):
        async def asyncSetUp(self):
            start = perf_counter()
            with patch.object(RunService, "create_profiled", create_with_history):
                await super().asyncSetUp()
            report["setup_wall"] = perf_counter() - start

        async def test_fixed_history(self):
            delays = []
            assertions = {"calls": 0, "wall": 0.0}
            depth = local()

            def wrap_assertion(original):
                def invoke(case, *args, **kwargs):
                    level = getattr(depth, "value", 0)
                    depth.value = level + 1
                    start = perf_counter()
                    try:
                        return original(case, *args, **kwargs)
                    finally:
                        depth.value = level
                        if level == 0:
                            assertions["calls"] += 1
                            assertions["wall"] += perf_counter() - start
                return invoke

            async def heartbeat():
                while True:
                    start = perf_counter()
                    await asyncio.sleep(.01)
                    delays.append(max(0., perf_counter() - start - .01))

            task = asyncio.create_task(heartbeat())
            await asyncio.sleep(0)
            start, cpu = perf_counter(), process_time()
            try:
                with ExitStack() as stack:
                    for name in dir(unittest.TestCase):
                        original = getattr(unittest.TestCase, name)
                        if name.startswith("assert") and callable(original):
                            stack.enter_context(patch.object(unittest.TestCase, name, wrap_assertion(original)))
                    await self.test_last_logical_report_preserves_stream_originals_and_unique_terminal_result()
                report["test_body_wall"] = perf_counter() - start
                report["test_body_cpu"] = process_time() - cpu
                report["top_level_assertions"] = assertions
                report["model_requests"] = len(self.f.requests)
                with self.f.db.snapshot() as db:
                    snapshot = db.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (self.f.run["id"],)).fetchone()[0]
                    report["selected_history_count"] = len(loads(snapshot)["source_messages"])
            finally:
                await asyncio.sleep(0)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                report["heartbeat_delay"] = distribution(delays)

    start = perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([Probe("test_fixed_history")]))
    report.update(runner_wall=perf_counter() - start, success=result.wasSuccessful(), skipped=len(result.skipped))
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(not result.wasSuccessful())


if __name__ == "__main__":
    main()
