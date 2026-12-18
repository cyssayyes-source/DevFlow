"""Validation source specialization retains ordinary and admitted preparation checks."""

import unittest

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.agent_sources import _PREFIX
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.validation_agent_sources import ValidationAgentSources
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_workspace_validation import example_scope


class ValidationAgentPreparationTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.policies = WorkspaceValidationPolicies(self.scheduler, self.store)
        self.policies.configure("one", (example_scope(),), expected_version=None, idempotency_key="validation")
        self.run = self.new_run()
        self.frozen = self.policies.freeze_run(self.run["id"])
        self.identity = self.scheduler.schedule(self.run["id"])
        self.sources = ValidationAgentSources(self.scheduler, self.store, skill_sources=skill_registry(self.scheduler.database),
            catalog=self.catalog_manager.metadata, validation_policies=self.policies)
        roles = RoleCandidateService(self.scheduler, self.store,
            context=self.sources.role_context, source_check=self.sources.source_check)
        ledger = AgentLedger(self.scheduler, self.store, current_basis=self.sources.current_basis,
            source_check=self.sources.ledger_source_check, decision_check=roles.decision_check)
        ledger.configure(self.identity, PlanRequirements(frozenset({"explain"}),
            (AcceptanceCriterion("coherent", "semantic", "original_request"),), frozenset(), frozenset(), 3),
            LoopPolicy("validation", 1, 20, 3, 3, 3, 3, 3, 3))

    def test_default_preparation_keeps_original_frozen_validation_requirements(self):
        original = self.sources.prepare_role_state(self.identity, "original", role="planner")
        state = loads(original.content)
        self.assertEqual(state["required_validation"]["policy_sha256"], self.frozen.policy_sha256)
        self.assertEqual([scope["scope_id"] for scope in state["required_validation"]["scopes"]], ["unit"])
        unit = self.sources.prepare_unit(original, unit_id="agent_state", ordinal=0,
                                         mandatory=True, server_now=self.scheduler.clock())
        memory = loads(unit.messages[0]["message"]["content"].removeprefix(_PREFIX))
        self.assertEqual(memory["required_validation"], state["required_validation"])
        self.policies.configure("one", (), expected_version=1, idempotency_key="later-policy")
        self.assertEqual(self.sources.prepare_role_state(self.identity, "original", role="planner"), original)

    def test_supplied_admission_reaches_both_checks_and_pause_still_refuses_new_work(self):
        calls = []

        def check(tx, identity):
            calls.append(identity)
            self.scheduler.admit(tx, identity)

        self.sources.prepare_role_state(self.identity, "admitted", role="planner", preparation_check=check)
        self.assertEqual(calls, [self.identity, self.identity])
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
        for key, options in (("default-paused", {}), ("checked-paused", {"preparation_check": check})):
            with self.subTest(key=key), self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                self.sources.prepare_role_state(self.identity, key, role="planner", **options)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_context_snapshots WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0], 1)
        self.assertEqual(calls, [self.identity] * 3)
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
