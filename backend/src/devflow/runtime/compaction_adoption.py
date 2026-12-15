"""Conditionally adopt an original prepared successor at its stopped link."""

from collections.abc import Callable
from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.agent.compaction_link_documents import encode_compaction_link_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_adoption_records import (
    AdoptedSuccessor, CORRUPT, adoption_binding, adoption_command, load_adoption_record, segment_binding,
)
from devflow.runtime.compaction_successor_context import InspectedSuccessorContext, SuccessorContextVerifier
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import _ROLE_SCHEMAS
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_link import StoppedCompactionLink
from devflow.agent.state.ports import GraphPosition
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp


GraphCheck = Callable[[SqliteUnitOfWork], dict[str, Any]]


class CompactionAdoptionService:
    """Commit original link metadata; sending still requires its own live proof."""

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.coordinator, self.runtime = coordinator, runtime
        self.verifier = SuccessorContextVerifier(coordinator, runtime)

    def _open(self, proof: StoppedCompactionLink) -> None:
        identity = proof.position.identity
        state = self.coordinator._runs.get(identity)
        if self.coordinator._closed or state is None or state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        self.runtime.gateway._require_open(identity)

    def _current(self, tx: SqliteUnitOfWork, proof: StoppedCompactionLink,
                 inspected: InspectedSuccessorContext, check_graph: GraphCheck) -> tuple[dict[str, Any], sqlite3.Row]:
        self._open(proof)
        original_segment = check_graph(tx)
        identity, link = proof.position.identity, proof.link
        record = inspected.record
        if link.successor != record.successor:
            raise AdmissionDenied("COMPACTION_SUCCESSOR_CHANGED")
        self.verifier.inspector.material.selections._scope(tx, identity, link.successor.compaction.original_request)
        self.verifier.check_current(tx, inspected)
        gateway = self.runtime.gateway
        if gateway.logical_steps.prior(tx, identity, link.successor.request) != link.preparation:
            raise StorageError(CORRUPT)
        try:
            step = gateway._read_step(tx, link.preparation.step)
            request = loads(step["request"])
            bundle = loads(inspected.input_bytes)
            record.dispatch.check_prepared_step(request)
            if (gateway._basis(step) != record.basis
                    or canonical_bytes(request["context"]) != canonical_bytes(bundle["context"])
                    or request["expected_step_version"] != 1
                    or request["model_step_id"] != link.successor.request.request_id
                    or canonical_bytes(request["input_ref"]) != canonical_bytes(asdict(link.successor.input_ref))
                    or request["input_hash"] != link.successor.input_ref.sha256
                    or (step["input_bound"], step["counter_version"], step["expected_output_schema"]) != (
                        link.successor.measurement.input_tokens, link.successor.measurement.counter_version,
                        _ROLE_SCHEMAS[link.successor.request.role])):
                raise StorageError(CORRUPT)
        except (AdmissionDenied, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise StorageError(CORRUPT) from error
        row = tx.execute("SELECT config_snapshot FROM run_configurations WHERE run_id=?", (identity.run_id,)).fetchone()
        if row is None:
            raise StorageError(CORRUPT)
        gateway._check_tools(tx, request, loads(row[0]))
        segment = tx.execute("SELECT * FROM graph_segments WHERE id=?", (original_segment["segment_id"],)).fetchone()
        if segment is None:
            raise StorageError(CORRUPT)
        binding = segment_binding(segment, proof)
        if (binding["worker_id"] != self.runtime.scheduler.worker_id or any(
                binding[key] != original_segment[key] for key in ("request_hash", "position_sha256", "drain_sha256"))):
            raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
        return adoption_binding(proof, binding, step["request_hash"]), step

    def _commit(self, proof: StoppedCompactionLink, check_graph: GraphCheck) -> AdoptedSuccessor:
        identity, request = proof.position.identity, proof.link.successor.request
        self._open(proof)
        inspected = self.verifier.inspect(identity, request)
        with self.runtime.database.transaction() as tx:
            binding, step = self._current(tx, proof, inspected, check_graph)
            existing = load_adoption_record(tx, identity, request)
            encoded = canonical_bytes(binding)
            digest = sha256(encoded).hexdigest()
            if existing is not None:
                if existing.proof != proof or existing.binding_sha256 != digest:
                    raise StorageError(CORRUPT)
                return existing
            if (step["status"] != "prepared" or step["current_attempt_id"] is not None
                    or step["accepted_attempt_id"] is not None or step["response_ref"] is not None
                    or tx.execute("SELECT 1 FROM model_attempts WHERE model_step_id=? LIMIT 1",
                                  (step["id"],)).fetchone() is not None):
                raise AdmissionDenied("COMPACTION_SUCCESSOR_ALREADY_SENT")
            now = utc_timestamp(self.runtime.scheduler.clock())
            reference = "compaction_adoption_" + digest
            tx.execute("INSERT INTO compaction_adoptions VALUES(?,?,?,?,?,?,?,?)", (
                request.request_id, identity.run_id, step["id"], binding["segment"]["id"],
                sha256(encode_compaction_link_document(proof.link)).hexdigest(), encoded.decode(), digest, now))
            tx.store_receipt("compaction_adoption:" + identity.run_id, request.request_id,
                adoption_command(proof.link), 201,
                {"binding": binding, "sha256": digest, "adoption_ref": reference}, now)
            existing = load_adoption_record(tx, identity, request)
            if existing is None:
                raise StorageError(CORRUPT)
            self._open(proof)
            check_graph(tx)
            tx.commit()
            return existing

    def _adopt(self, proof: StoppedCompactionLink, check_graph: GraphCheck) -> AdoptedSuccessor:
        with self.verifier.inspector.material._operation():
            return self._commit(proof, check_graph)

    async def adopt(self, expected: GraphPosition) -> AdoptedSuccessor:
        return await self.coordinator.at_successor_link(expected, self._adopt)
