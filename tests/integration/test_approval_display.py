"""Complete trusted display consumed by real patch wait, checkpoints and writes."""

from dataclasses import asdict
import os
import unittest

from contracts.approval_display_v1 import approval_display_from_json
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from tests.agent.test_human import compile_root
from tests.integration.test_patch_gateway import NOW, PatchFixture


@unittest.skipUnless(os.name == "nt", "Real Windows patch write and original approval required")
class TrustedApprovalDisplayIntegration(PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_patch(production_catalog=True)

    async def test_long_patch_display_consumes_original_approval_and_executes_original_bytes(self):
        new_line = "complete argument " + "x" * 5000
        arguments = self.arguments(paths=("one.txt",))
        arguments["operations"][0]["patch"] = "--- a/one.txt\n+++ b/one.txt\n@@ -1 +1 @@\n-original\n+" + new_line + "\n"
        prepared = self.prepare(arguments)
        raw = self.gateway.plan(prepared)
        service = ApprovalDisplayService(self.db, self.store, self.store,
            policy=ApprovalRedactionPolicy("approval-display-v1", 1))
        display = service.prepare(self.identity.run_id, raw.reference)
        self.assertEqual(display.arguments_display["mode"], "reference")
        with self.db.transaction() as tx:
            registered = service.register(tx, display, created_at=NOW)
            tx.commit()
        content = self.store.read_projection(registered["content_ref"]["artifact_id"], run_id=self.identity.run_id)
        envelope = approval_display_from_json(content)
        fields = {item["path"]: item["value"] for item in envelope["fields"]}
        self.assertEqual(fields["/operations/0/patch"]["value"], arguments["operations"][0]["patch"])
        review = {"tool_name": "apply_patch", "tool_version": 1, "arguments_hash": raw.reference.sha256,
            "arguments_display": registered, "cwd": ".",
            "execution_policy_digest": self.runs.configuration(self.run["id"])["execution_policy_digest"],
            "policy_summary": "Write the exact approved patch to the declared target.",
            "permissions": [{"capability": "filesystem_write", "scope": "paths", "paths": ["one.txt"],
                             "description": "Exact original patch target"}],
            "redaction_policy_version": display.redaction_policy_version}
        request = self.journal.stage_approval(self.human, self.identity, "patch", request_id="review_complete", review=review)
        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = GraphCoordinator(self.scheduler,
                lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
            initial = {"identity": asdict(self.identity), "wait_request": asdict(request),
                       "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
            position = await coordinator.start(self.identity, "start", initial)
            position = await coordinator.advance(position, "prepare")
            position = await coordinator.advance(position, "enter")
            binding = position.waits[0].binding
            approval = self.human.get(self.identity, binding)
            self.assertEqual(approval["review"], review)
            self.human.decide(self.identity, binding, {"decision": "approve", "approval_revision": binding.revision,
                "expected_approval_version": approval["version"],
                "expected_run_version": self.runs.get(self.run["id"])["version"]}, idempotency_key="approve")
            await coordinator.resume(position, "consume", self.human.pending_intent(self.identity, binding))
        outcome = await self.gateway.execute(prepared)
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual((self.repo / "one.txt").read_bytes(), (new_line + "\n").encode())
        self.assertEqual(envelope["arguments_hash"], raw.reference.sha256)


if __name__ == "__main__":
    unittest.main()
