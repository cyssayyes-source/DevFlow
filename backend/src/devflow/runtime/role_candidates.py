"""Mode-bound adopted role candidates and immutable native call identities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import hmac
import secrets
import sqlite3
from typing import Any, cast
from uuid import uuid4

from contracts.validation import loads
from contracts.model_attempt_v1 import encode_attempt_document, validate_agent_attempt_result
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import (
    AcceptanceCriterion, DecisionBasis, DecisionSource, PlanPointer, PlanRequirements,
    QuestionProposal, RoleDecision, require_current_basis,
)
from devflow.agent.role_output import role_output_schema
from devflow.agent.role_output_attempt import (
    PreparedAttemptRoleOutput, bind_attempt_role_output, prepare_attempt_role_output,
)
from devflow.agent.role_output_v2 import (
    PreparedGenericRoleOutput, bind_generic_role_output, decode_tool_candidate,
    prepare_generic_role_output,
)
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.models.documents_v2 import encode_model_document, validate_model_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelOutcome, ToolGroup
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRecord, ArtifactRef
from devflow.context.ports import Role
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.compaction_fallback_authority import fallback_for_step, require_fallback_preparation
from devflow.tools.validation import canonical_bytes


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _document(value: Any) -> Any:
    return loads(encode_agent_document(value))


@dataclass(frozen=True, slots=True)
class RoleCandidateContext:
    """Trusted facts for this exact original model step, never model arguments."""

    current_basis: DecisionBasis
    known_evidence_ids: frozenset[str]
    current_criteria: tuple[AcceptanceCriterion, ...] = ()
    plan_pointer: PlanPointer | None = None
    plan_requirements: PlanRequirements | None = None
    question_key: str | None = None

    def encoded(self) -> bytes:
        if (type(self.known_evidence_ids) is not frozenset
                or any(type(value) is not str for value in self.known_evidence_ids)
                or type(self.current_criteria) is not tuple):
            raise TypeError("Role context requires immutable trusted facts")
        return canonical_bytes({
            "current_basis": _document(self.current_basis),
            "known_evidence_ids": sorted(self.known_evidence_ids),
            "current_criteria": [_document(value) for value in self.current_criteria],
            "plan_pointer": None if self.plan_pointer is None else _document(self.plan_pointer),
            "plan_requirements": None if self.plan_requirements is None else _document(self.plan_requirements),
            "question_key": self.question_key,
        })

    @classmethod
    def from_bytes(cls, content: bytes) -> RoleCandidateContext:
        """Decode the original immutable context, never caller-provided authority."""
        value = loads(content)
        evidence = value["known_evidence_ids"]
        if (type(evidence) is not list or any(type(item) is not str for item in evidence)
                or len(set(evidence)) != len(evidence)):
            raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")

        def decode(document: Any, expected: type[Any]) -> Any:
            return decode_agent_document(canonical_bytes(document), expected_type=expected)

        context = cls(decode(value["current_basis"], DecisionBasis), frozenset(evidence),
            tuple(decode(item, AcceptanceCriterion) for item in value["current_criteria"]),
            None if value["plan_pointer"] is None else decode(value["plan_pointer"], PlanPointer),
            None if value["plan_requirements"] is None else decode(value["plan_requirements"], PlanRequirements),
            value["question_key"])
        if context.encoded() != content:
            raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")
        return context


@dataclass(frozen=True, slots=True)
class ToolCallMapping:
    call_id: str
    group_ref: str
    source: DecisionSource
    ordinal: int
    provider_call_id: str
    provider_name: str
    _document: bytes = field(repr=False)
    _scope: bytes = field(repr=False)

    @property
    def invocation(self) -> dict[str, Any]:
        return cast(dict[str, Any], loads(self._document)["invocation"])

    @property
    def scope(self) -> dict[str, Any]:
        """Original model profile, catalog and exposure; every access is a copy."""
        return cast(dict[str, Any], loads(self._scope))


@dataclass(frozen=True, slots=True)
class PreparedRoleCandidate:
    identity: GraphIdentity
    source: DecisionSource
    output: PreparedGenericRoleOutput | PreparedAttemptRoleOutput
    candidate: ArtifactRecord
    group: ArtifactRecord | None
    group_document: bytes | None = field(repr=False)
    decision_document: bytes = field(repr=False)
    adoption_hash: str
    trusted_context: bytes = field(repr=False)
    _issuer: object = field(repr=False, compare=False)
    _proof: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Adoption:
    source: DecisionSource
    role: Role
    expected_schema: str
    request: bytes
    response: ArtifactRef
    digest: str
    context: RoleCandidateContext
    attempt_protocol: bool


class RoleCandidateService:
    """Publishes outside UoW, then registers against current authoritative facts.

    Both callbacks are mandatory trusted database-only capabilities. An accepted
    response is not authorization for a tool or proof of machine acceptance.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 context: Callable[[SqliteUnitOfWork, GraphIdentity, DecisionSource], RoleCandidateContext],
                 source_check: Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None],
                 question_source_check: Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None] | None = None) -> None:
        if not callable(context) or not callable(source_check):
            raise TypeError("Trusted role context and source verifier are required")
        self.scheduler, self.database, self.store = scheduler, scheduler.database, store
        self.registry = SqliteArtifactRegistry(self.database)
        self._context, self._sources = context, source_check
        self._question_sources = question_source_check
        self._issuer, self._key = object(), secrets.token_bytes(32)

    def _identity(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None or (row["execution_epoch"], row["worker_id"], row["graph_thread_id"],
                row["graph_version"], row["state_schema_version"]) != (identity.execution_epoch,
                self.scheduler.worker_id, identity.graph_thread_id, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("ROLE_IDENTITY_CONFLICT")
        return cast(sqlite3.Row, row)

    def _adoption(self, tx: SqliteUnitOfWork, identity: GraphIdentity, step_id: str, *,
                  original_context: RoleCandidateContext | None = None) -> _Adoption:
        run = self._identity(tx, identity)
        if original_context is None:
            self.scheduler.require_ready()
            self.scheduler._admit(tx, identity)
        row = tx.execute(
            "SELECT s.*,a.request AS attempt_request,a.status AS attempt_status,"
            "a.response_ref AS attempt_response,a.result,a.execution_epoch AS attempt_epoch,"
            "a.attempt_no AS attempt_no,a.request_id AS attempt_request_id,"
            "a.worker_id AS attempt_worker,a.local_finished_at,r.id AS retirement_ref,"
            "r.execution_epoch AS retirement_epoch,r.worker_id AS retirement_worker,"
            "r.request_task_done,r.provider_closed FROM model_steps s "
            "JOIN model_attempts a ON a.id=s.accepted_attempt_id "
            "LEFT JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id "
            "WHERE s.id=? AND s.run_id=?", (step_id, identity.run_id)).fetchone()
        if (row is None or row["status"] != "completed" or row["attempt_status"] != "completed"
                or row["response_ref"] != row["attempt_response"] or row["retirement_ref"] is None
                or row["local_finished_at"] is None or row["request_task_done"] != 1 or row["provider_closed"] != 1
                or row["attempt_epoch"] != identity.execution_epoch
                or row["attempt_worker"] != self.scheduler.worker_id
                or (row["attempt_epoch"], row["attempt_worker"]) != (row["retirement_epoch"], row["retirement_worker"])):
            raise AdmissionDenied("ROLE_MODEL_ADOPTION_REQUIRED")
        if fallback_for_step(tx, identity, row) is not None:
            require_fallback_preparation(tx, self.scheduler, identity, row,
                current_owner=original_context is None)
        request, result, step = loads(row["attempt_request"]), loads(row["result"]), loads(row["request"])
        protocol = request.get("contract_version")
        if protocol not in {"model.v2", "model-attempt.v1"} or step.get("contract_version") != "model.v2":
            raise AdmissionDenied("ROLE_MODEL_PROTOCOL_UNSUPPORTED")
        attempt_protocol = protocol == "model-attempt.v1"
        if (read_run_limits(tx, identity.run_id).mode == "loop_only.v1") != attempt_protocol:
            raise AdmissionDenied("ROLE_MODEL_PROTOCOL_UNSUPPORTED")
        if attempt_protocol:
            request_bytes = encode_attempt_document("ModelAttemptRequest", request)
            validate_agent_attempt_result(result, request=request)
        else:
            request_bytes = encode_model_document("ModelAttemptRequest", request)
            validate_model_document("ModelAttemptResult", result, request=request)
        role = cast(Role, row["role"])
        # A retry reserves a later step version while retaining the original input.
        step["expected_step_version"] = request["step"]["expected_step_version"]
        if (request["step"] != step or request["attempt_id"] != row["accepted_attempt_id"]
                or request["attempt_no"] != row["attempt_no"] or request["request_id"] != row["attempt_request_id"]
                or request["execution_epoch"] != row["attempt_epoch"]
                or step["model_step_id"] != step_id or step["role"] != role
                or result["status"] != "completed" or not result["response_complete"]
                or row["expected_output_schema"] != role_output_schema(role)):
            raise AdmissionDenied("ROLE_MODEL_ADOPTION_MISMATCH")
        basis = cast(DecisionBasis, decode_agent_document(row["basis"].encode(), expected_type=DecisionBasis))
        source = DecisionSource(basis, step_id, row["accepted_attempt_id"], row["response_ref"])
        if basis.run_id != identity.run_id or basis.execution_epoch != identity.execution_epoch:
            raise AdmissionDenied("ROLE_CONTEXT_SUPERSEDED")
        if original_context is None:
            if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
                    basis.applied_input_seq, basis.applied_input_seq, basis.context_revision):
                raise AdmissionDenied("ROLE_CONTEXT_SUPERSEDED")
            self._sources(tx, basis, self.scheduler.clock())
            context = self._context(tx, identity, source)
        else:
            context = original_context
        if type(context) is not RoleCandidateContext:
            raise TypeError("Trusted context resolver returned an invalid value")
        context.encoded()
        require_current_basis(basis, context.current_basis)
        reference = ArtifactRef(**result["response_ref"])
        if reference.artifact_id != source.response_ref:
            raise AdmissionDenied("ROLE_MODEL_ADOPTION_MISMATCH")
        self._registered_artifact(tx, identity.run_id, reference)
        digest = _hash(canonical_bytes({"source": _document(source), "role": role,
            "schema": row["expected_output_schema"], "request": request, "result": result,
            "retirement_ref": row["retirement_ref"], "response": asdict(reference)}))
        return _Adoption(source, role, row["expected_output_schema"], request_bytes, reference, digest, context, attempt_protocol)

    def _original(self, tx: SqliteUnitOfWork, identity: GraphIdentity, row: sqlite3.Row) -> PreparedRoleCandidate:
        context = RoleCandidateContext.from_bytes(row["trusted_context"].encode())
        adopted = self._adoption(tx, identity, row["model_step_id"], original_context=context)
        return self._stored(tx, identity, adopted, row)

    @staticmethod
    def _outcome(outcome: ModelOutcome, source: DecisionSource) -> None:
        if outcome.kind != "accepted" or (outcome.model_step_id, outcome.attempt_id, outcome.response_ref) != (
                source.model_step_id, source.attempt_id, source.response_ref):
            raise AdmissionDenied("ROLE_MODEL_ADOPTION_MISMATCH")

    @staticmethod
    def _registered_artifact(tx: SqliteUnitOfWork, run_id: str, reference: ArtifactRef,
                             *, kind: str | None = None) -> None:
        row = tx.execute("SELECT run_id,content_hash,size,classification,kind FROM artifacts WHERE id=?",
                         (reference.artifact_id,)).fetchone()
        if (row is None or tuple(row)[:4] != (run_id, reference.sha256, reference.size_bytes, "restricted_raw")
                or reference.classification != "restricted_raw" or (kind is not None and row["kind"] != kind)):
            raise AdmissionDenied("ROLE_ARTIFACT_BINDING_MISMATCH")

    @staticmethod
    def _record(tx: SqliteUnitOfWork, artifact_id: str) -> ArtifactRecord:
        row = tx.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
        if row is None or row["classification"] != "restricted_raw":
            raise AdmissionDenied("ROLE_ARTIFACT_BINDING_MISMATCH")
        return ArtifactRecord(row["run_id"], ArtifactRef(row["id"], row["content_hash"], row["size"], "restricted_raw"))

    def _proof(self, prepared: PreparedRoleCandidate) -> bytes:
        value = {"identity": asdict(prepared.identity), "source": _document(prepared.source),
            "output": {"role": prepared.output.role, "kind": prepared.output.kind,
                "sha256": prepared.output.sha256, "content_hash": _hash(prepared.output.content),
                "source_sha256": prepared.output.source_sha256, "request_sha256": prepared.output.request_sha256,
                "response_sha256": prepared.output.response_sha256},
            "candidate": asdict(prepared.candidate), "group": None if prepared.group is None else asdict(prepared.group),
            "group_document": None if prepared.group_document is None else _hash(prepared.group_document),
            "decision": _hash(prepared.decision_document), "adoption": prepared.adoption_hash,
            "context": _hash(prepared.trusted_context)}
        return hmac.digest(self._key, canonical_bytes(value), "sha256")

    def _seal(self, identity: GraphIdentity, adopted: _Adoption,
              output: PreparedGenericRoleOutput | PreparedAttemptRoleOutput,
              candidate: ArtifactRecord, group: ArtifactRecord | None, group_document: bytes | None,
              decision: bytes) -> PreparedRoleCandidate:
        values = (identity, adopted.source, output, candidate, group, group_document, decision,
                  adopted.digest, adopted.context.encoded(), self._issuer)
        unsealed = PreparedRoleCandidate(*values, b"")
        return PreparedRoleCandidate(*values, self._proof(unsealed))

    @staticmethod
    def _mapping_document(source: DecisionSource, candidate: ArtifactRef,
                          content: bytes, call_ids: tuple[str, ...]) -> bytes:
        output = decode_tool_candidate(content)["model_output"]
        original = output["message"]["message"]["tool_calls"]
        if len(original) != len(call_ids) or len(set(call_ids)) != len(call_ids):
            raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
        calls = [{"call_id": call_id, "ordinal": ordinal, **call}
                 for ordinal, (call_id, call) in enumerate(zip(call_ids, original, strict=True))]
        return canonical_bytes({"format": "devflow.native-call-group.v1", "source": _document(source),
            "candidate_ref": asdict(candidate), "scope": {key: output[key] for key in (
                "contract_version", "context", "model_profile", "model_step_id", "attempt_id",
                "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}, "calls": calls})

    @staticmethod
    def _group(group: ArtifactRecord | None, content: bytes | None) -> ToolGroup | None:
        if group is None and content is None:
            return None
        if group is None or content is None:
            raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
        return ToolGroup(group.reference.artifact_id, tuple(call["call_id"] for call in loads(content)["calls"]))

    def prepare(self, identity: GraphIdentity, outcome: ModelOutcome) -> PreparedRoleCandidate:
        if outcome.kind != "accepted":
            raise AdmissionDenied("ROLE_MODEL_ADOPTION_REQUIRED")
        with self.database.transaction() as tx:
            prior = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (outcome.model_step_id,)).fetchone()
            if prior is not None:
                saved = self._original(tx, identity, prior)
                self._outcome(outcome, saved.source)
                return saved
            adopted = self._adoption(tx, identity, outcome.model_step_id)
            self._outcome(outcome, adopted.source)
        response = self.store.read_internal(adopted.response, run_id=identity.run_id)
        context = adopted.context
        prepare_output = prepare_attempt_role_output if adopted.attempt_protocol else prepare_generic_role_output
        output = prepare_output(role=adopted.role, expected_schema=adopted.expected_schema,
            source=adopted.source, current_basis=context.current_basis, request=loads(adopted.request),
            response_ref=asdict(adopted.response), response_bytes=response,
            known_evidence_ids=context.known_evidence_ids, current_criteria=context.current_criteria,
            plan_pointer=context.plan_pointer, plan_requirements=context.plan_requirements, question_key=context.question_key)
        candidate = self.store.publish_raw(identity.run_id, output.content)
        self._publication(candidate, identity.run_id, output.content)
        group_record, group_document = None, None
        if output.kind == "tool_calls":
            calls = decode_tool_candidate(output.content)["model_output"]["message"]["message"]["tool_calls"]
            call_ids = tuple(f"call_{uuid4().hex}" for _ in calls)
            group_document = self._mapping_document(adopted.source, candidate.reference, output.content, call_ids)
            group_record = self.store.publish_raw(identity.run_id, group_document)
            self._publication(group_record, identity.run_id, group_document)
        decision = self._bind(output, registered_ref=asdict(candidate.reference),
            source=adopted.source, tool_group=self._group(group_record, group_document))
        return self._seal(identity, adopted, output, candidate, group_record, group_document,
                          encode_agent_document(decision, role=adopted.role))

    @staticmethod
    def _bind(output: PreparedGenericRoleOutput | PreparedAttemptRoleOutput, *,
              registered_ref: dict[str, Any], source: DecisionSource, tool_group: ToolGroup | None) -> RoleDecision:
        if type(output) is PreparedAttemptRoleOutput:
            return bind_attempt_role_output(output, registered_ref=registered_ref, source=source, tool_group=tool_group)
        if type(output) is PreparedGenericRoleOutput:
            return bind_generic_role_output(output, registered_ref=registered_ref, source=source, tool_group=tool_group)
        raise ArtifactIntegrityError("Invalid role output protocol")

    @staticmethod
    def _publication(record: ArtifactRecord, run_id: str, content: bytes) -> None:
        if (record.run_id != run_id or record.reference.classification != "restricted_raw"
                or record.reference.sha256 != _hash(content) or record.reference.size_bytes != len(content)):
            raise ArtifactIntegrityError("Role candidate publication differs from verified bytes")

    def _stored(self, tx: SqliteUnitOfWork, identity: GraphIdentity, adopted: _Adoption,
                row: sqlite3.Row) -> PreparedRoleCandidate:
        content = row["candidate_document"].encode()
        if ((row["run_id"], row["model_step_id"], row["attempt_id"], row["response_ref"]) != (
                identity.run_id, adopted.source.model_step_id, adopted.source.attempt_id, adopted.source.response_ref)
                or row["adoption_hash"] != adopted.digest or row["trusted_context"].encode() != adopted.context.encoded()
                or row["source"].encode() != encode_agent_document(adopted.source) or row["role"] != adopted.role
                or row["candidate_hash"] != _hash(content)):
            raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")
        output_type = PreparedAttemptRoleOutput if adopted.attempt_protocol else PreparedGenericRoleOutput
        output = output_type(adopted.role, row["kind"], content, _hash(content),
            _hash(encode_agent_document(adopted.source)), _hash(adopted.request), adopted.response.sha256)
        candidate = self._record(tx, row["candidate_ref"])
        self._publication(candidate, identity.run_id, content)
        self._registered_artifact(tx, identity.run_id, candidate.reference, kind="role_candidate")
        group_row = tx.execute("SELECT * FROM role_tool_groups WHERE model_step_id=?", (row["model_step_id"],)).fetchone()
        group_record = None if group_row is None else self._record(tx, group_row["group_ref"])
        group_content = None if group_row is None else group_row["document"].encode()
        if (output.kind == "tool_calls") != (group_record is not None):
            raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
        group = self._group(group_record, group_content)
        if group is not None and group_record is not None and group_content is not None:
            expected = self._mapping_document(adopted.source, candidate.reference, content, group.call_ids)
            if group_content != expected:
                raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
            self._publication(group_record, identity.run_id, group_content)
            self._registered_artifact(tx, identity.run_id, group_record.reference, kind="role_tool_group")
            mapping_rows = tx.execute("SELECT * FROM role_tool_mappings WHERE group_ref=? ORDER BY ordinal", (group.group_ref,)).fetchall()
            originals = loads(expected)["calls"]
            if len(mapping_rows) != len(originals):
                raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
            for mapped, original in zip(mapping_rows, originals, strict=True):
                if (mapped["document"].encode() != canonical_bytes(original)
                        or (mapped["call_id"], mapped["model_step_id"], mapped["attempt_id"], mapped["run_id"],
                            mapped["ordinal"], mapped["provider_call_id"], mapped["provider_name"]) != (
                                original["call_id"], adopted.source.model_step_id, adopted.source.attempt_id,
                                identity.run_id, original["ordinal"], original["provider_call_id"], original["provider_name"])):
                    raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
        decision = self._bind(output, registered_ref=asdict(candidate.reference),
            source=adopted.source, tool_group=group)
        encoded = encode_agent_document(decision, role=adopted.role)
        if row["decision"].encode() != encoded:
            raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")
        return self._seal(identity, adopted, output, candidate, group_record, group_content, encoded)

    def register(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                 prepared: PreparedRoleCandidate) -> RoleDecision:
        """Stage only; a failed check poisons the caller's UoW."""
        with tx._operation():
            if (type(prepared) is not PreparedRoleCandidate or prepared._issuer is not self._issuer
                    or prepared.identity != identity or not hmac.compare_digest(prepared._proof, self._proof(prepared))):
                raise ArtifactIntegrityError("Invalid role publication proof")
            adopted = self._adoption(tx, identity, prepared.source.model_step_id)
            if (adopted.digest != prepared.adoption_hash or adopted.context.encoded() != prepared.trusted_context
                    or adopted.source != prepared.source):
                raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")
            prior = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (prepared.source.model_step_id,)).fetchone()
            if prior is not None:
                saved = self._stored(tx, identity, adopted, prior)
                if saved.output.content != prepared.output.content:
                    raise IdempotencyConflict("An adopted response already has a different role candidate")
                return cast(RoleDecision, decode_agent_document(saved.decision_document))
            stamp = utc_timestamp(self.scheduler.clock())
            self.registry.register(tx, prepared.candidate, kind="role_candidate", created_at=stamp)
            if prepared.group is not None:
                self.registry.register(tx, prepared.group, kind="role_tool_group", created_at=stamp)
            tx.execute("INSERT INTO role_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                prepared.source.model_step_id, identity.run_id, prepared.source.attempt_id, prepared.source.response_ref,
                prepared.output.role, prepared.output.kind, encode_agent_document(prepared.source).decode(),
                prepared.trusted_context.decode(), prepared.adoption_hash, prepared.candidate.reference.artifact_id,
                prepared.output.sha256, prepared.output.content.decode(), prepared.decision_document.decode(), stamp))
            if prepared.group is not None and prepared.group_document is not None:
                group_ref = prepared.group.reference.artifact_id
                tx.execute("INSERT INTO role_tool_groups VALUES (?,?,?,?,?)", (group_ref,
                    prepared.source.model_step_id, prepared.source.attempt_id, identity.run_id, prepared.group_document.decode()))
                for call in loads(prepared.group_document)["calls"]:
                    tx.execute("INSERT INTO role_tool_mappings VALUES (?,?,?,?,?,?,?,?,?)", (
                        call["call_id"], group_ref, prepared.source.model_step_id, prepared.source.attempt_id,
                        identity.run_id, call["ordinal"], call["provider_call_id"], call["provider_name"], canonical_bytes(call).decode()))
            row = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (prepared.source.model_step_id,)).fetchone()
            assert row is not None
            verified = self._stored(tx, identity, adopted, row)
            return cast(RoleDecision, decode_agent_document(verified.decision_document))

    async def load_role_decision(self, identity: GraphIdentity, outcome: ModelOutcome) -> RoleDecision:
        return self.load_role_decision_sync(identity, outcome)

    def load_role_decision_sync(self, identity: GraphIdentity, outcome: ModelOutcome) -> RoleDecision:
        """Synchronously prepare and register one already-settled role response."""
        with self.database.transaction() as tx:
            prior = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (outcome.model_step_id,)).fetchone()
            if prior is not None:
                saved = self._original(tx, identity, prior)
                self._outcome(outcome, saved.source)
                return cast(RoleDecision, decode_agent_document(saved.decision_document))
        prepared = self.prepare(identity, outcome)
        with self.database.transaction() as tx:
            decision = self.register(tx, identity, prepared)
            tx.commit()
        return decision

    def decision_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity, decision: RoleDecision) -> None:
        with tx._operation():
            adopted = self._adoption(tx, identity, decision.source.model_step_id)
            row = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?", (decision.source.model_step_id,)).fetchone()
            if row is None:
                raise AdmissionDenied("ROLE_REGISTERED_CANDIDATE_REQUIRED")
            prepared = self._stored(tx, identity, adopted, row)
            if encode_agent_document(decision, role=adopted.role) != prepared.decision_document:
                raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")

    def question_content(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                         decision: QuestionProposal) -> dict[str, Any]:
        """Read the registered proposal without granting fresh publication authority."""
        row = tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?",
                         (decision.source.model_step_id,)).fetchone()
        if row is None or row["kind"] != "ask_question":
            raise AdmissionDenied("ROLE_REGISTERED_CANDIDATE_REQUIRED")
        prepared = self._original(tx, identity, row)
        if encode_agent_document(decision, role=prepared.output.role) != prepared.decision_document:
            raise AdmissionDenied("ROLE_CANDIDATE_BINDING_MISMATCH")
        return cast(dict[str, Any], loads(prepared.output.content))

    def question_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                       decision: QuestionProposal, question: dict[str, Any]) -> None:
        """Recheck sources in the question transaction, including while paused.

        Semantic rejection must leave this UoW usable to withdraw an existing wait;
        SQL failures still poison it through the normal UoW cursor protection.
        """
        content = self.question_content(tx, identity, decision)
        basis = decision.source.basis
        if (question["run_id"], question["based_input_seq"], question["context_revision"]) != (
                basis.run_id, basis.applied_input_seq, basis.context_revision):
            raise AdmissionDenied("QUESTION_SOURCE_MISMATCH")
        if any(canonical_bytes(question[key]) != canonical_bytes(content[key])
               for key in ("question_key", "prompt", "response_schema", "allow_skip")):
            raise AdmissionDenied("QUESTION_SOURCE_MISMATCH")
        if self._question_sources is None:
            raise AdmissionDenied("QUESTION_SOURCE_VERIFIER_REQUIRED")
        self._question_sources(tx, basis, self.scheduler.clock())

    def group_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup) -> tuple[ToolCallMapping, ...]:
        """Recheck current eligibility before using the original call mapping."""
        with tx._operation():
            return self._group_mappings(tx, identity, group, current=True)

    def original_group(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup) -> tuple[ToolCallMapping, ...]:
        """Read exact committed mapping for recovery; grants no fresh authority."""
        return self._group_mappings(tx, identity, group, current=False)

    def _group_mappings(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup, *,
                        current: bool) -> tuple[ToolCallMapping, ...]:
        row = tx.execute("SELECT c.* FROM role_candidates c JOIN role_tool_groups g ON g.model_step_id=c.model_step_id "
                         "WHERE g.group_ref=? AND g.run_id=?", (group.group_ref, identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("ROLE_REGISTERED_GROUP_REQUIRED")
        if current:
            adopted = self._adoption(tx, identity, row["model_step_id"])
            prepared = self._stored(tx, identity, adopted, row)
        else:
            prepared = self._original(tx, identity, row)
        if self._group(prepared.group, prepared.group_document) != group or prepared.group_document is None:
            raise AdmissionDenied("ROLE_TOOL_MAPPING_MISMATCH")
        document = loads(prepared.group_document)
        scope = canonical_bytes(document["scope"])
        return tuple(ToolCallMapping(call["call_id"], group.group_ref, prepared.source, call["ordinal"],
            call["provider_call_id"], call["provider_name"], canonical_bytes(call), scope) for call in document["calls"])

    async def load_tool_group(self, identity: GraphIdentity, group_ref: str) -> ToolGroup:
        with self.database.transaction() as tx:
            row = tx.execute("SELECT document FROM role_tool_groups WHERE group_ref=? AND run_id=?",
                             (group_ref, identity.run_id)).fetchone()
            if row is None:
                raise AdmissionDenied("ROLE_REGISTERED_GROUP_REQUIRED")
            group = ToolGroup(group_ref, tuple(call["call_id"] for call in loads(row["document"])["calls"]))
            self.original_group(tx, identity, group)
            return group
