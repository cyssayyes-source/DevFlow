"""A real logical Run dispatches a registered Skill tool through its original Gateway."""

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.conversations.service import ConversationService
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.infrastructure.skills import SkillSourceStore
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.skills.loader import LocalSkillLoader
from devflow.skills.registry import SkillSourceRegistry
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_logical_execution_owner as logical
from tests.models.generic_fixtures import tool_response
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(__import__("os").name == "nt", "Uses the original Windows execution owner")
class LogicalSkillToolExecutionTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", False, False, False
    hold_close = False
    response = logical.LogicalExecutionOwnerTests.response
    wire_response = logical.LogicalExecutionOwnerTests.wire_response
    rows = logical.LogicalExecutionOwnerTests.rows
    durable = logical.LogicalExecutionOwnerTests.durable
    secret = logical.LogicalExecutionOwnerTests.secret
    drain_execution = logical.LogicalExecutionOwnerTests.drain_execution
    create_run = logical.LogicalExecutionOwnerTests.create_run
    transport = logical.LogicalExecutionOwnerTests.transport

    async def asyncSetUp(self):
        self._previous_tempdir = tempfile.tempdir
        tempfile.tempdir = str(Path(__file__).resolve().parents[2] / ".local")
        self.addCleanup(self.restore_tempdir)
        await logical.LogicalExecutionOwnerTests.asyncSetUp(self)

        self.other_run_id = self.run["id"]
        self.catalog_manager = NativeAgentCatalog(self.db, self.store)
        self.installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.catalog, self.bindings = self.installed.snapshot, self.installed.bindings
        with self.db.transaction() as tx:
            for tool in self.installed.tools.values():
                self.catalog_manager.metadata.set_availability(tx, tool, expected_revision=1,
                    status="enabled", evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()

        workspace_directory = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2] / ".local")
        self.addCleanup(workspace_directory.cleanup)
        self.repo = Path(workspace_directory.name) / "workspace"
        self.repo.mkdir()
        source_root = Path(workspace_directory.name) / "registered-skills"
        package = source_root / "repair"
        package.mkdir(parents=True)
        (package / "SKILL.md").write_bytes(
            b"---\nname: repair-tests\ndescription: Locate and repair failing tests\n---\nPrivate body sentinel.\n")
        self.source_registry = SkillSourceRegistry(SkillSourceStore(self.db))
        self.source_registry.register(source_id="user_skills", scope="user", workspace_id=None,
            root_path=str(source_root), created_at=self.now.isoformat())
        descriptor, = LocalSkillLoader("user_skills", source_root,
            WindowsWorkspace(source_root).root_identity).discover().descriptors
        self.skill_descriptor = descriptor
        self.skill_operation = "read_skill" if "read_skill" in self._testMethodName else "search_skills"

        tools = self.installed.tools
        self.skill_tool = tools[self.skill_operation]
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="Skill tool workspace", root=str(self.repo))
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=observe,
            health=self.health, patch_tools=tuple(tools[name] for name in ("apply_patch", "write_file", "edit_file")),
            process_tools=(tools["execute_process"],))
        document = self.profiled.document()
        document.update(tool_catalog=self.catalog,
            actor_tools=[{"provider_name": self.skill_operation, "tool": self.skill_tool}],
            capabilities=sorted({"workspace_read", "workspace_write", "process_execute"}))
        self.profiled = FrozenRunProfile(canonical_bytes(document))
        self.creation["execution_limits"]["max_loops"] = 8
        session = ConversationService(self.db).create_session(workspace_id=workspace["id"], title="Skill tool continuation")
        self.run = self.runs.create_profiled(session["id"], self.creation,
            idempotency_key="skill-" + self.skill_operation + "-run",
            profiles=TrustedRunProfiles((self.profiled,)))
        self.requests, self.http_requests, self.transports, self.credential_reads = [], [], [], []
        self.release_request = asyncio.Event()
        self.release_request.set()
        self.execution = None
        self.addAsyncCleanup(self.drain_execution)

    def restore_tempdir(self):
        tempfile.tempdir = self._previous_tempdir

    def construct(self, **kwargs):
        defaults = {"patch_binding": self.installed.patch_binding,
            "backend_factory": lambda verifier: WindowsExecutionBackend(verify_reservation=verifier),
            "process_binding": self.installed.process_binding, "text_bindings": self.installed.text_bindings,
            "observation_bindings": (*self.installed.observation_bindings, *self.installed.index_bindings,
                                     *self.installed.skill_bindings)}
        defaults.update(kwargs)
        return logical.LogicalExecutionOwnerTests.construct(self, **defaults)

    def build(self, **kwargs):
        self.execution = self.construct(**kwargs)
        return self.execution

    def response(self, spec, request):
        role = spec.document()["role"]
        if role == "actor" and not any(item[0] == "actor" for item in self.requests):
            self.requests.append((role, request))
            arguments = ({"query": "repair tests"} if self.skill_operation == "search_skills" else {
                "skill_id": self.skill_descriptor.skill_id,
                "expected_definition_hash": self.skill_descriptor.definition_hash})
            return self.wire_response(tool_response("openai", name=self.skill_operation,
                arguments=arguments, call_id="frozen_skill_call"))
        return logical.LogicalExecutionOwnerTests.response(self, spec, request)

    async def test_original_agent_tool_call_returns_frozen_metadata_and_reaches_formal_result(self):
        owner = self.build()
        driver = owner.start(self.run["id"])
        outcome = await asyncio.wait_for(driver.wait(), 360)

        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), repr(outcome))
        calls, mappings, groups = self.rows("tool_calls"), self.rows("role_tool_mappings"), self.rows("tool_group_results")
        self.assertEqual((len(calls), len(mappings), len(groups)), (1, 1, 1))
        self.assertEqual((calls[0]["status"], mappings[0]["provider_call_id"]), ("succeeded", "frozen_skill_call"))
        result = owner.tools.result(driver.identity, calls[0]["id"])
        self.assertTrue(result.adopted)
        material = loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))
        if self.skill_operation == "search_skills":
            self.assertEqual(material["data"]["entries"][0]["skill_id"], "user_skills:repair-tests")
            self.assertNotIn("content", material["data"]["entries"][0])
            self.assertNotIn(b"Private body sentinel", self.http_requests[0].content)
        else:
            self.assertIn("Private body sentinel", material["data"]["content"])

        continuation = loads(self.http_requests[2].content)
        tool_message, = [message for message in continuation["input"]
                          if message.get("type") == "function_call_output"]
        self.assertEqual(tool_message["call_id"], "frozen_skill_call")
        history = loads(loads(tool_message["output"])["content"])
        self.assertEqual(history["facts"]["data"], material)

        actor_requests = [request for role, request in self.requests if role == "actor"]
        self.assertTrue(actor_requests)

    async def test_original_agent_read_skill_call_returns_the_exact_frozen_body(self):
        await self.test_original_agent_tool_call_returns_frozen_metadata_and_reaches_formal_result()


if __name__ == "__main__":
    unittest.main()
