"""Admission decisions for durable native tool calls."""

import json
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.serialization import canonical_digest
from devflow.agent.state.ports import GraphIdentity
from devflow.application.tool_execution.admission import (
    validate_cancel_planned_call_basis,
    validate_tool_call_material,
    validate_tool_run_state,
)


class ToolAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tool = {"tool_id": "read_file", "version": 1, "definition_digest": "a" * 64}
        self.config = {
            "execution_policy_digest": "policy-digest",
            "catalog_owner_id": "owner",
            "tools": [{"tool": self.tool, "availability_revision": 3}],
        }
        self.request = {
            "identity": {"execution_epoch": 2, "graph_thread_id": "thread"},
            "based_input_seq": 4,
            "context_revision": 5,
            "tool": self.tool,
            "source_ref": {
                "artifact_id": "artifact",
                "sha256": "b" * 64,
                "size_bytes": 12,
                "classification": "restricted_raw",
            },
        }
        self.run = {
            "execution_epoch": 2,
            "worker_id": "worker",
            "graph_thread_id": "thread",
            "cancel_requested_at": None,
            "stop_reason": None,
            "status": "running",
            "received_input_seq": 4,
            "applied_input_seq": 4,
            "context_revision": 5,
            "blocking_approval_id": None,
            "blocking_question_id": None,
        }
        self.policy = {
            "config_hash": canonical_digest(self.config),
            "execution_policy_digest": "policy-digest",
        }
        self.source = {
            "content_hash": "b" * 64,
            "size": 12,
            "classification": "restricted_raw",
        }
        self.available = {
            "tool_ref": json.dumps(self.tool),
            "status": "enabled",
            "revision": 3,
        }

    def test_run_state_requires_current_context(self):
        validate_tool_run_state(
            self.request, self.run, reserved=False, worker_id="worker", claimed=False,
        )
        self.run["context_revision"] = 6
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SUPERSEDED"):
            validate_tool_run_state(
                self.request, self.run, reserved=False, worker_id="worker", claimed=False,
            )

    def test_reserved_call_requires_same_claimed_execution(self):
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
            validate_tool_run_state(
                self.request, self.run, reserved=True, worker_id="other", claimed=True,
            )
        self.run["status"] = "cancelling"
        with self.assertRaisesRegex(AdmissionDenied, "RUN_STOPPING"):
            validate_tool_run_state(
                self.request, self.run, reserved=True, worker_id="worker", claimed=True,
            )

    def test_material_requires_exact_policy_evidence_and_catalog_revision(self):
        validate_tool_call_material(
            self.request, self.config, policy=self.policy,
            source_artifact=self.source, available_tool=self.available,
        )
        self.available["revision"] = 4
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_AVAILABILITY_CHANGED"):
            validate_tool_call_material(
                self.request, self.config, policy=self.policy,
                source_artifact=self.source, available_tool=self.available,
            )

    def test_changed_policy_or_source_fails_closed(self):
        changed_policy = {**self.policy, "config_hash": "0" * 64}
        with self.assertRaisesRegex(AdmissionDenied, "POLICY_CHANGED"):
            validate_tool_call_material(
                self.request, self.config, policy=changed_policy,
                source_artifact=self.source, available_tool=self.available,
            )
        changed_source = {**self.source, "content_hash": "0" * 64}
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_SOURCE_INVALID"):
            validate_tool_call_material(
                self.request, self.config, policy=self.policy,
                source_artifact=changed_source, available_tool=self.available,
            )

    def test_cancel_requires_owned_unreserved_current_call(self):
        identity = GraphIdentity("run", "thread", 2, "graph", 1)
        row = {
            "request": json.dumps({"identity": {
                "run_id": "run", "graph_thread_id": "thread", "execution_epoch": 2,
                "graph_version": "graph", "state_schema_version": 1,
            }}),
            "current_worker": "worker",
            "worker_id": "worker",
            "current_epoch": 2,
            "reservation_id": None,
            "status": "planned",
        }
        validate_cancel_planned_call_basis(row, identity, worker_id="worker")
        row["reservation_id"] = "reservation"
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_NOT_STARTED_UNVERIFIED"):
            validate_cancel_planned_call_basis(row, identity, worker_id="worker")
