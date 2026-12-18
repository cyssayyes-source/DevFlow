"""Read an actual historical Run after installing the current native catalog."""

from dataclasses import asdict
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
HISTORICAL_REF = "b1dcadeb41a1311973d5367e4c2569dd027179c1"
FACT_TABLES = ("runs", "run_configurations", "tool_calls", "tool_observations",
               "run_events", "budget_accounts", "workspace_claims", "artifacts")


def durable_rows(database):
    with database.snapshot() as connection:
        return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in FACT_TABLES}


def legacy_run(directory):
    from devflow.runtime import native_catalog
    from devflow.runtime.queries import RunQueries
    from tests.integration.test_readonly_gateway import GatewayFixture

    class HistoricalRun(GatewayFixture, unittest.IsolatedAsyncioTestCase):
        def setUp(self):
            # The parent owns this directory across the two separate interpreters.
            retained = SimpleNamespace(name=str(directory), cleanup=lambda: None)
            with patch("tests.integration.test_readonly_gateway.tempfile.TemporaryDirectory", return_value=retained):
                self.setup_gateway()

        async def test_export(self):
            self.assertEqual(native_catalog._VERSION, 4)
            self.assertTrue(Path(native_catalog.__file__).is_relative_to(Path.cwd()))
            queries = RunQueries(self.db)
            before = queries.snapshot(self.run["id"])
            results = []
            for call, operation, arguments in (
                ("read", "read_file", {"path": "hello.txt", "start_line": 1, "max_lines": 20}),
                ("list", "list_files", {"path": ".", "recursive": True, "max_entries": 20}),
                ("search", "search_text", {"path": "hello.txt", "query": "needle", "case_sensitive": True, "max_matches": 20}),
            ):
                result = await self.gateway.execute(self.prepare(call, operation, arguments))
                self.assertEqual(result.status, "succeeded")
                self.assertTrue(result.adopted)
                results.append(asdict(result))
            self.assertTrue(await self.gateway.wait_quiescent(self.identity))
            self.export = {"before": before, "after": queries.snapshot(self.run["id"]),
                "events": list(queries.events(self.run["id"], after_seq=0).events),
                "identity": asdict(self.identity), "tools": self.tools,
                "source": asdict(self.source.reference), "results": results,
                "durable": durable_rows(self.db),
                "artifacts": {item.name: hashlib.sha256(item.read_bytes()).hexdigest()
                              for item in (self.data / "artifacts").iterdir()}}

    case = HistoricalRun("test_export")
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2).run(unittest.TestSuite([case]))
    if not result.wasSuccessful():
        raise RuntimeError(output.getvalue())
    return case.export


