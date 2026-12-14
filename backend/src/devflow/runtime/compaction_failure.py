"""Read original retired summary failures without granting fallback or a send."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_input import parse_compaction_input
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_attempts import require_compaction_preparation
from devflow.runtime.compaction_model import StoppedCompactionExchange
from devflow.runtime.compaction_records import require_compaction_record
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_retry import ModelRetryService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.agent.state.ports import GraphPosition
from devflow.runtime.ports.logical_model import PreparedLogicalModel
from devflow.application.common.errors import StorageError


CORRUPT = "COMPACTION_FAILURE_EVIDENCE_CORRUPT"
POLICY = "retired-summary-response-invalid.v1"


@dataclass(frozen=True, slots=True)
class InspectedCompactionFailure:
    proof: StoppedCompactionResult
    error_code: str
    request_bytes: bytes
    result_bytes: bytes
    response_ref: ArtifactRef | None
    retirement_ref: str
    evidence: bytes
    sha256: str


def _require(condition: bool) -> None:
    if not condition:
        raise StorageError(CORRUPT)


class StoppedCompactionFailure:
    """Keep the original stopped owner through SQL and artifact inspection.

    Only a terminal response-format failure is described by this policy.
    Unavailable, cancelled, retryable and source/control failures are refused.
    A result is historical evidence, not a durable fallback decision, capacity
    proof, adoption, permission to retry, or permission to resume the graph.
    """

    def __init__(self, coordinator: GraphCoordinator, runtime: AgentRuntimeService) -> None:
        self.exchange = StoppedCompactionExchange(coordinator, runtime)
        self.coordinator, self.runtime = coordinator, runtime

    def _retry(self, tx: SqliteUnitOfWork, proof: StoppedCompactionResult,
               preparation: PreparedLogicalModel, attempt_no: int) -> None:
        resolution = proof.retry_resolution
        if resolution is None:
            if attempt_no != 1:
                raise AdmissionDenied("COMPACTION_FAILURE_RETRY_PROOF_REQUIRED")
            return
        if (resolution.disposition != "ready" or resolution.identity != proof.position.identity
                or resolution.step != preparation.step):
            raise AdmissionDenied("COMPACTION_FAILURE_RETRY_PROOF_REQUIRED")
        retries = ModelRetryService(self.runtime.gateway, self.runtime.sources)
        _, previous, facts = retries._facts(tx, proof.position.identity, preparation.step, resolution.original_outcome)
        if previous["attempt_no"] + 1 != attempt_no:
            raise AdmissionDenied("COMPACTION_FAILURE_RETRY_PROOF_REQUIRED")
        current = retries._request(proof.position, preparation.step, resolution.original_outcome)
        retries._history(tx, current, facts)
        key = resolution.decision_ref.removeprefix("retry_decision_")
        row = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                         ("model_retry:" + previous["id"], key)).fetchone()
        _require(row is not None)
        assert row is not None
        _require(retries._prior(tx, loads(row[0])["request"], facts) == resolution)

    def _facts(self, proof: StoppedCompactionResult, *, transaction: SqliteUnitOfWork | None = None,
               ) -> dict[str, Any]:
        identity, outcome, prepared = proof.position.identity, proof.outcome, proof.preparation
        if (not isinstance(prepared, PreparedLogicalModel) or outcome is None
                or outcome.kind != "fault" or outcome.attempt_id is None
                or proof.position.next_nodes != ("compaction_result",)
                or outcome.model_step_id != prepared.step.model_step_id):
            raise AdmissionDenied("COMPACTION_FINAL_FAILURE_REQUIRED")
        runtime, gateway = self.runtime, self.runtime.gateway
        try:
            with (runtime.database.transaction() if transaction is None else nullcontext(transaction)) as tx:
                gateway._require_open(identity)
                step = gateway._read_step(tx, prepared.step)
                record, original_preparation = require_compaction_preparation(tx, runtime.scheduler, identity, step)
                if record.request != proof.request or original_preparation != prepared:
                    raise AdmissionDenied("COMPACTION_REQUEST_CHANGED")
                gateway._current(tx, identity, step, starting=True)
                attempt = tx.execute("SELECT * FROM model_attempts WHERE id=? AND run_id=? AND model_step_id=?",
                    (outcome.attempt_id, identity.run_id, step["id"])).fetchone()
                latest = tx.execute("SELECT id FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no DESC LIMIT 1",
                                    (step["id"],)).fetchone()
                if (attempt is None or latest is None or latest[0] != outcome.attempt_id
                        or step["status"] != "failed" or step["current_attempt_id"] is not None
                        or step["accepted_attempt_id"] is not None or step["response_ref"] is not None
                        or attempt["status"] != "failed" or attempt["retry_ref"] is not None
                        or attempt["retry_at"] is not None or attempt["local_finished_at"] is None
                        or attempt["started_at"] is None):
                    raise AdmissionDenied("COMPACTION_FINAL_FAILURE_REQUIRED")
                retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?",
                                        (attempt["local_retirement_ref"],)).fetchone()
                if (retirement is None or (retirement["attempt_id"], retirement["execution_epoch"], retirement["worker_id"],
                        retirement["request_task_done"], retirement["provider_closed"]) != (
                        attempt["id"], identity.execution_epoch, runtime.scheduler.worker_id, 1, 1)
                        or (attempt["execution_epoch"], attempt["worker_id"]) != (
                            identity.execution_epoch, runtime.scheduler.worker_id)
                        or tx.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL",
                                      (identity.run_id,)).fetchone() is not None):
                    raise AdmissionDenied("MODEL_RETIREMENT_UNVERIFIED")
                request, result = loads(attempt["request"]), loads(attempt["result"])
                validate_attempt_request(request)
                validate_attempt_result(result, request=request)
                original = loads(step["request"])
                fingerprint = request_digest({"request": original, "basis": loads(step["basis"]),
                    "role": step["role"], "schema": step["expected_output_schema"],
                    "bound": step["input_bound"], "counter": step["counter_version"]})
                original["expected_step_version"] = request["step"]["expected_step_version"]
                _require(fingerprint == step["request_hash"]
                    and canonical_bytes(request["step"]) == canonical_bytes(original)
                    and (request["attempt_id"], request["attempt_no"], request["request_id"], request["execution_epoch"]) ==
                        (attempt["id"], attempt["attempt_no"], attempt["request_id"], identity.execution_epoch)
                    and result["status"] == attempt["status"] and result["error_code"] == attempt["error_code"]
                    and (result["response_ref"]["artifact_id"] if result["response_ref"] else None) == attempt["response_ref"])
                if (result["error_code"] != outcome.error_code or outcome.error_code != "MODEL_RESPONSE_INVALID"
                        or result["response_complete"] is not False or result["continuation_ref"] is not None
                        or result["finish_reason"] != "error"):
                    raise AdmissionDenied("COMPACTION_FAILURE_NOT_ELIGIBLE")
                self._retry(tx, proof, prepared, attempt["attempt_no"])
                if result["response_ref"] is not None:
                    try:
                        gateway._artifact(tx, identity.run_id, result["response_ref"])
                    except AdmissionDenied as error:
                        raise StorageError(CORRUPT) from error
                initial = tx.execute("SELECT * FROM model_usage_evidence WHERE attempt_id=? AND evidence_id='initial'",
                                     (attempt["id"],)).fetchone()
                _require(initial is not None)
                assert initial is not None
                usage = canonical_bytes(result["usage"])
                _require(initial["revision"] == 1 and canonical_bytes(loads(initial["usage"])) == usage
                    and initial["usage_hash"] == sha256(usage).hexdigest()
                    and initial["charged_tokens"] == gateway._charge(result["usage"], attempt["reserved_tokens"]))
                return {"request": request, "result": result, "retirement": dict(retirement),
                    "initial_usage": dict(initial), "reserved_tokens": attempt["reserved_tokens"],
                    "step_request_hash": step["request_hash"], "registration_sha256": record.request_sha256,
                    "selection_sha256": record.selection_sha256}
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
            raise StorageError(CORRUPT) from error

    def _read(self, reference: ArtifactRef, *, run_id: str) -> bytes:
        content = self.runtime.sources.artifacts.read_internal(reference, run_id=run_id)
        if len(content) != reference.size_bytes or sha256(content).hexdigest() != reference.sha256:
            raise ArtifactIntegrityError("Original summary failure artifact differs")
        return content

    def _inspect(self, proof: StoppedCompactionResult) -> InspectedCompactionFailure:
        with self.exchange.material._operation():
            facts = self._facts(proof)
            identity = proof.position.identity
            with self.runtime.database.transaction() as tx:
                record = require_compaction_record(tx, identity, proof.request.summary_request)
            material = self.exchange.material.prepare_material(identity, proof.request.original_request,
                unit_ids=tuple(unit.unit_id for unit in record.selection.units))
            content = self._read(record.context.input_ref, run_id=identity.run_id)
            try:
                parse_compaction_input(protocol="model-attempt.v1", request=facts["request"], input_bytes=content,
                                       material=material.material, facts=material.facts)
            except ValueError as error:
                raise StorageError("COMPACTION_INPUT_CORRUPT") from error
            result = facts["result"]
            response_ref = ArtifactRef(**result["response_ref"]) if result["response_ref"] is not None else None
            if response_ref is not None:
                self._read(response_ref, run_id=identity.run_id)
            with self.runtime.database.transaction() as tx:
                if canonical_bytes(self._facts(proof, transaction=tx)) != canonical_bytes(facts):
                    raise AdmissionDenied("COMPACTION_RESULT_CHANGED")
                self.exchange.material.check_material(tx, material)
                if require_compaction_record(tx, identity, proof.request.summary_request) != record:
                    raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            evidence = canonical_bytes({"format": "devflow.compaction-failure-evidence.v1", "policy_id": POLICY,
                "proof": asdict(proof), "facts": facts, "material_sha256": material.sha256,
                "facts_sha256": material.data.facts_sha256, "summary_input_ref": asdict(record.context.input_ref),
                "response_ref": asdict(response_ref) if response_ref else None,
                "fallback_registered": False})
            return InspectedCompactionFailure(proof, result["error_code"], canonical_bytes(facts["request"]),
                canonical_bytes(result), response_ref, facts["retirement"]["id"], evidence, sha256(evidence).hexdigest())

    async def inspect(self, expected: GraphPosition) -> InspectedCompactionFailure:
        return await self.coordinator.at_compaction_result(expected, self._inspect)
