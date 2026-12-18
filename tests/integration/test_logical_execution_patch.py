"""Explicit logical Owner, original approval and last-loop Windows patch."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.tools import NativeReadBinding
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_logical_execution_owner as logical
from tests.models.generic_fixtures import tool_response
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the original Windows owner and patch journal")
class LogicalExecutionPatchTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", False, False, False
    create_run = logical.LogicalExecutionOwnerTests.create_run
    build = logical.LogicalExecutionOwnerTests.build
    rows = logical.LogicalExecutionOwnerTests.rows
    durable = logical.LogicalExecutionOwnerTests.durable
    secret = logical.LogicalExecutionOwnerTests.secret
    wire_response = logical.LogicalExecutionOwnerTests.wire_response
    transport = logical.LogicalExecutionOwnerTests.transport
    drain_execution = logical.LogicalExecutionOwnerTests.drain_execution
    accounting = logical.LogicalExecutionOwnerTests.accounting
    assert_unstarted = logical.LogicalExecutionOwnerTests.assert_unstarted

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        await logical.LogicalExecutionOwnerTests.asyncSetUp(self)
        self.other_run_id = self.run["id"]
        self.repo = Path(directory.name)
        (self.repo / "note.txt").write_bytes(b"original\n")
        self.catalog_manager = NativePatchCatalog(self.db, self.store)
        installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.patch_binding, self.catalog, self.bindings = installed.binding, installed.snapshot, ()
        with self.db.transaction() as tx:
            self.catalog_manager.metadata.set_availability(tx, installed.tool, expected_revision=1,
                status="enabled", evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.observe = lambda value: WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=self.observe).create(name="Patch", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Original patch")
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=self.observe,
            health=self.health, patch_tools=(installed.tool,))
        document = self.profiled.document()
        document.update(profile_id="logical_patch_owner", tool_catalog=self.catalog,
            actor_tools=[{"provider_name": "apply_edit", "tool": installed.tool}],
            capabilities=["workspace_read", "workspace_write"])
        self.profiled = FrozenRunProfile(canonical_bytes(document))
        self.run = self.runs.create_profiled(session["id"], self.creation, idempotency_key="patch",
            profiles=TrustedRunProfiles((self.profiled,)))

    def construct(self, **kwargs):
        return logical.LogicalExecutionOwnerTests.construct(self,
            **({"patch_binding": self.patch_binding} | kwargs))

    def response(self, spec, request):
        if spec.document()["role"] != "actor":
            return logical.LogicalExecutionOwnerTests.response(self, spec, request)
        if any(role == "actor" for role, _ in self.requests):
            raise AssertionError("The original actor must finish without another request")
        self.requests.append(("actor", request))
        arguments = {"operations": [{"path": "note.txt", "operation": "modify",
            "before": {"exists": True, "sha256": sha256(b"original\n").hexdigest()},
            "patch": "--- a/note.txt\n+++ b/note.txt\n@@ -1 +1 @@\n-original\n+updated\n"}]}
        return self.wire_response(tool_response(self.provider_id, name="apply_edit",
            arguments=arguments, call_id="original_patch_call"))

    async def until(self, driver, condition):
        async with asyncio.timeout(240):
            while not condition():
                if driver._task.done():
                    self.fail("Original driver stopped before boundary: " + repr(driver._task.result()))
                await asyncio.sleep(0.01)

    async def test_patch_binding_requires_original_allowlist_and_explicit_logical_mode(self):
        before = self.durable()
        with self.assertRaisesRegex(ValueError, "logical execution owner"):
            self.construct(model_protocol=ModelProtocol.GENERIC_V2)
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.construct(bindings=(NativeReadBinding(self.patch_binding.tool, "read_file",
                self.patch_binding.handler_key, self.patch_binding.implementation_digest),))
        reviewed = self.runs
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=self.observe, health=self.health)
        try:
            with self.assertRaisesRegex(ValueError, "exact native patch binding"):
                self.construct()
        finally:
            self.runs = reviewed
        self.assertEqual(self.durable(), before)
        self.assert_unstarted()
        self.assertIsNone(self.scheduler.activity)

    async def test_missing_patch_binding_rejects_before_claim_or_graph(self):
        owner = self.build(patch_binding=None)
        before = self.durable()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
            owner.start(self.run["id"])
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_mismatched_patch_implementation_rejects_before_claim_or_graph(self):
        owner = self.build(patch_binding=replace(self.patch_binding, implementation_digest="0" * 64))
        before = self.durable()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_TOOL_BINDING_MISMATCH"):
            owner.start(self.run["id"])
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_last_actor_approval_pause_then_one_patch_precedes_model_loop_limit(self):
        owner = self.build()
        self.assertIs(owner.tools._patch, owner.runtime.tools.patch)
        self.assertIs(owner.tools._patch.scheduler, self.scheduler)
        self.assertIs(owner.tools._patch.runs, self.runs)
        self.assertIs(owner.tools._patch.store, self.store)
        self.assertEqual(self.catalog["version"], 16)
        self.release_request.set()
        routes, writes = [], []
        original_after = owner.runtime.after_wait
        original_write = WindowsWorkspace.write_file

        async def after_wait(*args):
            if not routes:
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                    idempotency_key="approved-pause", action="pause"))
            result = await original_after(*args)
            routes.append(result)
            return result

        def write(workspace, expected, content):
            writes.append(expected.path)
            return original_write(workspace, expected, content)

        with patch.object(owner.runtime, "after_wait", after_wait), \
                patch.object(WindowsWorkspace, "write_file", write), \
                patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")):
            driver = owner.start(self.run["id"])
            loop, watcher = driver._task, driver.supervisor._task
            await self.until(driver, lambda: driver.phase == "human_wait" and driver._turn_task is None)
            wait = driver.position.waits[0]
            approval = owner.human.get(driver.identity, wait.binding)
            self.assertEqual(writes, [])
            self.assertIsNone(self.rows("tool_calls")[0]["reservation_id"])
            self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
            decision = {"decision": "approve", "approval_revision": wait.binding.revision,
                "expected_approval_version": approval["version"],
                "expected_run_version": self.runs.get(self.run["id"])["version"]}
            receipt = owner.human.decide(driver.identity, wait.binding, decision, idempotency_key="approve-patch")
            driver.notify()
            await self.until(driver, lambda: self.runs.get(self.run["id"])["pause_status"] == "paused"
                and driver._turn_task is None)
            self.assertEqual(routes, ["paused"])
            self.assertEqual(driver.position.tasks[-1].node, "recheck_after_wait")
            self.assertEqual(self.rows("approvals")[0]["settled"], 1)
            self.assertIsNone(self.rows("tool_calls")[0]["reservation_id"])
            self.assertEqual(writes, [])
            self.assertEqual((self.repo / "note.txt").read_bytes(), b"original\n")
            with self.db.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 0)
            original = {name: self.rows(name) for name in ("approvals", "model_attempts", "role_tool_mappings")}
            self.scheduler.set_pause(PauseCommand(self.run["id"], 1, idempotency_key="continue-patch", action="continue"))
            driver.notify()
            result = await asyncio.wait_for(driver.wait(), 360)
        self.assertEqual((result.status, result.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"), repr(result))
        self.assertEqual(result.position.next_nodes, ("loop_limit_gate",))
        self.assertEqual(routes, ["paused", "proceed"])
        self.assertEqual(writes, ["note.txt"])
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"updated\n")
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual({name: self.rows(name) for name in original}, original)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (2, 2))
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 2)
        for attempt in attempts:
            request, response = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(response, request=request)
            self.assertEqual(attempt["status"], "completed")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        calls = self.rows("tool_calls")
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual((call["status"], call["adopted"], call["operation"]), ("succeeded", 1, "apply_patch"))
        self.assertIsNotNone(call["reservation_id"])
        self.assertEqual(self.rows("role_tool_mappings")[0]["provider_call_id"], "original_patch_call")
        self.assertEqual(len(self.rows("tool_group_results")), 1)
        with self.db.snapshot() as reader:
            files = reader.execute("SELECT * FROM file_changes WHERE change_set_id IN "
                "(SELECT id FROM change_sets WHERE run_id=?)", (self.run["id"],)).fetchall()
            authorizations = reader.execute("SELECT * FROM patch_authorizations WHERE call_id=?", (call["id"],)).fetchall()
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0]["status"], "applied")
            self.assertEqual(len(authorizations), 1)
            for key, expected in (("before_ref", b"original\n"), ("after_ref", b"updated\n")):
                record = SqliteArtifactRegistry(self.db).get_artifact(files[0][key])
                self.assertEqual(self.store.read_internal(record.reference, run_id=self.run["id"]), expected)
            self.assertEqual(tuple(reader.execute("SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?",
                (self.run["id"],)).fetchone()), (None, None))
        accounting = self.accounting()
        self.assertEqual((accounting["consumed"]["logical_steps"], accounting["consumed"]["model_attempts"],
                          accounting["consumed"]["tokens"]), (2, 2, 40))
        self.assertEqual(accounting["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(self.rows("agent_loop_states"), [])
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual(self.runs.get(self.run["id"])["validation_status"], "not_run")
        before = self.durable()
        self.assertEqual(owner.human.decide(driver.identity, wait.binding, decision, idempotency_key="approve-patch"), receipt)
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertEqual(await driver.wait(), result)
        self.assertEqual(owner.tools.result(driver.identity, call["id"]).status, "succeeded")
        self.assertTrue(await owner.release_terminal(self.run["id"], timeout=60))
        self.assertEqual(self.durable(), before)
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        self.assertEqual(self.runs.get(self.other_run_id)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
