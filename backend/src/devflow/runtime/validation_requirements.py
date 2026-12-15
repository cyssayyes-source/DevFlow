"""Bounded current observations for a trusted, explicit set of required tests."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
import sqlite3
from typing import Any, Literal

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.validation_applicability import ValidationApplicability, ValidationApplicabilityService
from devflow.runtime.validation_records import ValidationRequest, _encoded
from devflow.tools.input_manifest import validate_manifest_selection
from devflow.tools.validation_environment import PythonEnvironmentCollector
from devflow.tools.validation_evidence import new_report_request


RequiredValidationStatus = Literal["passed", "failed", "not_run", "inconclusive"]


@dataclass(frozen=True, slots=True)
class ValidationScopeAssessment:
    scope_id: str
    specification_digest: str
    current_status: RequiredValidationStatus
    reasons: tuple[str, ...]
    observation: ValidationApplicability | None
    validation_ids: tuple[str, ...]
    pending_call_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ValidationAssessment:
    identity: GraphIdentity
    requirements_ref: ArtifactRef
    selection_digest: str
    current_status: RequiredValidationStatus
    scopes: tuple[ValidationScopeAssessment, ...]
    unresolved_scope_ids: tuple[str, ...]
    reasons: tuple[str, ...]
    observed_from: str
    observed_at: str
    atomic_snapshot: bool = False


def _overall(scopes: tuple[ValidationScopeAssessment, ...]) -> RequiredValidationStatus:
    statuses = {scope.current_status for scope in scopes}
    if "failed" in statuses:
        return "failed"
    if statuses == {"passed"}:
        return "passed"
    if statuses == {"not_run"}:
        return "not_run"
    return "inconclusive"


def _specification(request: dict[str, Any]) -> bytes:
    # Supersession identifies a particular execution, not required test coverage.
    return _encoded({**request, "supersedes_id": None})


class ValidationRequirementsService:
    """Read-only aggregation; the caller owns the complete required scope policy.

    This is a trusted composition capability, not a renderer/model endpoint or
    an acceptance receipt. Scope sampling remains non-atomic on a live workspace.
    """

    def __init__(self, applicability: ValidationApplicabilityService) -> None:
        self.applicability = applicability
        self.scheduler, self.store = applicability.scheduler, applicability.store
        self.database = applicability.database

    @staticmethod
    def _selection(scopes: tuple[ValidationRequest, ...], requirements: ArtifactRef) -> dict[str, bytes]:
        if (type(requirements) is not ArtifactRef or requirements.classification != "restricted_raw"
                or requirements.size_bytes > 16 * 1024 * 1024):
            raise AdmissionDenied("VALIDATION_REQUIREMENTS_INVALID")
        if type(scopes) is not tuple or not 1 <= len(scopes) <= 16:
            raise AdmissionDenied("VALIDATION_REQUIRED_SCOPES_INVALID")
        selected: dict[str, bytes] = {}
        for request in scopes:
            if type(request) is not ValidationRequest:
                raise AdmissionDenied("VALIDATION_REQUIRED_SCOPES_INVALID")
            validate("common.schema.json", request.selection.scope_id, "Id", version=2)
            validate_manifest_selection(request.selection, request.limits)
            PythonEnvironmentCollector(selection=request.environment, limits=request.limits)
            new_report_request(call_id=request.selection.scope_id, report_directory=request.report_directory,
                start_directory=request.start_directory, top_level_directory=request.top_level_directory,
                pattern=request.pattern, environment=request.environment)
            document = asdict(request)
            if (request.selection.scope_id in selected or document["requirements_ref"] != asdict(requirements)
                    or not Path(request.executable).is_absolute() or not request.selection.roots
                    or request.report_directory == "." or request.report_directory not in request.selection.excluded_roots
                    or type(request.timeout_seconds) is not int or request.timeout_seconds < 1
                    or type(request.max_output_bytes) is not int or request.max_output_bytes < 1):
                raise AdmissionDenied("VALIDATION_REQUIRED_SCOPES_INVALID")
            encoded = _specification(document)
            if len(encoded) > 1024 * 1024:
                raise AdmissionDenied("VALIDATION_REQUIRED_SCOPES_LIMIT")
            selected[request.selection.scope_id] = encoded
        return dict(sorted(selected.items()))

    def inspect(self, identity: GraphIdentity, *, requirements_ref: ArtifactRef,
                scopes: tuple[ValidationRequest, ...]) -> ValidationAssessment:
        selected = self._selection(scopes, requirements_ref)
        started = utc_timestamp(self.scheduler.clock())
        try:
            self.scheduler.lease.require_held()
            with self.database.snapshot() as db:
                state = self._state(db, identity, selected)
                row = db.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?",
                                 (requirements_ref.artifact_id, identity.run_id)).fetchone()
                if row is None or ArtifactRef(row["id"], row["content_hash"], row["size"], row["classification"]) != requirements_ref:
                    raise AdmissionDenied("VALIDATION_REQUIREMENTS_INVALID")
            self.store.read_internal(requirements_ref, run_id=identity.run_id)
            specifications = self._original_specifications(identity, state["requests"])
            assessments = tuple(self._scope(identity, scope_id, spec, requirements_ref,
                [row for row in state["requests"] if row["scope_id"] == scope_id], specifications)
                for scope_id, spec in selected.items())
            self.scheduler.lease.require_held()
            with self.database.snapshot() as db:
                final = self._state(db, identity, selected)
            before_rows = {row["call_id"]: row for row in state["requests"]}
            after_rows = {row["call_id"]: row for row in final["requests"]}
            for call_id, row in before_rows.items():
                after = after_rows.get(call_id)
                mutable = {"status", "reservation_id", "validation_id", "result_ref", "record_hash", "record_supersedes"}
                if after is None or any(after[key] != value for key, value in row.items() if key not in mutable):
                    raise StorageError("VALIDATION_RECORD_CHANGED")
                if row["validation_id"] is not None and any(after[key] != row[key] for key in
                        ("validation_id", "result_ref", "record_hash", "record_supersedes")):
                    raise StorageError("VALIDATION_RECORD_CHANGED")
            reasons: set[str] = set()
            if state != final:
                reasons.add("VALIDATION_STATE_CHANGED_DURING_ASSESSMENT")
            if state["run"]["received_input_seq"] != state["run"]["applied_input_seq"]:
                reasons.add("VALIDATION_INPUTS_PENDING")
            health = self.scheduler.health.snapshot()
            if health.status != "healthy" or health.maintenance_reasons:
                reasons.add("VALIDATION_BACKEND_NOT_READY")
            if reasons:
                assessments = tuple(replace(scope, current_status="inconclusive",
                    reasons=tuple(sorted(set(scope.reasons) | reasons))) for scope in assessments)
            digest = sha256(_encoded({"profile": "devflow.required-validation.v1",
                "requirements_ref": asdict(requirements_ref),
                "scopes": {key: sha256(value).hexdigest() for key, value in selected.items()}})).hexdigest()
            return ValidationAssessment(identity, requirements_ref, digest, _overall(assessments), assessments,
                tuple(scope.scope_id for scope in assessments if scope.current_status in {"not_run", "inconclusive"}),
                tuple(sorted(reasons)), started, utc_timestamp(self.scheduler.clock()))
        except (ArtifactError, StorageError, sqlite3.DatabaseError, OSError):
            self.scheduler.health.storage_fault("VALIDATION_ASSESSMENT_STORAGE_FAILED")
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            if isinstance(error, AdmissionDenied):
                raise
            self.scheduler.health.storage_fault("VALIDATION_ASSESSMENT_STORAGE_FAILED")
            raise StorageError("VALIDATION_RECORD_CORRUPT") from error

    @staticmethod
    def _state(db: sqlite3.Connection, identity: GraphIdentity, selected: dict[str, bytes]) -> dict[str, Any]:
        run = db.execute("SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or identity != GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                                    run["graph_version"], run["state_schema_version"]):
            raise AdmissionDenied("VALIDATION_IDENTITY_CONFLICT")
        placeholders = ",".join("?" for _ in selected)
        rows = db.execute("SELECT v.call_id,v.scope_id,v.execution_epoch,v.request_ref,v.request_hash,v.supersedes_id,"
            "v.source_ref,v.requirements_ref,v.spec_digest,v.worker_id,v.created_at,"
            "length(CAST(v.document AS BLOB)) AS document_bytes,c.status,c.reservation_id,"
            "r.id AS validation_id,r.result_ref,r.request_hash AS record_hash,r.supersedes_id AS record_supersedes "
            "FROM validation_requests v LEFT JOIN tool_calls c ON c.id=v.call_id "
            "LEFT JOIN validation_records r ON r.call_id=v.call_id "
            f"WHERE v.run_id=? AND v.scope_id IN ({placeholders}) ORDER BY v.rowid LIMIT 129",
            (identity.run_id, *selected)).fetchall()
        if len(rows) > 128 or any(row["document_bytes"] > 1024 * 1024 for row in rows) or sum(
                row["document_bytes"] for row in rows) > 16 * 1024 * 1024:
            raise AdmissionDenied("VALIDATION_HISTORY_LIMIT")
        # The event cursor also advances on accounting-only observations.
        run_state = dict(run)
        del run_state["last_event_seq"]
        return {"run": run_state, "requests": [dict(row) for row in rows]}

    def _original_specifications(self, identity: GraphIdentity, rows: list[dict[str, Any]]) -> dict[str, bytes]:
        result: dict[str, bytes] = {}
        selections: dict[str, Any] = {}
        for row in rows:
            with self.database.snapshot() as db:
                reference = self.applicability._reference(db, identity.run_id, row["request_ref"], "validation_request")
                stored = db.execute("SELECT document FROM validation_requests WHERE call_id=?", (row["call_id"],)).fetchone()
            if reference.size_bytes != row["document_bytes"] or reference.sha256 != row["request_hash"]:
                raise StorageError("VALIDATION_REQUEST_MISMATCH")
            content = self.store.read_internal(reference, run_id=identity.run_id)
            if stored is None or content != stored["document"].encode():
                raise StorageError("VALIDATION_REQUEST_MISMATCH")
            options = loads(content)["options"]
            request = options["request"]
            if (row["status"] is None or options["call_id"] != row["call_id"]
                    or options["identity"]["run_id"] != identity.run_id
                    or options["identity"]["execution_epoch"] != row["execution_epoch"]
                    or request["selection"]["scope_id"] != row["scope_id"]
                    or request["supersedes_id"] != row["supersedes_id"]
                    or request["requirements_ref"]["artifact_id"] != row["requirements_ref"]
                    or options["source_ref"]["artifact_id"] != row["source_ref"]
                    or row["validation_id"] is not None and (row["record_hash"] != row["request_hash"]
                        or row["record_supersedes"] != row["supersedes_id"])):
                raise StorageError("VALIDATION_REQUEST_MISMATCH")
            if row["supersedes_id"] is not None and selections.get(row["supersedes_id"]) != request["selection"]:
                raise StorageError("VALIDATION_RERUN_LINEAGE_INVALID")
            if row["validation_id"] is not None:
                selections[row["validation_id"]] = request["selection"]
            result[row["call_id"]] = _specification(request)
        return result

    def _scope(self, identity: GraphIdentity, scope_id: str, spec: bytes, requirements: ArtifactRef,
               rows: list[dict[str, Any]], specifications: dict[str, bytes]) -> ValidationScopeAssessment:
        identifiers = tuple(row["validation_id"] for row in rows if row["validation_id"] is not None)
        pending = tuple(row["call_id"] for row in rows if row["validation_id"] is None)
        superseded = {row["supersedes_id"] for row in rows if row["supersedes_id"] is not None}
        heads = [row for row in rows if row["validation_id"] is not None and row["validation_id"] not in superseded]
        reasons: set[str] = set()
        observation = None
        status: RequiredValidationStatus = "inconclusive" if rows else "not_run"
        if not rows:
            reasons.add("VALIDATION_NOT_RUN")
        if pending:
            reasons.add("VALIDATION_RERUN_PENDING" if identifiers else "VALIDATION_EXECUTION_PENDING")
        if len(heads) > 1:
            reasons.add("VALIDATION_RERUN_AMBIGUOUS")
        if len(heads) == 1:
            head = heads[0]
            if specifications[head["call_id"]] != spec:
                reasons.add("VALIDATION_REQUIRED_SPECIFICATION_MISMATCH")
            observation = self.applicability.inspect(identity, head["validation_id"], requirements_ref=requirements)
            if (observation.call_id != head["call_id"] or observation.validation_id != head["validation_id"]
                    or observation.scope_id != scope_id or observation.result_ref.artifact_id != head["result_ref"]):
                raise StorageError("VALIDATION_OBSERVATION_MISMATCH")
            reasons.update(observation.reasons)
            status = "inconclusive" if reasons else observation.current_status
        return ValidationScopeAssessment(scope_id, sha256(spec).hexdigest(), status, tuple(sorted(reasons)),
                                         observation, identifiers, pending)
