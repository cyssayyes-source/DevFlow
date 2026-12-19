"""Production service composition, native Windows read and both offline SDKs.

The explicit internal start is a trusted fixture capability. This does not
exercise public generation grants, installed execution or paid providers.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_execution_owner as owner_fixture
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.support import RuntimeFixture


class ExecutionReadContract(RuntimeFixture):
    native_read = True
    streaming = False
    result_wait_timeout = 900
    question_before_plan = False
    create_run = owner_fixture.ExecutionOwnerTests.create_run
    secret = owner_fixture.ExecutionOwnerTests.secret
    construct = owner_fixture.ExecutionOwnerTests.construct
    build = owner_fixture.ExecutionOwnerTests.build
    rows = owner_fixture.ExecutionOwnerTests.rows
    durable = owner_fixture.ExecutionOwnerTests.durable
    response = owner_fixture.ExecutionOwnerTests.response
    wire_response = owner_fixture.ExecutionOwnerTests.wire_response

    async def asyncSetUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        await owner_fixture.ExecutionOwnerTests.asyncSetUp(self)
        original = self.run
        self.repo = Path(workspace.name)
        def observe(value):
            return WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)

        registered = workspace_registration_service(self.db, observe_root=observe).create(name="native read", root=str(self.repo))
        self.session = conversation_service(self.db).create_session(
            workspace_id=registered["id"], title="Production native read")["id"]
        self.fixture_contents = b"first\nverified second\n"
        (self.repo / "hello.txt").write_bytes(self.fixture_contents)
        if self.provider_id == "deepseek":
            self.binding = ProviderBinding("execution_deepseek", 1, "deepseek",
                "deepseek.chat-completions.v1", "https://example.invalid/v1", "secret")
            SqliteProviderConfigurations(self.db).register(self.binding, expected_version=None)
            self.profile = {**self.profile, "provider_id": self.provider_id,
                            "api_profile": self.binding.api_profile}
            document = self.profiled.document()
            document["provider_binding"] = asdict(self.binding)
            document["model_binding"]["profile"] = self.profile
            document["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(self.profile)).hexdigest()
            self.profiled = FrozenRunProfile(canonical_bytes(document))
        self.run = self.create_run(self.profiled, self.provider_id + "-read")
        self.other_run_id = original["id"]

    def transport(self, spec):
        async def handle(request):
            self.http_requests.append(request)
            return self.response(spec, request)

        transport = CountedTransport(handle)
        self.transports.append(transport)
        return transport

    async def drain_execution(self):
        if self.execution is None:
            return
        # A test observation timeout never permits closing an owned live saver.
        while not await self.execution.stop_and_drain(timeout=60):
            await asyncio.sleep(0.05)

    def assert_original_replay(self, *, tool_roles=("planner", "actor")):
        continued = loads(self.requests[2][1].content)
        if self.provider_id == "openai":
            output = [item for item in continued["input"] if item.get("type") == "function_call_output"]
            calls = [item for item in continued["input"] if item.get("type") == "function_call"]
            self.assertEqual(len(output), 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["call_id"], "original_native_call")
            self.assertEqual(output[0]["call_id"], calls[0]["call_id"])
            self.assertIn("verified second", output[0]["output"])
        else:
            output = [item for item in continued["messages"] if item["role"] == "tool"]
            calls = [item for item in continued["messages"] if item.get("tool_calls")]
            self.assertEqual(len(output), 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["tool_calls"][0]["id"], "original_native_call")
            self.assertEqual(output[0]["tool_call_id"], calls[0]["tool_calls"][0]["id"])
            self.assertIn("verified second", output[0]["content"])
            self.assertEqual(calls[0]["reasoning_content"], "private fixture reasoning")
        for role, request in self.requests:
            body = loads(request.content)
            self.assertEqual(body["model"], self.profile["model_id"])
            self.assertIs(body["stream"], self.streaming)
            self.assertEqual(bool(body.get("tools")), role in tool_roles)

    async def test_original_native_read_and_continuation_reach_unique_formal_result(self):
        owner = self.build()
        self.assertEqual((self.requests, self.credential_reads), ([], []))
        self.assertEqual(self.runs.get(self.run["id"])["status"], "queued")
        self.assertEqual(self.rows("workspace_claims"), [])
        # Semantic ownership is independent of host-load timing; production
        # timers and exhaustion have their own real-clock consumers.
        with patch.object(owner.activity.ledger, "_clock", return_value=0):
            driver = owner.start(self.run["id"])
            self.assertIs(owner.start(self.run["id"]), driver)
            result = await asyncio.wait_for(driver.wait(), self.result_wait_timeout)
            self.assertEqual((result.status, result.reason), ("succeeded", None), repr(result))
            await asyncio.wait_for(driver.supervisor.wait(), 10)
            self.assertEqual([role for role, _ in self.requests],
                ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assert_original_replay()
            self.assertEqual((len(self.http_requests), len(self.credential_reads), len(self.transports)), (5, 5, 5))
            self.assertEqual([item.close_count for item in self.transports], [1] * 5)
            self.assertEqual(owner.models._checkpoint, owner.coordinator.verify_prepared_step)
            self.assertIs(owner.runtime.inputs, owner.coordinator._inputs)
            self.assertIs(owner.saver, self.saver)
            attempts, steps = self.rows("model_attempts"), self.rows("model_steps")
            self.assertEqual((len(attempts), len(steps)), (5, 5))
            self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"] is not None for row in attempts))
            self.assertEqual({row["accepted_attempt_id"] for row in steps}, {row["id"] for row in attempts})
            self.assertEqual({row["attempt_no"] for row in attempts}, {1})
            account = self.rows("budget_accounts")[0]
            self.assertEqual((account["model_attempts"], account["consumed_tokens"],
                account["reserved_tokens"], account["reserved_seconds"]), (5, 100, 0, 0))
            calls, mappings = self.rows("tool_calls"), self.rows("role_tool_mappings")
            self.assertEqual((len(calls), len(mappings)), (1, 1))
            self.assertEqual((calls[0]["status"], mappings[0]["provider_call_id"]), ("succeeded", "original_native_call"))
            self.assertEqual(mappings[0]["call_id"], calls[0]["id"])
            tool_result = owner.tools.result(driver.identity, calls[0]["id"])
            self.assertTrue(tool_result.adopted)
            material = loads(self.store.read_internal(ArtifactRef(**tool_result.result["data_ref"]), run_id=self.run["id"]))
            self.assertEqual(material["data"]["lines"], ["first", "verified second"])
            self.assertEqual((self.repo / "hello.txt").read_bytes(), self.fixture_contents)
            groups = self.rows("tool_group_results")
            replay = [row for row in self.rows("model_replay_sources") if row["group_ref"] is not None]
            self.assertEqual((len(groups), len(replay)), (1, 1))
            self.assertEqual((replay[0]["group_ref"], replay[0]["result_ref"]),
                (mappings[0]["group_ref"], groups[0]["evidence_ref"]))
            self.assertEqual(replay[0]["attempt_id"], mappings[0]["attempt_id"])
            observations = [row for row in self.rows("agent_loop_events") if loads(row["event"])["value"]["kind"] == "observation"]
            self.assertEqual(len(observations), 1)
            self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
            self.assertEqual(self.rows("workspace_claims"), [])
            messages = [row for row in self.rows("messages") if row["usage_class"] == "run_result"]
            self.assertEqual(len(messages), 1)
            self.assertEqual((messages[0]["role"], messages[0]["status"]), ("assistant", "final"))
            self.assertEqual(self.runs.get(self.run["id"])["result_message_id"], messages[0]["id"])
            self.assertEqual(self.store.read_projection(messages[0]["content_ref"], run_id=self.run["id"]), b"Requirement explained.")
            finished = [loads(row["payload"]) for row in self.rows("run_events") if row["type"] == "run.finished"]
            self.assertEqual(len(finished), 1)
            self.assertEqual((finished[0]["status"], finished[0]["validation_status"]), ("succeeded", "not_run"))
            self.assertEqual(len(self.rows("agent_completion_candidates")), 1)
            before = self.durable()
            self.assertIs(owner.start(self.run["id"]), driver)
            self.assertEqual(await driver.wait(), result)
            self.assertTrue(await owner.release_terminal(self.run["id"], timeout=60))
            self.assertEqual(self.durable(), before)
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_RUN_NOT_OWNED"):
                owner.get(self.run["id"])
            if self.other_run_id is not None:
                self.assertEqual(self.runs.get(self.other_run_id)["status"], "queued")


@unittest.skipUnless(os.name == "nt", "Uses the registered Windows root and workspace")
class OpenAIExecutionReadTests(ExecutionReadContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Uses the registered Windows root and workspace")
class DeepSeekExecutionReadTests(ExecutionReadContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


if __name__ == "__main__":
    unittest.main()
