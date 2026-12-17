from dataclasses import asdict
from unittest import TestCase

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.state.ports import GraphIdentity, GraphPosition, TaskPosition
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.context.compaction_dispatch import require_compaction_origin
from devflow.context.builder import canonical_bytes


class CompactionDispatchPolicyTests(TestCase):
    def test_graph_origin_binds_worker_node_and_request_digest(self):
        identity = GraphIdentity("run", "thread", 1, "graph", 1)
        position = GraphPosition(
            identity,
            "checkpoint",
            ("request_once",),
            (TaskPosition("task", "request_once", "", "checkpoint"),),
            (),
            "boundary",
        )
        request = {"expected": loads(encode_graph_document(position))}
        row = dict(
            status="reserved",
            operation="advance",
            execution_epoch=1,
            worker_id="worker",
            request=canonical_bytes(request).decode(),
            request_hash=request_digest({"identity": asdict(identity), "operation": "advance", "request": request}),
        )
        self.assertEqual(
            require_compaction_origin(row, identity, "worker", node="request_once", expected=position), position
        )
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_GRAPH_ORIGIN_REQUIRED"):
            require_compaction_origin(row, identity, "other", node="request_once", expected=position)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_GRAPH_ORIGIN_REQUIRED"):
            require_compaction_origin(row, identity, "worker", node="other", expected=position)
        with self.assertRaisesRegex(StorageError, "COMPACTION_GRAPH_ORIGIN_CORRUPT"):
            require_compaction_origin(
                row | {"request_hash": "bad"}, identity, "worker", node="request_once", expected=position
            )
