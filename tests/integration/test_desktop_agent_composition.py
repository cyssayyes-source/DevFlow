"""Explicit combined desktop composition with the original journals and owner."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
import unittest

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from tests.support.conversations import conversation_service
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_execution import DesktopExecutionOptions
from devflow.bootstrap import compose_desktop_execution
from devflow.runtime.desktop_profile_preset import build_desktop_agent_profile
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import SecretValue
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.models.generic_fixtures import tool_response
from tests.runtime.support import NOW, RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Actual original Windows owner, workspace and process backend")
class DesktopAgentCompositionTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        (self.workspace / "note.txt").write_bytes(b"before\n")
        self.observe = lambda value: WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=self.observe).create(name="Combined", root=str(self.workspace))
        self.session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Combined")["id"]
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        self.manager = NativeAgentCatalog(self.db, self.store)
        self.catalog = self.manager.install(created_at=NOW)
        self.profile = build_desktop_agent_profile(self.binding, model_id="offline", thinking=False,
            streaming=False, catalog=self.catalog)
        self.options = DesktopExecutionOptions(TrustedRunProfiles((self.profile,)), self.catalog.bindings,
            ApprovalRedactionPolicy("desktop_agent_test", 1), ModelProtocol.ATTEMPT_V1, self.catalog)
        self.execution = None
        self.requests = []
        self.addAsyncCleanup(self.drain)

    def enable(self):
        with self.db.transaction() as tx:
            for tool in self.catalog.tools.values():
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()

    def compose(self, options=None, **kwargs):
        return compose_desktop_execution(options or self.options,
            configurations=SqliteProviderConfigurations(self.db),
            skill_sources=skill_registry(self.db),
            backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier), database=self.db, health=self.health,
            lease=self.lease, store=self.store, protection=self.protection, saver=self.saver, probe=self.probe,
            observe_root=self.observe, instance_id="combined_original", http_transport_factory=self.transport, **kwargs)

    async def drain(self):
        if self.execution is not None:
            self.assertTrue(await asyncio.wait_for(self.execution.shutdown.finish("combined-cleanup"), 90))

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def request(self):
        model = self.profile.document()["model_binding"]["profile"]
        return {"contract_version": "logical-run.v1", "text": "Read, update and check note.txt",
            "execution_mode": "controlled_local", "model": {key: model[key]
                for key in ("provider_id", "model_id", "api_profile")} | {"configuration_ref": self.binding.config_id},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}

    def prepare(self):
        return self.execution.intents.prepare(self.session, self.request(), idempotency_key="combined-send",
            confirmation_scope="original-main-document")

    def confirm(self, intent):
        return self.execution.intents.confirm(intent.id, digest=intent.sha256,
            confirmation_scope="original-main-document", confirmation_id="original-main-send")

    def transport(self, spec):
        def handle(request):
            role = spec.document()["role"]
            self.requests.append((role, request))
            if role == "planner":
                payload = {"kind": "plan_proposal", "steps": [{"step_id": "update", "ordinal": 1,
                    "objective": "Read, update and check the exact file", "goal_ids": ["original_request"],
                    "depends_on": [], "required": True, "acceptance": [{"criterion_id": "request_addressed",
                        "kind": "semantic", "requirement_ref": "original_request"}], "constraints": [],
                    "capabilities": ["workspace_read", "workspace_write", "process_execute"]}]}
                response = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                    "status": "completed", "content": [{"type": "output_text", "text": canonical_bytes(payload).decode()}]}],
                    "usage": {"input_tokens": 13, "output_tokens": 7}}
            elif role == "actor" and len(self.requests) == 2:
                operations = (
                    ("read_file", {"path": "note.txt", "start_line": 1, "max_lines": 10}),
                    ("apply_patch", {"operations": [{"path": "note.txt", "operation": "modify",
                        "before": {"exists": True, "sha256": sha256(b"before\n").hexdigest()},
                        "patch": "--- a/note.txt\n+++ b/note.txt\n@@ -1 +1 @@\n-before\n+after\n"}]}),
                    ("execute_process", {"command": {"mode": "direct", "executable": sys.executable,
                        "argv": ["-I", "-c", "from pathlib import Path; print(Path('note.txt').read_text(), end='')"]},
                        "cwd": ".", "timeout_seconds": 5, "max_output_bytes": 4096}),
                )
                responses = [tool_response("openai", name=name, arguments=arguments, call_id="combined_" + name)
                    for name, arguments in operations]
                response = responses[0] | {"output": [part for item in responses for part in item["output"]]}
            else:
                raise AssertionError("No third model request is allowed")
            return httpx.Response(200, json=response)
        return httpx.MockTransport(handle)

    async def test_combined_catalog_requires_explicit_mode_and_exact_original_bindings(self):
        before = self.dump()
        with self.assertRaises(ValueError):
            replace(self.options, model_protocol=ModelProtocol.GENERIC_V2)
        with self.assertRaises(ValueError):
            replace(self.options, bindings=self.catalog.bindings[:2])
        with self.assertRaisesRegex(ValueError, "original registry"):
            self.compose(profile_registry=object())
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
            self.compose(replace(self.options, agent_catalog=None))
        changed = replace(self.catalog, process_binding=replace(self.catalog.process_binding,
            implementation_digest="0" * 64))
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_TOOL_BINDING_MISMATCH"):
            self.compose(replace(self.options, agent_catalog=changed))
        old = NativeReadCatalog(self.db, self.store).install(created_at=NOW)
        value = self.profile.document() | {"tool_catalog": old.snapshot}
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_TOOL_BINDING_MISMATCH"):
            self.compose(replace(self.options, profiles=TrustedRunProfiles((FrozenRunProfile(canonical_bytes(value)),))))
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.requests, [])

    async def test_composition_grants_no_availability_and_confirm_rechecks_revocation(self):
        self.execution = self.compose()
        owner = self.execution.owner
        self.assertIs(owner.runtime.tools.patch, owner.tools._patch)
        self.assertIs(owner.tools._process.runs, owner.runs)
        self.assertIs(owner.tools._patch.runs, owner.runs)
        before = self.dump()
        with self.assertRaisesRegex(RunCreationError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            self.prepare()
        self.assertEqual(self.dump(), before)
        self.enable()
        intent = self.prepare()
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.catalog.tools["apply_patch"], expected_revision=2,
                status="revoked", evidence_ref=self.catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(RunCreationError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            self.confirm(intent)
        self.assertEqual(self.dump(), before)
        self.assertEqual((owner._handles, owner.tools._process.backend._processes, self.requests), ({}, {}, []))

    async def test_last_actor_executes_all_three_original_tools_before_the_loop_limit(self):
        self.enable()
        self.execution = self.compose()
        owner = self.execution.owner
        intent = self.prepare()
        run = self.confirm(intent)
        owner._credential_store.install(intent.id, digest=intent.sha256, confirmation_scope="original-main-document",
            confirmation_id="original-main-send", secret=SecretValue("offline-combined-secret"))
        config = owner.runs.configuration(run["id"])
        self.assertEqual(config["catalog_owner_id"], "devflow_native_agent")
        self.assertEqual(config["catalog"], self.catalog.snapshot)
        tools = self.catalog.tools
        self.assertEqual(config["patch_tools"], [tools[name] for name in ("write_file", "edit_file", "apply_patch")])
        self.assertEqual(config["process_tools"], [tools["execute_process"]])
        self.assertEqual(self.requests, [])
        driver = owner.start_confirmed(run["id"])
        approvals = set()

        async def complete():
            while not driver._task.done():
                if driver.phase == "human_wait" and driver._turn_task is None:
                    wait = driver.position.waits[0]
                    if wait.binding.wait_id not in approvals:
                        approval = owner.human.get(driver.identity, wait.binding)
                        self.assertEqual((self.workspace / "note.txt").read_bytes(),
                            b"before\n" if not approvals else b"after\n")
                        owner.human.decide(driver.identity, wait.binding, {"decision": "approve",
                            "approval_revision": wait.binding.revision, "expected_approval_version": approval["version"],
                            "expected_run_version": owner.runs.get(run["id"])["version"]},
                            idempotency_key="approve_" + str(len(approvals)))
                        approvals.add(wait.binding.wait_id)
                        driver.notify()
                await asyncio.sleep(0.05)
            return await driver.wait()

        outcome = await asyncio.wait_for(complete(), 480)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(len(approvals), 2)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual((self.workspace / "note.txt").read_bytes(), b"after\n")
        with self.db.snapshot() as reader:
            calls = [dict(row) for row in reader.execute("SELECT * FROM tool_calls WHERE run_id=? ORDER BY rowid", (run["id"],))]
            process = dict(reader.execute("SELECT * FROM process_results WHERE call_id=?", (calls[-1]["id"],)).fetchone())
            self.assertEqual([(row["operation"], row["status"], row["adopted"]) for row in calls],
                [("read_file", "succeeded", 1), ("apply_patch", "succeeded", 1), ("execute_process", "succeeded", 1)])
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps").fetchone()[0], 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
        observation = loads(process["observation"])
        self.assertEqual((observation["tree_stopped"], observation["writers_drained"], process["disposed"]), (True, True, 1))
        artifact = SqliteArtifactRegistry(self.db).get_artifact(process["stdout_ref"])
        self.assertEqual(self.store.read_internal(artifact.reference, run_id=run["id"]), b"after\r\n")
        before = self.dump()
        for call in calls:
            self.assertIsNotNone(owner.tools.result(driver.identity, call["id"]))
        self.assertEqual(await driver.wait(), outcome)
        self.assertEqual(self.dump(), before)
        self.assertEqual(owner.runs.get(run["id"])["validation_status"], "not_run")
        self.assertTrue(await owner.release_terminal(run["id"]))


if __name__ == "__main__":
    unittest.main()
