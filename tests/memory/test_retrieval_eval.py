"""Offline Planner retrieval baseline. Run with python -m tests.memory.test_retrieval_eval."""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter_ns
import unittest
from unittest.mock import patch

from tests.support.skills import skill_registry
from devflow.application.memory.candidates import MemoryCandidateService
from devflow.infrastructure.sqlite.repositories.memory_candidates import SqliteMemoryCandidateStore
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.memory import MemoryAccess, MemoryDetails, MemoryScope
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.memory.workspace_version import WorkspaceMemoryVersions
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.ports.context import SourceVersion
from devflow.runtime.sources import AcquiredSource
from devflow.workspaces.policy import is_permitted_workspace_path
from tests.memory.candidate_fixture import CandidateRunFixture
from tests.runtime.support import RuntimeFixture


NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
CORPUS = {
    "suite": MemoryDetails("Python test discovery", "Run unittest discover in backend.", "unittest"),
    "bundle": MemoryDetails("Windows portable package", "Exclude optional dependencies.", "distribution"),
    "resume": MemoryDetails("会话历史恢复", "重启后从最后一条消息继续。", "断点续接"),
}
# Each positive query has exactly one relevant experience.
CASES = (
    ("exact", "unittest", "suite"),
    ("exact", "Windows portable package", "bundle"),
    ("exact", "会话历史恢复", "resume"),
    ("keyword", "Run Python checks", "suite"),
    ("keyword", "Build a portable release", "bundle"),
    ("keyword", "请检查 断点续接 的行为", "resume"),
    ("paraphrase", "How do I execute the backend verification suite?", "suite"),
    ("paraphrase", "Shrink the standalone desktop archive", "bundle"),
    ("paraphrase", "重启后如何继续上次的对话", "resume"),
    ("continuous", "请检查会话历史恢复流程", "resume"),
    ("continuous", "断点续接的行为是否正确", "resume"),
    ("cross_language", "如何缩小便携版安装包", "bundle"),
    ("negative", "Change the editor font", None),
    ("negative", "Test the new font in a browser", None),
    ("negative", "Align the two browser windows", None),
)


HOLDOUT = (
    ("How does unittest find Python tests?", "suite"),
    ("Prepare the Windows distribution", "bundle"),
    ("会话历史恢复 需要哪些步骤", "resume"),
    ("Locate all backend unit checks", "suite"),
    ("Reduce the size of the standalone build", "bundle"),
    ("聊天记录在重新打开后怎么找回", "resume"),
    ("怎样让程序自动发现测试用例", "suite"),
    ("打包时不要包含可选依赖", "bundle"),
    ("Continue the conversation after restarting", "resume"),
    ("Package a Python library for PyPI", None),
    ("恢复误删的文件", None),
    ("Change the desktop wallpaper", None),
    ("Restore browser tabs after restarting", None),
    ("恢复数据库备份中的订单记录", None),
    ("如何删除所有聊天记录", None),
    ("Rename the Python virtual environment", None),
    ("Run a frontend accessibility test", None),
    ("如何自动发现局域网设备", None),
    ("Install Windows security updates", None),
    ("Sign the Android release package", None),
    ("给便携硬盘重新分区", None),
)


