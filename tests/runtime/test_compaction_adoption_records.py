"""Stored metadata corruption checks, without a live reader or adoption claim."""

from dataclasses import asdict, replace
from hashlib import sha256
import sqlite3
import unittest

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import request_digest
from devflow.runtime.compaction_adoption_records import load_adoption_record, segment_binding
from devflow.agent.state.compaction_link import StoppedCompactionLink
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition
from devflow.application.common.errors import StorageError
from tests.agent.test_compaction_link_documents import link_fixture
from tests.storage import test_sqlite as storage_support


class OriginalSegmentTests(unittest.TestCase):
    def setUp(self):
        self.link = link_fixture()
        self.identity = self.link.preparation.identity
        origin = GraphPosition(self.identity, "root-before", ("successor",), (
            TaskPosition("root-task", "successor", "", "root-before"),
            TaskPosition("prepare-task", "prepare_successor_step", "successor:root-task", "child-before"),
        ), (), "boundary")
        position = replace(origin, tasks=(origin.tasks[0],
            TaskPosition("adopt-task", "successor_adoption_gate", "successor:root-task", "child-after")))
        self.proof = StoppedCompactionLink(position, origin, self.link)
        self.drain = DrainEvidence(self.identity, True, True, 0, 0, position.checkpoint_id)
        request = {"expected": loads(encode_graph_document(origin))}
        self.segment = {"id": "original-segment", "run_id": self.identity.run_id,
            "execution_epoch": self.identity.execution_epoch, "worker_id": "original-worker",
            "operation": "advance", "status": "settled", "request": canonical_bytes(request).decode(),
            "request_hash": request_digest({"operation": "advance", "identity": asdict(self.identity), "request": request}),
            "position": encode_graph_document(position).decode(), "drain": encode_graph_document(self.drain).decode()}
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.addCleanup(self.connection.close)

    def row(self, changed=None):
        values = {**self.segment, **(changed or {})}
        query = "SELECT " + ",".join("? AS " + name for name in values)
        return self.connection.execute(query, tuple(values.values())).fetchone()

    def test_retains_encoded_original_documents_without_reading_a_latest_segment(self):
        result = segment_binding(self.row(), self.proof)
        self.assertEqual(result, {"id": "original-segment", "worker_id": "original-worker",
            "execution_epoch": 1, "request_hash": self.segment["request_hash"],
            "position_sha256": sha256(self.segment["position"].encode()).hexdigest(),
            "drain_sha256": sha256(self.segment["drain"].encode()).hexdigest()})
        self.assertNotEqual(result["position_sha256"], sha256(canonical_bytes(asdict(self.proof.position))).hexdigest())

    def test_rejects_changed_original_request_even_with_a_matching_new_digest(self):
        changed = loads(self.segment["request"])
        changed["intent"] = {"not_an_advance": True}
        digest = request_digest({"operation": "advance", "identity": asdict(self.identity), "request": changed})
        variants = (
            {"request": canonical_bytes(changed).decode(), "request_hash": digest},
            {"request_hash": "0" * 64}, {"operation": "resume"}, {"status": "unknown"},
            {"execution_epoch": 2}, {"run_id": "foreign-run"},
            {"position": encode_graph_document(replace(self.proof.position, checkpoint_id="changed", tasks=())).decode()},
        )
        for changed in variants:
            with self.subTest(changed=changed), self.assertRaisesRegex(StorageError, "COMPACTION_ADOPTION_CORRUPT"):
                segment_binding(self.row(changed), self.proof)

    def test_refuses_unverified_or_malformed_original_drain(self):
        variants = [encode_graph_document(value).decode() for value in (
            replace(self.drain, driver_stopped=False, writers_stopped=False),
            replace(self.drain, writers_stopped=False, pending_writes=1),
            replace(self.drain, write_failures=1), replace(self.drain, checkpoint_id="foreign"),
        )]
        variants.extend(("[]", '{"schema_version":1,"schema_version":1}', None))
        for value in variants:
            with self.subTest(drain=value), self.assertRaisesRegex(StorageError, "COMPACTION_ADOPTION_CORRUPT"):
                segment_binding(self.row({"drain": value}), self.proof)


class AdoptionReceiptIntegrityTests(unittest.TestCase):
    def test_an_orphan_receipt_is_corruption_not_an_unadopted_successor(self):
        fixture = storage_support.SqliteTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        link = link_fixture()
        identity, request = link.preparation.identity, link.successor.request
        with fixture.db.transaction() as tx:
            self.assertIsNone(load_adoption_record(tx, identity, request))
            tx.store_receipt("compaction_adoption:" + identity.run_id, request.request_id,
                {"original": True}, 201, {"original": True}, "2026-12-08T01:00:00Z")
            tx.commit()
        with fixture.db.transaction() as tx, self.assertRaisesRegex(StorageError, "COMPACTION_ADOPTION_CORRUPT"):
            load_adoption_record(tx, identity, request)


if __name__ == "__main__":
    unittest.main()
