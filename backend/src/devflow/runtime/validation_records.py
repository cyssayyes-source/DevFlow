"""Owned validation collection over an approved foreground process call.

This ledger records observations, never machine acceptance or current passed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, cast
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire, execution_to_wire
from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import validate_relative_path
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRecord, ArtifactRef
from devflow.application.tool_execution.ports import ExecutionCapabilities, ExecutionReservation, ExecutionSpec, ExecutionWorkspace
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.types import AdapterResult, ArtifactRef as WireRef
from devflow.tools.validation_facts import (
    EnvironmentSelection, EvidenceDocument, ManifestSelection, ValidationEvidence, ValidationFactsError, ValidationLimits,
)
from devflow.workspaces.models import WorkspaceError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.input_manifest import ManifestCollector
from devflow.tools.process import ProcessFacts
from devflow.tools.validation import canonical_bytes, digest, validate_harness
from devflow.tools.validation_environment import PythonEnvironmentCollector
from devflow.tools.validation_evidence import ValidationCapture, ValidationEvidenceCollector, new_report_request, report_argv


@dataclass(frozen=True, slots=True)
class ValidationArtifactLimits:
    max_documents: int = 32
    max_document_bytes: int = 16 * 1024 * 1024
    max_total_bytes: int = 64 * 1024 * 1024
    collection_seconds: int = 60

    def __post_init__(self) -> None:
        for value, maximum in ((self.max_documents, 64), (self.max_document_bytes, 16 * 1024 * 1024),
                               (self.max_total_bytes, 128 * 1024 * 1024), (self.collection_seconds, 120)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Invalid validation artifact limit")


@dataclass(frozen=True, slots=True)
class ValidationRequest:
    executable: str
    selection: ManifestSelection
    environment: EnvironmentSelection
    requirements_ref: WireRef
    report_directory: str
    start_directory: str = "."
    top_level_directory: str = "."
    pattern: str = "test*.py"
    timeout_seconds: int = 30
    max_output_bytes: int = 65536
    limits: ValidationLimits = field(default_factory=ValidationLimits)
    supersedes_id: str | None = None


@dataclass
class _OwnedCapture:
    request_hash: str
    request: dict[str, Any]
    manifests: ManifestCollector
    environments: PythonEnvironmentCollector
    collector: ValidationEvidenceCollector
    capture: ValidationCapture
    deadline: list[float]
    documents: dict[str, tuple[bytes, str]]
    publications: dict[str, ArtifactRecord] = field(default_factory=dict)
    evidence: ValidationEvidence | None = None
    result: dict[str, Any] | None = None
    post_complete: bool = False
    settled: bool = False


def _wire(record: ArtifactRecord) -> WireRef:
    return cast(WireRef, asdict(record.reference))


def _encoded(value: Any) -> bytes:
    nodes = 0

    def wire(item: Any, depth: int = 0) -> Any:
        nonlocal nodes
        nodes += 1
        if depth > 32 or nodes > 20000:
            raise ValueError("Validation document complexity limit")
        if isinstance(item, dict):
            if len(item) > 10000:
                raise ValueError("Validation document object limit")
            return {key: wire(child, depth + 1) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            if len(item) > 10000:
                raise ValueError("Validation document collection limit")
            return [wire(child, depth + 1) for child in item]
        return item

    return canonical_bytes(wire(value), 16 * 1024 * 1024)


class ValidationJournal:
    """Trusted composition capability; no renderer/model request endpoint.

    A single instance retains the original capture and publication candidates.
    A replacement instance cannot resume collection or certify old cleanup.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 artifact_limits: ValidationArtifactLimits | None = None) -> None:
        self.scheduler, self.store = scheduler, store
        self.database = scheduler.database
        self.registry = SqliteArtifactRegistry(self.database)
        self.artifact_limits = artifact_limits or ValidationArtifactLimits()
        self._lock = threading.RLock()
        self._requests: dict[str, tuple[bytes, dict[str, Any]]] = {}
        self._request_publications: dict[str, ArtifactRecord] = {}
        self._captures: dict[str, _OwnedCapture] = {}

    def prepare_request(self, identity: GraphIdentity, call_id: str, request: ValidationRequest,
                        config: dict[str, Any], source_ref: WireRef, *, based_input_seq: int,
                        context_revision: int, bind_child_environment: bool = False,
                        check_stop: Callable[[], None] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        from devflow.workspaces.policy import is_permitted_workspace_path

        if not isinstance(request, ValidationRequest):
            raise TypeError("ValidationRequest is required")
        if (request.limits.max_document_bytes < 65536
                or request.limits.max_document_bytes > self.artifact_limits.max_document_bytes):
            raise AdmissionDenied("VALIDATION_ARTIFACT_LIMIT")
        validate("common.schema.json", call_id, "Id", version=2)
        validate("common.schema.json", request.selection.scope_id, "Id", version=2)
        if request.supersedes_id is not None:
            validate("common.schema.json", request.supersedes_id, "Id", version=2)
        for reference in (source_ref, request.requirements_ref):
            validate_harness("ArtifactRef", reference)
            if reference["classification"] != "restricted_raw":
                raise AdmissionDenied("VALIDATION_SOURCE_INVALID")
            self.store.read_internal(ArtifactRef(**reference), run_id=identity.run_id)
        # Exclusions only remove paths from the manifest. They do not grant
        # access, and the collector skips them before inspecting their entries.
        for path in request.selection.excluded_roots:
            validate_relative_path(path)
        for path in (*request.selection.roots, *request.selection.required_files, request.report_directory,
                     request.start_directory, request.top_level_directory):
            validate_relative_path(path, directory=True)
            if not is_permitted_workspace_path(path):
                raise AdmissionDenied("FILE_ACCESS_DENIED")
        if (not Path(request.executable).is_absolute() or request.selection.roots == ()
                or request.report_directory == "."
                or request.report_directory not in request.selection.excluded_roots):
            raise AdmissionDenied("VALIDATION_SCOPE_INVALID")
        options = {"profile": "devflow.validation-request.v1", "identity": asdict(identity), "call_id": call_id,
            "workspace_id": config["workspace_id"], "root_identity": config["root_identity"],
            "execution_policy_digest": config["execution_policy_digest"], "source_ref": source_ref,
            "based_input_seq": based_input_seq, "context_revision": context_revision,
            "request": asdict(request), "artifact_limits": asdict(self.artifact_limits)}
        if type(bind_child_environment) is not bool:
            raise TypeError("An explicit child environment binding mode is required")
        if bind_child_environment:
            options["child_environment_binding"] = "selected-interpreter.v1"
        encoded = _encoded(options)
        with self._lock:
            if call_id not in self._requests and len(self._requests) >= 1024:
                raise AdmissionDenied("VALIDATION_OWNER_CAPACITY")
            with self.database.snapshot() as connection:
                prior = connection.execute("SELECT document,request_ref FROM validation_requests WHERE call_id=?", (call_id,)).fetchone()
            if prior is not None:
                value = loads(prior[0])
                if _encoded(value["options"]) != encoded:
                    raise IdempotencyConflict("Validation request is bound to another specification")
            elif call_id in self._requests:
                original, value = self._requests[call_id]
                if original != encoded:
                    raise IdempotencyConflict("Validation request is already prepared")
            else:
                report = new_report_request(call_id=call_id, report_directory=request.report_directory,
                    start_directory=request.start_directory, top_level_directory=request.top_level_directory,
                    pattern=request.pattern, environment=request.environment)
                argv = report_argv(request.executable, config["canonical_root"], report, limits=request.limits)
                arguments = {"command": {"mode": "direct", "executable": argv[0], "argv": list(argv[1:])},
                    "cwd": ".", "timeout_seconds": request.timeout_seconds, "max_output_bytes": request.max_output_bytes}
                value = loads(_encoded({"options": options, "report": asdict(report), "arguments": arguments}))
                if bind_child_environment:
                    from .validation_child_environment import capture_child_environment

                    def checkpoint() -> None:
                        if check_stop is not None:
                            check_stop()
                        self.scheduler.require_ready()
                        self.scheduler.lease.require_held()
                        with self.database.transaction() as tx:
                            self.scheduler._admit(tx, identity)

                    value["environment_binding"] = capture_child_environment(
                        run_id=identity.run_id, workspace_id=config["workspace_id"], run_epoch=identity.execution_epoch,
                        execution_policy_digest=config["execution_policy_digest"], executable=request.executable,
                        root=config["canonical_root"], report=report, limits=request.limits, checkpoint=checkpoint,
                        timeout=min(30, self.artifact_limits.collection_seconds))
            self._requests[call_id] = (encoded, value)
            publication = self._request_publications.get(call_id)
            if publication is None and prior is not None:
                publication = self.registry.get_artifact(prior["request_ref"])
                if publication is None:
                    raise AdmissionDenied("VALIDATION_REQUEST_MISSING")
                self.store.read_internal(publication.reference, run_id=identity.run_id)
            if publication is None:
                publication = self.store.publish_raw(identity.run_id, _encoded(value))
            self._request_publications[call_id] = publication
            return cast(dict[str, Any], loads(_encoded(value["arguments"]))), {
                "document": value, "publication": asdict(publication)}

    def register_request(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        prepared = doc.get("validation_request")
        if prepared is None:
            return
        request, manifest = doc["request"], doc["process_manifest"]
        value = prepared["document"]
        options = value["options"]
        if (request["arguments"] != value["arguments"] or options["identity"] != request["identity"]
                or options["call_id"] != request["call_id"] or options["source_ref"] != request["source_ref"]
                or options["based_input_seq"] != request["based_input_seq"]
                or options["context_revision"] != request["context_revision"]
                or options["execution_policy_digest"] != doc["config"]["execution_policy_digest"]):
            raise AdmissionDenied("VALIDATION_REQUEST_MISMATCH")
        raw = _encoded(value)
        sha = EvidenceDocument(raw).sha256
        prior = tx.execute("SELECT request_hash FROM validation_requests WHERE call_id=?", (request["call_id"],)).fetchone()
        if prior is not None:
            if prior[0] != sha:
                raise IdempotencyConflict("Validation request changed")
            return
        self._source(tx, options["source_ref"], options["identity"]["run_id"])
        self._source(tx, options["request"]["requirements_ref"], options["identity"]["run_id"])
        previous_id = options["request"]["supersedes_id"]
        if previous_id is not None:
            previous = tx.execute("SELECT v.document FROM validation_records r JOIN validation_requests v ON v.call_id=r.call_id "
                                  "WHERE r.id=? AND r.run_id=?", (previous_id, options["identity"]["run_id"])).fetchone()
            if (previous is None or loads(previous[0])["options"]["request"]["selection"] != options["request"]["selection"]):
                raise AdmissionDenied("VALIDATION_RERUN_SCOPE_MISMATCH")
        publication = prepared["publication"]
        record = ArtifactRecord(publication["run_id"], ArtifactRef(**publication["reference"]))
        if record.reference.sha256 != sha or record.reference.size_bytes != len(raw):
            raise AdmissionDenied("VALIDATION_REQUEST_MISMATCH")
        self.registry.register(tx, record, kind="validation_request", created_at=utc_timestamp(self.scheduler.clock()))
        tx.execute("INSERT INTO validation_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            request["call_id"], record.run_id, options["identity"]["execution_epoch"],
            options["request"]["selection"]["scope_id"], record.reference.artifact_id, sha, raw.decode(),
            options["source_ref"]["artifact_id"], options["request"]["requirements_ref"]["artifact_id"],
            manifest["spec_digest"], options["request"]["supersedes_id"], self.scheduler.worker_id,
            utc_timestamp(self.scheduler.clock())))

    @staticmethod
    def _source(tx: SqliteUnitOfWork, reference: WireRef, run_id: str) -> None:
        row = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                         (reference["artifact_id"], run_id)).fetchone()
        if row is None or tuple(row) != (reference["sha256"], reference["size_bytes"], "restricted_raw"):
            raise AdmissionDenied("VALIDATION_SOURCE_INVALID")

    def _original(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> sqlite3.Row | None:
        request = doc["request"]
        row = tx.execute("SELECT v.*,c.request AS call_request,c.status,c.reservation_id,p.spec_digest AS actual_spec "
            "FROM validation_requests v JOIN tool_calls c ON c.id=v.call_id JOIN process_plans p ON p.call_id=c.id "
            "WHERE v.call_id=?", (request["call_id"],)).fetchone()
        if row is None:
            if "validation_request" in doc:
                raise AdmissionDenied("VALIDATION_REQUEST_REQUIRED")
            return None
        if (loads(row["call_request"]) != request or row["spec_digest"] != doc.get("process_manifest", {}).get("spec_digest", row["actual_spec"])
                or row["spec_digest"] != row["actual_spec"] or row["worker_id"] != self.scheduler.worker_id
                or row["execution_epoch"] != request["identity"]["execution_epoch"]):
            raise AdmissionDenied("VALIDATION_REQUEST_MISMATCH")
        return cast(sqlite3.Row, row)

    def capture_before(self, doc: dict[str, Any], capabilities: ExecutionCapabilities,
                       check_current: Callable[[SqliteUnitOfWork], None], check_stop: Callable[[], None]) -> None:
        from devflow.workspaces.policy import is_permitted_workspace_path
        from devflow.tools.validation_evidence import ReportRequest
        from .validation_child_environment import expected_environment

        with self.database.transaction() as tx:
            row = self._original(tx, doc)
            if row is None:
                return
            self._reserved(tx, doc, row, check_current)
        check_stop()
        call_id = doc["request"]["call_id"]
        with self._lock:
            if call_id in self._captures:
                raise AdmissionDenied("VALIDATION_CAPTURE_ALREADY_STARTED")
            if len(self._captures) >= 128:
                raise AdmissionDenied("VALIDATION_OWNER_CAPACITY")
        value = loads(row["document"])
        options = value["options"]
        if options["artifact_limits"] != asdict(self.artifact_limits):
            raise AdmissionDenied("VALIDATION_PUBLISHER_CHANGED")
        config = options["request"]
        limits = ValidationLimits(**config["limits"])
        selection = ManifestSelection(config["selection"]["scope_id"], tuple(config["selection"]["roots"]),
            tuple(config["selection"]["required_files"]), tuple(config["selection"]["excluded_roots"]),
            config["selection"]["version"])
        environment = EnvironmentSelection(tuple(config["environment"]["distributions"]),
            tuple(config["environment"]["environment_names"]), tuple(tuple(item) for item in config["environment"]["configuration"]),
            config["environment"]["version"])
        report = ReportRequest(**{**value["report"], "environment": environment})
        workspace = WindowsWorkspace(doc["config"]["canonical_root"], max_file_bytes=max(limits.max_file_bytes, limits.max_document_bytes))
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != options["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        deadline = [time.monotonic() + self.artifact_limits.collection_seconds]
        pre_execution = [True]

        def checkpoint() -> None:
            self.scheduler.lease.require_held()
            if pre_execution[0]:
                check_stop()
            if time.monotonic() >= deadline[0]:
                raise ValidationFactsError("VALIDATION_COLLECTION_TIMEOUT")

        def guard(path: str, operation: str) -> bool:
            checkpoint()
            if not is_permitted_workspace_path(path):
                return False
            if path == report.path and operation == "read":
                return True
            roots = (*selection.roots, *selection.required_files)
            return operation == "list" and path == "." or any(root == "." or path == root or path.startswith(root + "/")
                       or operation == "list" and root.startswith(path.rstrip("/") + "/") for root in roots)

        manifests = ManifestCollector(workspace, selection=selection, access_guard=guard, checkpoint=checkpoint, limits=limits)
        environments = PythonEnvironmentCollector(selection=environment, limits=limits)
        collector = ValidationEvidenceCollector(workspace, access_guard=guard, checkpoint=checkpoint, limits=limits)
        manifest = doc["process_manifest"]
        spec = ExecutionSpec(**execution_from_wire("ExecutionSpec", manifest["spec"]))
        execution_workspace = ExecutionWorkspace(**execution_from_wire("ExecutionWorkspace", manifest["workspace"]))
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, manifest["spec_digest"])
        capture = collector.begin(workspace=execution_workspace, capabilities=capabilities, spec=spec,
            reservation=reservation, request=report, pre_manifest=manifests.capture(), pre_environment=environments.capture_current(),
            expected_environment=expected_environment(value, str(workspace.root)))
        if capture.expected_environment is not None and (
                value["environment_binding"]["runner_path"] != capture.runner_path
                or value["environment_binding"]["runner_sha256"] != capture.runner_document.sha256):
            raise ValidationFactsError("VALIDATION_EXPECTED_RUNNER_MISMATCH")
        documents = {
            "manifest_before": (capture.pre_manifest.document.content, "validation_manifest"),
            "input_before": (capture.pre_manifest.input_fingerprint.content, "validation_input_fingerprint"),
            "environment_before": (capture.pre_environment.document.content, "validation_environment"),
            "environment_fingerprint_before": (capture.pre_environment.fingerprint.content, "validation_environment_fingerprint"),
            "runner": (capture.runner_document.content, "validation_runner"),
            "interpreter": (capture.interpreter_document.content, "validation_interpreter"),
            "capture": (_encoded({"profile": "devflow.validation-precapture.v1", "capture_id": capture.capture_id,
                "request_hash": row["request_hash"], "report_before": asdict(capture.report_before),
                "spec_digest": manifest["spec_digest"], "observed_before_ns": capture.observed_before_ns}), "validation_precapture"),
        }
        # Reserve the full profile closure before starting a non-replayable call.
        # Post: four parent/input documents, evidence, report, four child documents,
        # and one result. No successful execution depends on expanding its quota.
        if (self.artifact_limits.max_documents < 18
                or sum(len(content) for content, _ in documents.values()) + 11 * limits.max_document_bytes
                > self.artifact_limits.max_total_bytes):
            raise AdmissionDenied("VALIDATION_ARTIFACT_LIMIT")
        owned = _OwnedCapture(row["request_hash"], value, manifests, environments, collector, capture, deadline, documents)
        with self._lock:
            if call_id in self._captures or len(self._captures) >= 128:
                raise AdmissionDenied("VALIDATION_OWNER_CAPACITY")
            self._captures[call_id] = owned
        self._publish(owned)
        check_stop()
        with self.database.transaction() as tx:
            current = self._original(tx, doc)
            assert current is not None
            self._reserved(tx, doc, current, check_current)
            self._register(tx, owned)
            tx.execute("INSERT INTO validation_precaptures VALUES (?,?,?,?,?,?,?)", (call_id, capture.capture_id,
                owned.request_hash, spec.reservation_id, _encoded(self._references(owned)).decode(),
                owned.publications["capture"].reference.artifact_id, utc_timestamp(self.scheduler.clock())))
            tx.commit()
        pre_execution[0] = False

    def _reserved(self, tx: SqliteUnitOfWork, doc: dict[str, Any], row: sqlite3.Row,
                  check_current: Callable[[SqliteUnitOfWork], None]) -> None:
        check_current(tx)
        request = doc["request"]
        run = tx.execute("SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?", (row["run_id"],)).fetchone()
        if (row["status"] != "started" or row["reservation_id"] != doc["process_manifest"]["spec"]["reservation_id"]
                or run is None or tuple(run) != (request["based_input_seq"], request["based_input_seq"], request["context_revision"])
                or tx.execute("SELECT 1 FROM process_authorizations WHERE call_id=?", (row["call_id"],)).fetchone() is None):
            raise AdmissionDenied("VALIDATION_RESERVATION_MISMATCH")
        self._source(tx, loads(row["document"])["options"]["request"]["requirements_ref"], row["run_id"])

    def verify_reservation(self, connection: sqlite3.Connection, reservation: ExecutionReservation) -> bool:
        row = connection.execute("SELECT v.request_hash,p.request_hash,p.reservation_id FROM validation_requests v "
            "LEFT JOIN validation_precaptures p ON p.call_id=v.call_id WHERE v.call_id=?", (reservation.call_id,)).fetchone()
        if row is None:
            return True
        with self._lock:
            owned = self._captures.get(reservation.call_id)
        return (owned is not None and not owned.post_complete and row[0] == row[1] == owned.request_hash
                and row[2] == reservation.reservation_id and owned.capture.reservation == reservation)

    def collect_after(self, doc: dict[str, Any], result: AdapterResult) -> None:
        call_id = doc["request"]["call_id"]
        with self._lock:
            owned = self._captures.get(call_id)
        if owned is None:
            return
        if owned.post_complete:
            self._publish(owned)
            return
        self.scheduler.lease.require_held()
        owned.deadline[0] = time.monotonic() + owned.request["options"]["artifact_limits"]["collection_seconds"]
        physical: ProcessFacts | None = doc.get("_physical_facts")
        effective: ProcessFacts | None = doc.get("_effective_facts")
        reasons: list[str] = []
        if owned.evidence is not None:
            reasons.extend(owned.evidence.uncertainty_reasons)
        elif physical is None or physical.observation is None or effective is None:
            reasons.append("VALIDATION_PROCESS_IDENTITY_UNAVAILABLE")
        else:
            try:
                after = owned.manifests.capture()
                environment = owned.environments.capture_current()
                owned.documents.update({
                    "manifest_after": (after.document.content, "validation_manifest"),
                    "input_after": (after.input_fingerprint.content, "validation_input_fingerprint"),
                    "environment_after": (environment.document.content, "validation_environment"),
                    "environment_fingerprint_after": (environment.fingerprint.content, "validation_environment_fingerprint"),
                })
                collector_facts = effective
                if result["kind"] != "completed" or effective.outcome == "unknown":
                    collector_facts = replace(effective, outcome="unknown", observation=replace(
                        physical.observation, state="unknown"), error_code=effective.error_code or "TOOL_RESULT_UNVERIFIED")
                evidence = owned.collector.finish(owned.capture, identity=physical.observation.identity, facts=collector_facts,
                    post_manifest=after, post_environment=environment)
                owned.evidence = evidence
                owned.documents["evidence"] = (evidence.document.content, "validation_evidence")
                if evidence.report_document is not None:
                    owned.documents["report"] = (evidence.report_document.content, "validation_report")
                if evidence.report is not None:
                    owned.documents["child_environment_before"] = (evidence.report.before_environment.document.content, "validation_environment")
                    owned.documents["child_environment_after"] = (evidence.report.after_environment.document.content, "validation_environment")
                    owned.documents["child_environment_fingerprint_before"] = (evidence.report.before_environment.fingerprint.content, "validation_environment_fingerprint")
                    owned.documents["child_environment_fingerprint_after"] = (evidence.report.after_environment.fingerprint.content, "validation_environment_fingerprint")
                reasons.extend(evidence.uncertainty_reasons)
            except (ValueError, OSError, WorkspaceError) as error:
                reasons.append(getattr(error, "code", "VALIDATION_COLLECTION_FAILED"))
        report = None if owned.evidence is None else owned.evidence.report
        observed = {
            "profile": "devflow.validation-result.v1", "request_hash": owned.request_hash,
            "capture_id": owned.capture.capture_id, "physical": None if physical is None else {
                "outcome": physical.outcome, "observation": None if physical.observation is None else execution_to_wire("ProcessObservation", physical.observation),
                "spec_digest": physical.spec_digest, "error_code": physical.error_code, "truncated": physical.truncated,
                "observed_at": physical.observed_at, "stdout_sha256": EvidenceDocument(physical.stdout).sha256,
                "stderr_sha256": EvidenceDocument(physical.stderr).sha256},
            "effective_result": result, "disposed": doc.get("process_result", {}).get("disposed", False),
            "report_verified": report is not None, "counts": None if report is None else {
                "tests": report.tests, "failures": report.failures, "errors": report.errors, "skipped": report.skipped,
                "expected_failures": report.expected_failures, "unexpected_successes": report.unexpected_successes},
            "uncertainty_reasons": sorted(set(reasons)), "validation_status": "inconclusive",
            "applicability_reason": "VALIDATION_APPLICABILITY_NOT_IMPLEMENTED"}
        try:
            result_bytes = _encoded(observed)
        except (ValueError, ContractError):
            result_bytes = b""  # The complete collector evidence is retained separately.
        if not result_bytes or len(result_bytes) > 65536:
            # A compact incomplete observation keeps the original process facts;
            # the complete bounded C evidence still contains its original reasons.
            observed["uncertainty_reasons"] = ["VALIDATION_RESULT_SUMMARY_LIMIT"]
            observed["counts"] = None
            observed["report_verified"] = False
            result_bytes = _encoded(observed)
        owned.documents["result"] = (result_bytes, "validation_result")
        owned.result = observed
        owned.post_complete = True
        self._publish(owned)

    def _publish(self, owned: _OwnedCapture) -> None:
        limits = ValidationArtifactLimits(**owned.request["options"]["artifact_limits"])
        values = list(owned.documents.values())
        if (len(values) > limits.max_documents or any(len(content) > limits.max_document_bytes for content, _ in values)
                or sum(len(content) for content, _ in values) > limits.max_total_bytes):
            raise AdmissionDenied("VALIDATION_ARTIFACT_LIMIT")
        for name, (content, _) in owned.documents.items():
            prior = owned.publications.get(name)
            if prior is None:
                owned.publications[name] = self.store.publish_raw(owned.capture.spec.run_id, content)
            elif prior.reference.sha256 != EvidenceDocument(content).sha256 or prior.reference.size_bytes != len(content):
                raise IdempotencyConflict("Validation publication changed")

    @staticmethod
    def _references(owned: _OwnedCapture) -> dict[str, Any]:
        return {name: {"reference": _wire(record), "kind": owned.documents[name][1]}
                for name, record in owned.publications.items()}

    def _register(self, tx: SqliteUnitOfWork, owned: _OwnedCapture) -> None:
        for name, record in owned.publications.items():
            self.registry.register(tx, record, kind=owned.documents[name][1], created_at=utc_timestamp(self.scheduler.clock()))

    def settle_in(self, tx: SqliteUnitOfWork, doc: dict[str, Any], *, adopted: bool) -> None:
        row = self._original(tx, doc)
        if row is None:
            return
        with self._lock:
            owned = self._captures.get(row["call_id"])
        if owned is None or not owned.post_complete or owned.result is None:
            return
        if set(owned.publications) != set(owned.documents):
            raise AdmissionDenied("VALIDATION_PUBLICATION_INCOMPLETE")
        if owned.request_hash != row["request_hash"]:
            raise AdmissionDenied("VALIDATION_REQUEST_MISMATCH")
        self._source(tx, owned.request["options"]["source_ref"], row["run_id"])
        self._source(tx, owned.request["options"]["request"]["requirements_ref"], row["run_id"])
        self._register(tx, owned)
        current = tx.execute("SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?", (row["run_id"],)).fetchone()
        assert current is not None
        applicability = {"validation_status": "inconclusive", "tool_adopted": adopted,
            "current_received_input_seq": current[0], "current_applied_input_seq": current[1], "current_context_revision": current[2],
            "reason": "VALIDATION_APPLICABILITY_NOT_IMPLEMENTED"}
        tx.execute("INSERT INTO validation_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            "validation_" + uuid4().hex, row["call_id"], row["run_id"], owned.request_hash, owned.capture.capture_id,
            owned.publications["result"].reference.artifact_id, _encoded(owned.result).decode(),
            _encoded(self._references(owned)).decode(), "inconclusive", _encoded(applicability).decode(),
            row["supersedes_id"], utc_timestamp(self.scheduler.clock())))

    def settled(self, call_id: str) -> None:
        with self._lock:
            self._requests.pop(call_id, None)
            self._request_publications.pop(call_id, None)
            owned = self._captures.get(call_id)
            if owned is not None:
                owned.settled = True
                del self._captures[call_id]

    def discard_unstarted(self, call_id: str) -> None:
        """Forget only read-only capture state after durable never-started cleanup."""
        with self.database.snapshot() as connection:
            row = connection.execute("SELECT result FROM tool_calls WHERE id=? AND status IN ('denied','cancelled')", (call_id,)).fetchone()
        if row is None or loads(row[0]).get("kind") != "not_started":
            raise AdmissionDenied("VALIDATION_NOT_STARTED_UNVERIFIED")
        self.settled(call_id)