@unittest.skipUnless(os.name == "nt", "Requires rooted Windows file observations")
class RetrievalEvaluation(CandidateRunFixture, RuntimeFixture, unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).resolve().parents[2] / ".local"
        scratch.mkdir(exist_ok=True)
        with patch.object(tempfile, "tempdir", str(scratch)):
            self.setup_runtime()
        access = MemoryAccess(workspace_ids=frozenset({"eval_one", "eval_two"}))
        candidates = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=access, clock=lambda: NOW)
        versions = WorkspaceMemoryVersions(self.db, permitted=is_permitted_workspace_path)
        self.labels = {}
        for workspace in ("eval_one", "eval_two"):
            root = self.root / workspace
            root.mkdir()
            (root / "guide.txt").write_text("original", encoding="utf-8")
            identity = WindowsWorkspace(root).root_identity
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                           (workspace, workspace, str(root), f"{identity.volume}:{identity.file_id}", NOW.isoformat()))
                tx.commit()
            scope = MemoryScope("workspace", workspace)
            version = versions.capture(workspace, ("guide.txt",))
            for label, details in CORPUS.items():
                run_id = f"run_{workspace}_{label}"
                self.make_run(run_id, scope=scope)
                proposal = candidates.propose_from_run(scope=scope, run_id=run_id, version=version,
                    workspace_sha256=version.sha256, details=details, user_intent=True)
                saved = candidates.review(scope=scope, candidate_id=proposal.id, action="accept",
                    idempotency_key=run_id, user_intent=True, version=version)
                self.labels[saved.memory_id] = (workspace, label)
        self.source = WorkspaceExperienceSource(self.db, versions)
        self.planners = {
            enabled: AgentSourceService(self.scheduler, self.store,
                skill_sources=skill_registry(self.scheduler.database), catalog=self.catalog_manager.metadata,
                                        experiences=self.source if enabled else None)
            for enabled in (False, True)
        }

    def measure(self, enabled, query, *, available=2):
        content = query.encode()
        version = SourceVersion("trigger", "eval_one", 1, 1, sha256(content).hexdigest())
        trigger = AcquiredSource("run_eval", "trigger", version, content, "user")
        count = 0
        connect = self.db._connect

        def trace(statement):
            nonlocal count
            if not statement.startswith("--"):
                count += 1

        def traced(**kwargs):
            connection = connect(**kwargs)
            connection.set_trace_callback(trace)
            return connection

        with patch.object(self.db, "_connect", traced):
            start = perf_counter_ns()
            items = self.planners[enabled].recall_experiences(trigger, available=available, now=NOW)
            elapsed = (perf_counter_ns() - start) / 1e6
        hits = []
        for item in items:
            workspace, label = self.labels[item.memory_id]
            self.assertEqual((workspace, item.scope.id), ("eval_one", "eval_one"))
            hits.append(label)
        self.assertEqual(len(hits), len(set(hits)))
        if not enabled:
            self.assertEqual((hits, count), ([], 0))
        return hits, count, elapsed

    def test_paired_baseline(self):
        rows = []
        for pair in range(3):
            for group, query, expected in CASES:
                for enabled in ((False, True) if pair % 2 == 0 else (True, False)):
                    hits, count, elapsed = self.measure(enabled, query)
                    rows.append(dict(pair=pair, group=group, query=query, expected=expected,
                                     enabled=enabled, hits=hits, statements=count, ms=round(elapsed, 4)))
                    if enabled and group in ("exact", "keyword"):
                        self.assertEqual(hits, [expected])
        active = [row for row in rows if row["enabled"]]
        correct = sum(row["expected"] in row["hits"] for row in active)
        relevant = sum(row["expected"] is not None for row in active)
        returned = sum(len(row["hits"]) for row in active)
        summary = dict(correct=correct, relevant=relevant, returned=returned,
                       precision=correct / returned, recall=correct / relevant,
                       disabled_statements=sum(row["statements"] for row in rows if not row["enabled"]),
                       false_positive_queries=sum(row["expected"] is None and bool(row["hits"]) for row in active),
                       median_ms=median(row["ms"] for row in active),
                       statements=sum(row["statements"] for row in active))
        summary["groups"] = {}
        for name in sorted({row["group"] for row in active}):
            group_rows = [row for row in active if row["group"] == name]
            summary["groups"][name] = dict(
                queries=len(group_rows),
                correct_sets=sum(row["hits"] == ([row["expected"]] if row["expected"] else [])
                                 for row in group_rows),
            )
        self.assertEqual(summary["disabled_statements"], 0)
        for name in ("exact", "keyword"):
            self.assertEqual(summary["groups"][name]["correct_sets"], summary["groups"][name]["queries"])
        if __name__ == "__main__":
            print(json.dumps(dict(summary=summary, rows=rows), ensure_ascii=False, indent=2))

    def test_holdout_lexical_metrics(self):
        rows = []
        for query, expected in HOLDOUT:
            hits, statements, elapsed = self.measure(True, query)
            rows.append(dict(query=query, expected=expected, hits=hits, statements=statements,
                             elapsed_ms=round(elapsed, 4)))
        positives = [row for row in rows if row["expected"] is not None]
        negatives = [row for row in rows if row["expected"] is None]
        returned = sum(len(row["hits"]) for row in rows)
        correct = sum(row["expected"] in row["hits"] for row in positives)
        report = dict(queries=len(rows), positive_queries=len(positives), negative_queries=len(negatives),
                      correct_positive_queries=correct, returned=returned,
                      precision=correct / returned if returned else None,
                      recall=correct / len(positives),
                      negative_false_positive_queries=sum(bool(row["hits"]) for row in negatives),
                      median_ms=median(row["elapsed_ms"] for row in rows),
                      statements=sum(row["statements"] for row in rows), rows=rows)
        if __name__ == "__main__":
            print(json.dumps({"holdout_lexical": report}, ensure_ascii=False, indent=2))

    @unittest.skipUnless(os.getenv("DEVFLOW_TEST_MODEL_PATH") and os.getenv("DEVFLOW_MEMORY_VECTOR_RECALL") == "1",
                         "Opt-in experiment requires verified local model")
    def test_vector_experiment(self):
        from devflow.memory.vector_index import LanceMemoryIndex, VectorRecallExperiment
        from devflow.memory import MemoryService
        from devflow.tools.local_embeddings import LocalEmbeddings

        access = MemoryAccess(workspace_ids=frozenset({"eval_one"}))
        model = LocalEmbeddings(os.environ["DEVFLOW_TEST_MODEL_PATH"])
        index = LanceMemoryIndex(self.root, "eval_one", model)
        experiment = VectorRecallExperiment(self.source, index, access=access, enabled=True, clock=lambda: NOW)
        queries = tuple(query for _, query, _ in CASES)
        start = perf_counter_ns()
        self.assertEqual(asyncio.run(experiment.rebuild()), 3)
        rebuild_ms = (perf_counter_ns() - start) / 1e6
        start = perf_counter_ns()
        results = asyncio.run(experiment.search(queries))
        self.assertFalse(experiment.needs_rebuild)
        batch_ms = (perf_counter_ns()-start)/1e6
        rows = []
        for (group, query, expected), result in zip(CASES, results, strict=True):
            if result:
                self.assertEqual(self.labels[result.memory_id][0], "eval_one")
                self.assertEqual(result.selection_reason, "vector")
            lexical = self.measure(True, query, available=1)[0]
            hit = [self.labels[result.memory_id][1]] if result else []
            rows.append(dict(group=group, query=query, expected=expected,
                             vector=hit, lexical=lexical, combined=lexical or hit))
        summary = {mode: dict(correct=sum(r["expected"] in r[mode] for r in rows),
                              returned=sum(len(r[mode]) for r in rows))
                   for mode in ("lexical", "vector", "combined")}
        print(json.dumps(dict(rebuild_ms=rebuild_ms, batch_ms=batch_ms, summary=summary, rows=rows)))
        self.assertTrue(any(results))
        saved = next(item for item in results if item)
        memory = MemoryService(self.db, access=access, clock=lambda: NOW)
        memory.forget(scope=experiment.scope, memory_id=saved.memory_id, user_intent=True)
        self.assertNotIn(saved.memory_id, [r.memory_id for r in asyncio.run(experiment.search(queries)) if r])
        self.assertTrue(experiment.needs_rebuild)
        self.assertEqual(asyncio.run(experiment.rebuild()), 2)
        remaining = next(label for identifier, (workspace, label) in self.labels.items()
                         if workspace == "eval_one" and identifier != saved.memory_id)
        query = CORPUS[remaining].title
        with patch.object(index, "embed", side_effect=ImportError("offline")):
            fallback, = asyncio.run(experiment.search((query,)))
            self.assertEqual(fallback.selection_reason, "exact")
            self.assertTrue(experiment.needs_rebuild)

    @unittest.skipUnless(os.getenv("DEVFLOW_TEST_MODEL_PATH") and os.getenv("DEVFLOW_MEMORY_VECTOR_RECALL") == "1",
                         "Opt-in experiment requires verified local model")
    def test_vector_holdout(self):
        from devflow.memory.vector_index import LanceMemoryIndex, VectorRecallExperiment
        from devflow.tools.local_embeddings import LocalEmbeddings

        index = LanceMemoryIndex(self.root, "eval_one", LocalEmbeddings(os.environ["DEVFLOW_TEST_MODEL_PATH"]))
        experiment = VectorRecallExperiment(self.source, index, enabled=True, clock=lambda: NOW,
            access=MemoryAccess(workspace_ids=frozenset({"eval_one"})))

        async def evaluate():
            start = perf_counter_ns()
            self.assertEqual(await experiment.rebuild(), 3)
            timings = {"rebuild_ms": (perf_counter_ns() - start) / 1e6}
            queries = tuple(query for query, _ in HOLDOUT)
            start = perf_counter_ns()
            combined = await experiment.search(queries, lexical_first=True)
            timings["combined_batch_ms"] = (perf_counter_ns() - start) / 1e6
            self.assertFalse(experiment.needs_rebuild)
            rows = []
            for (query, expected), selected in zip(HOLDOUT, combined, strict=True):
                lexical, statements, lexical_ms = self.measure(True, query, available=1)
                start = perf_counter_ns()
                result, = await experiment.search((query,))
                elapsed = (perf_counter_ns() - start) / 1e6
                self.assertFalse(experiment.needs_rebuild)
                if result:
                    self.assertEqual(self.labels[result.memory_id][0], "eval_one")
                vector = [self.labels[result.memory_id][1]] if result else []
                if selected:
                    self.assertEqual(self.labels[selected.memory_id][0], "eval_one")
                actual = [self.labels[selected.memory_id][1]] if selected else []
                self.assertEqual(actual, lexical or vector)
                rows.append(dict(query=query, expected=expected, lexical=lexical, lexical_ms=lexical_ms,
                                 statements=statements, vector=vector, vector_ms=elapsed, combined=actual))
            with patch.object(index, "embed", side_effect=ImportError("offline")):
                start = perf_counter_ns()
                fallback, = await experiment.search(("unittest",))
                timings["fallback_ms"] = (perf_counter_ns() - start) / 1e6
                self.assertEqual(fallback.selection_reason, "exact")
            return rows, timings

        rows, timings = asyncio.run(evaluate())
        scores = {}
        negatives = [r for r in rows if r["expected"] is None]
        for mode in ("lexical", "vector", "combined"):
            correct = sum(r["expected"] in r[mode] for r in rows)
            returned = sum(len(r[mode]) for r in rows)
            scores[mode] = dict(correct=correct, returned=returned, precision=correct / returned if returned else None,
                                recall=correct / (len(rows) - len(negatives)),
                                false_positive_rate=sum(bool(r[mode]) for r in negatives) / len(negatives))
        print(json.dumps(dict(scores=scores, max_cosine_distance=index.max_cosine_distance, **timings,
                              top_k=1, negatives=len(negatives), positives=len(rows)-len(negatives),
                              lexical_median_ms=median(r["lexical_ms"] for r in rows),
                              median_ms=median(r["vector_ms"] for r in rows), rows=rows)))

    def test_vector_guards_without_optional_dependencies(self):
        from devflow.memory.vector_index import VectorRecallExperiment
        from unittest.mock import AsyncMock, Mock
        from devflow.memory import MemoryScopeError

        index = Mock(workspace_id="eval_one", embed=AsyncMock(return_value=[[1.0]]))
        access = MemoryAccess(workspace_ids=frozenset({"eval_one"}))
        with self.assertRaises(MemoryScopeError):
            VectorRecallExperiment(self.source, index, access=MemoryAccess(), enabled=True)
        disabled = VectorRecallExperiment(self.source, index, access=access)
        with patch.object(self.db, "snapshot", side_effect=AssertionError("Unexpected SQL")):
            self.assertEqual(asyncio.run(disabled.search(("unittest",))), [None])
            self.assertEqual(asyncio.run(disabled.rebuild()), 0)
            index.embed.assert_not_called()
        experiment = VectorRecallExperiment(self.source, index, access=access, enabled=True, clock=lambda: NOW)
        self.assertEqual(asyncio.run(experiment.rebuild()), 3)
        ids = {workspace: key for key, (workspace, label) in self.labels.items() if label == "suite"}
        index.rank.return_value = [ids["eval_two"]]
        self.assertEqual(asyncio.run(experiment.search(("unittest",))), [None])
        index.rank.return_value = [ids["eval_one"]]
        self.assertEqual(asyncio.run(experiment.search(("unittest",)))[0].selection_reason, "vector")
        (self.root / "eval_one" / "AGENTS.md").write_text("changed", encoding="utf-8")
        self.assertEqual(asyncio.run(experiment.search(("unittest",))), [None])

    def test_lexical_first_only_embeds_misses_and_drops_forgotten_matches(self):
        from unittest.mock import AsyncMock, Mock
        from devflow.memory import MemoryService
        from devflow.memory.vector_index import VectorRecallExperiment

        access = MemoryAccess(workspace_ids=frozenset({"eval_one"}))
        index = Mock(workspace_id="eval_one", embed=AsyncMock(return_value=[[1.0]] * 3))
        experiment = VectorRecallExperiment(self.source, index, access=access, enabled=True, clock=lambda: NOW)
        asyncio.run(experiment.rebuild())
        index.embed.reset_mock()
        saved, = asyncio.run(experiment.search(("unittest",), lexical_first=True))
        index.embed.assert_not_awaited()
        writer = MemoryService(self.db, access=access)

        async def forget_during_embedding(texts):
            await asyncio.to_thread(writer.forget, scope=experiment.scope, memory_id=saved.memory_id, user_intent=True)
            return [[1.0]]

        index.embed.side_effect = forget_during_embedding
        index.rank.return_value = [saved.memory_id]
        results = asyncio.run(experiment.search(("unittest", "unknown"), lexical_first=True))
        index.embed.assert_awaited_once_with(("unknown",))
        self.assertEqual(results, [None, None])

    def test_index_rejects_invalid_root_and_threshold(self):
        from unittest.mock import Mock
        from devflow.memory.vector_index import LanceMemoryIndex

        model = Mock(manifest={"dimensions": 1})
        for root in (Path("relative"), self.root / ".."):
            with self.assertRaises(ValueError):
                LanceMemoryIndex(root, "eval_one", model)
        with self.assertRaises(ValueError):
            LanceMemoryIndex(self.root, "eval_one", model, max_cosine_distance=float("nan"))
        index = LanceMemoryIndex(self.root, "eval_one", model)
        index.directory.parent.write_text("occupied", encoding="utf-8")
        with self.assertRaises(ValueError):
            index._checked_directory(create=False)

    def test_committed_changes_coalesce_and_failed_refresh_preserves_sqlite(self):
        from unittest.mock import AsyncMock, Mock
        from devflow.memory import MemoryService
        from devflow.memory.vector_index import VectorRecallExperiment, WorkspaceIndexUpdates

        access = MemoryAccess(workspace_ids=frozenset({"eval_one"}))
        index = Mock(workspace_id="eval_one", embed=AsyncMock(return_value=[[1.0]]))
        experiment = VectorRecallExperiment(self.source, index, access=access, enabled=True, clock=lambda: NOW)
        scope = experiment.scope
        ids = [key for key, (workspace, _) in self.labels.items() if workspace == scope.id]

        async def exercise():
            updates = WorkspaceIndexUpdates(experiment)
            memory = MemoryService(self.db, access=access, on_commit=updates.committed)
            started, release = asyncio.Event(), asyncio.Event()

            async def pause(texts):
                started.set()
                await release.wait()
                return [[1.0]] * len(texts)

            index.embed.side_effect = pause
            try:
                await asyncio.to_thread(memory.forget, scope=scope, memory_id=ids[0], user_intent=True)
                await asyncio.wait_for(started.wait(), 5)
                memory.forget(scope=scope, memory_id=ids[1], user_intent=True)
                memory.forget(scope=scope, memory_id=ids[1], user_intent=True)
            finally:
                release.set()
                await updates.close()
            self.assertEqual(index.embed.await_count, 2)
            index.publish.assert_called_once()
            self.assertEqual([item.memory_id for item in index.publish.call_args.args[0]], ids[2:])
            self.assertFalse(experiment.needs_rebuild)
            await asyncio.to_thread(updates.committed, scope)
            await updates.close()
            self.assertFalse(experiment.needs_rebuild)
            failed = WorkspaceIndexUpdates(experiment)
            index.publish.side_effect = OSError("unavailable")
            writer = MemoryService(self.db, access=access, on_commit=failed.committed)
            writer.forget(scope=scope, memory_id=ids[2], user_intent=True)
            await failed.close()
            self.assertTrue(experiment.needs_rebuild)
            self.assertEqual(memory.list(scope=scope), ())

        with self.assertLogs("devflow.memory.vector_index", level="WARNING"):
            asyncio.run(exercise())

    def test_planner_reconstruction_keeps_run_and_session_independent_of_recall(self):
        from contracts.validation import loads
        from devflow.agent.agent_documents import decode_agent_document
        from devflow.tools.validation import canonical_bytes
        from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
        from devflow.memory import MemoryService, ShortTermMemoryAssembler
        from devflow.runtime.agent_ledger import AgentLedger
        from devflow.runtime.agent_sources import _PREFIX
        from devflow.runtime.role_candidates import RoleCandidateService
        from devflow.runtime.runs import RunService
        from devflow.workspaces.service import WorkspaceRoot

        scope = MemoryScope("workspace", "eval_one")
        access = MemoryAccess(workspace_ids=frozenset({scope.id}))
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES (?,?,?,NULL,?)",
                       ("current", scope.id, "Inspection", NOW.isoformat()))
            tx.commit()
        self.service = RunService(self.db, self.catalog_manager.metadata,
            observe_root=lambda path: WorkspaceRoot(path, WindowsWorkspace(path).root_identity))
        run_id = self.new_run("current")["id"]
        identity = self.scheduler.schedule(run_id)
        sources = self.planners[False]
        roles = RoleCandidateService(self.scheduler, self.store,
            context=sources.role_context, source_check=sources.source_check)
        ledger = AgentLedger(self.scheduler, self.store, current_basis=sources.current_basis,
            source_check=sources.ledger_source_check, decision_check=roles.decision_check)
        requirements = PlanRequirements(frozenset({"inspect"}), (AcceptanceCriterion(
            "coherent", "semantic", "original_request"),), frozenset({"read_only"}), frozenset(), 3)
        ledger.configure(identity, requirements, LoopPolicy("basic", 1, 20, 3, 3, 3, 3, 3, 3))
        with self.db.snapshot() as reader:
            trigger_id = reader.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (run_id,)).fetchone()[0]
        versions = WorkspaceMemoryVersions(self.db, permitted=is_permitted_workspace_path)
        version = versions.capture(scope.id, ("guide.txt",))
        self.make_run("prior_inspection", scope=scope)
        candidates = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=access)
        proposal = candidates.propose_from_run(scope=scope, run_id="prior_inspection", version=version,
            workspace_sha256=version.sha256, user_intent=True,
            details=MemoryDetails("Inspect workspace", "Previously edited the guide."))
        saved = candidates.review(scope=scope, candidate_id=proposal.id, action="accept",
            idempotency_key="confirm_inspection", user_intent=True, version=version)

        def reconstruct(enabled):
            planner = AgentSourceService(self.scheduler, self.store,
                skill_sources=skill_registry(self.scheduler.database), catalog=self.catalog_manager.metadata,
                                         experiences=self.source if enabled else None)
            now = self.scheduler.clock()
            trigger = planner.acquire(run_id, trigger_id, kind="trigger", server_now=now)
            selected = planner.recall_experiences(trigger, available=1, now=now)
            state = planner.prepare_role_state(identity, "inspection", role="planner")
            unit = planner.prepare_unit(state, unit_id="state", ordinal=1, mandatory=True, server_now=now)
            working = loads(unit.messages[0]["message"]["content"].removeprefix(_PREFIX))
            snapshot = ShortTermMemoryAssembler(self.db, access=access).snapshot(session_id="current", run_id=run_id)
            return working, snapshot, selected

        working, snapshot, empty = reconstruct(False)
        self.assertEqual(empty, ())
        self.assertEqual(decode_agent_document(canonical_bytes(working["requirements"]),
                                               expected_type=PlanRequirements), requirements)
        self.assertEqual(working["evidence"], [])
        self.assertEqual(snapshot.selected_message_refs, (trigger_id,))
        for _ in range(3):
            self.assertEqual(reconstruct(False), (working, snapshot, ()))
            projected, recent, (item,) = reconstruct(True)
            self.assertEqual((projected, recent), (working, snapshot))
            self.assertEqual((item.memory_id, item.trust_label), (saved.memory_id, "reference_only"))
        from devflow.infrastructure.sqlite import SqliteDatabase
        reopened = SqliteDatabase(self.db.path)
        reopened.initialize()
        reopened_versions = WorkspaceMemoryVersions(reopened, permitted=is_permitted_workspace_path)
        reopened_source = WorkspaceExperienceSource(reopened, reopened_versions)
        recovered, = reopened_source.select(scope.id, "Inspect workspace", limit=1, now=NOW)
        self.assertEqual((recovered.memory_id, recovered.reference_version()),
                         (saved.memory_id, item.reference_version()))
        MemoryService(reopened, access=access).forget(scope=scope, memory_id=saved.memory_id, user_intent=True)
        self.assertEqual(reconstruct(True), (working, snapshot, ()))

    def test_rule_change_invalidates_selection(self):
        selected, = self.source.select("eval_one", "unittest", limit=2, now=NOW)
        (self.root / "eval_one" / "AGENTS.md").write_text("Updated rules", encoding="utf-8")
        self.assertEqual(self.source.select("eval_one", "unittest", limit=2, now=NOW), ())
        with self.db.snapshot() as reader:
            self.assertEqual(self.source.current(reader, "eval_one", (selected.reference_version().source_id,), now=NOW), {})


if __name__ == "__main__":
    unittest.main()