def upgrade_and_read(directory, old, revision):
    from tests.support.run_queries import run_queries
    from devflow.api.observation import ObservationApi, parse_observation
    from devflow.infrastructure.artifacts import LocalArtifactStore
    from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
    from devflow.infrastructure.sqlite import SqliteDatabase
    from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
    from devflow.infrastructure.sqlite.instance import DataDirectoryLease
    from devflow.runtime.health import HealthGate
    from devflow.runtime.native_catalog import NativeReadCatalog
    from devflow.application.common.errors import AdmissionDenied
    from devflow.application.common.artifacts import ArtifactRef
    from devflow.application.runs.ports import GraphIdentity
    from devflow.runtime.runs import RunService
    from devflow.runtime.scheduler import RunScheduler
    from devflow.runtime.tools import ReadOnlyToolGateway
    from devflow.tools.readonly import ReadOnlyTools
    from devflow.tools.registry import ToolRegistry

    check = unittest.TestCase()
    data = directory / "data"
    with DataDirectoryLease(data) as lease:
        database = SqliteDatabase(data / "business.sqlite3")
        database.initialize()
        store = LocalArtifactStore(data / "artifacts", SqliteArtifactRegistry(database),
            catalog_registry=SqliteCatalogArtifactRegistry(database))
        catalog = NativeReadCatalog(database, store)
        installed = catalog.install(created_at="2026-12-06T02:00:00Z")
        check.assertEqual(installed.snapshot["version"], 18)
        # Migration 0046 adds a persisted status to runs that already exposed it in v4.
        expected = dict(old["durable"])
        expected["runs"] = [dict(row, validation_status="not_run") for row in expected["runs"]]
        check.assertEqual(durable_rows(database), expected)
        for name, digest in old["artifacts"].items():
            check.assertEqual(hashlib.sha256((data / "artifacts" / name).read_bytes()).hexdigest(), digest)

        def no_workspace(path):
            raise AssertionError("Reading historical facts must not inspect the workspace")

        health = HealthGate()
        health.finish_reconcile(0)
        scheduler = RunScheduler(database, health, lease, worker_id="history_reader")
        runs = RunService(database, catalog.metadata, observe_root=no_workspace)
        gateway = ReadOnlyToolGateway(scheduler, runs, catalog.metadata, store, bindings=installed.bindings)
        identity = GraphIdentity(**old["identity"])
        registry = ToolRegistry(catalog.metadata.read_artifact, catalog.metadata.availability)
        configuration = runs.configuration(identity.run_id)
        old_catalog = configuration["catalog"]
        refused = []
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No historical reexecution")), \
             patch.object(ReadOnlyTools, "list_files", side_effect=AssertionError("No historical reexecution")), \
             patch.object(ReadOnlyTools, "search_text", side_effect=AssertionError("No historical reexecution")):
            for result in old["results"]:
                check.assertEqual(asdict(gateway.result(identity, result["call_id"])), result)
                raw = result["result"]["data_ref"]
                check.assertEqual(hashlib.sha256(store.read_internal(ArtifactRef(**raw), run_id=identity.run_id)).hexdigest(), raw["sha256"])
            for operation, reference in old["tools"].items():
                registry.register(reference)
                check.assertEqual(registry.resolve(old_catalog, reference)["version"], 4)
                check.assertEqual(registry.availability(reference)["status"], "enabled")
                check.assertEqual(catalog.metadata.availability(installed.tools[operation])["status"], "disabled")
                with check.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                    gateway.prepare(identity, "new_" + operation, reference, {}, based_input_seq=0,
                        context_revision=0, source_ref=old["source"])
                refused.append(reference["tool_id"])

        queries = run_queries(SqliteDatabase(database.path))
        observation = ObservationApi(queries)
        request = parse_observation("GET", "/api/v2/runs/" + identity.run_id, "", None)
        reopened = json.loads(observation.response(request))
        check.assertEqual(reopened, old["after"])
        events = list(queries.events(identity.run_id, after_seq=0).events)
        check.assertEqual(events, old["events"])
        check.assertEqual(durable_rows(database), expected)
        return {"before": old["before"], "historical": old["after"], "reopened": reopened,
            "events": events, "refused": refused, "new_tools": installed.tools,
            "evidence": {"historical_commit": revision, "old_version": 4, "new_version": installed.snapshot["version"],
                "original_artifacts_verified": len(old["artifacts"]), "completed_calls": len(old["results"]),
                "durable_tables_preserved": list(FACT_TABLES), "historical_results_read_without_execution": True}}


def produce():
    revision = subprocess.run(["git", "rev-parse", HISTORICAL_REF + "^{commit}"], cwd=ROOT,
        capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="devflow-catalog-history-", dir=ROOT) as temporary:
        base = Path(temporary)
        archive, historical, state = base / "historical.tar", base / "source", base / "state"
        historical.mkdir()
        state.mkdir()
        subprocess.run(["git", "archive", "--format=tar", "--output", str(archive), revision,
            "backend", "contracts", "tests", "docs/design/reference"], cwd=ROOT, check=True, timeout=30,
            capture_output=True)
        with tarfile.open(archive) as source:
            source.extractall(historical, filter="data")
        child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--legacy", str(state)],
            cwd=historical, env={**os.environ, "PYTHONPATH": os.pathsep.join((str(historical / "backend/src"), str(historical))),
                                "PYTHONUTF8": "1"}, capture_output=True, text=True, encoding="utf-8", timeout=90)
        if child.returncode:
            raise RuntimeError(child.stderr)
        return upgrade_and_read(state, json.loads(child.stdout), revision)


if __name__ == "__main__":
    output = legacy_run(Path(sys.argv[2])) if len(sys.argv) == 3 and sys.argv[1] == "--legacy" else produce()
    print(json.dumps(output, ensure_ascii=True, allow_nan=False))
