"""Read current scope applicability without changing historical validation facts."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from dataclasses import asdict, dataclass
from hashlib import sha256
import sqlite3
import time
from typing import Any, Literal

from contracts.validation import loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.tool_execution.ports import ExecutionError
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.tools.validation_facts import (
    EnvironmentSelection, EvidenceDocument, InputManifest, ManifestEntry, ManifestSelection,
    ValidationFactsError, ValidationLimits,
)
from devflow.workspaces.models import FileIdentity, WorkspaceError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.input_manifest import ManifestCollector, validate_input_manifest, validate_manifest_selection
from devflow.tools.unittest_report import parse_unittest_report
from devflow.tools.validation_documents import canonical_document
from devflow.tools.validation_environment import PythonEnvironmentCollector, environment_from_document
from devflow.runtime.validation_child_environment import capture_child_environment, expected_environment


ValidationStatus = Literal["passed", "failed", "inconclusive"]


@dataclass(frozen=True, slots=True)
class ValidationApplicability:
    validation_id: str
    call_id: str
    scope_id: str
    result_ref: ArtifactRef
    test_outcome: ValidationStatus
    current_status: ValidationStatus
    reasons: tuple[str, ...]
    observed_at: str
    input_fingerprint: str | None
    environment_fingerprint: str | None
    atomic_snapshot: bool = False


class ValidationApplicabilityService:
    """Trusted read capability for one original scope, never whole-Run acceptance."""

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore) -> None:
        self.scheduler, self.store = scheduler, store
        self.database = scheduler.database

    def inspect(self, identity: GraphIdentity, validation_id: str, *,
                requirements_ref: ArtifactRef) -> ValidationApplicability:
        validate("common.schema.json", validation_id, "Id", version=2)
        if type(requirements_ref) is not ArtifactRef or requirements_ref.classification != "restricted_raw":
            raise AdmissionDenied("VALIDATION_REQUIREMENTS_INVALID")
        try:
            self.scheduler.lease.require_held()
            with self.database.snapshot() as db:
                state = self._state(db, identity, validation_id)
                if db.execute("SELECT 1 FROM artifacts WHERE id=? AND run_id=? AND classification='restricted_raw'",
                              (requirements_ref.artifact_id, identity.run_id)).fetchone() is None:
                    raise AdmissionDenied("VALIDATION_REQUIREMENTS_INVALID")
                requested = self._reference(db, identity.run_id, requirements_ref.artifact_id)
                if requested != requirements_ref:
                    raise AdmissionDenied("VALIDATION_REQUIREMENTS_INVALID")
            if requirements_ref.size_bytes > 16 * 1024 * 1024:
                raise AdmissionDenied("VALIDATION_REQUIREMENTS_TOO_LARGE")
            self.store.read_internal(requirements_ref, run_id=identity.run_id)
            return self._inspect(identity, state, requirements_ref)
        except (ArtifactError, StorageError, sqlite3.DatabaseError, OSError):
            self.scheduler.health.storage_fault("VALIDATION_APPLICABILITY_STORAGE_FAILED")
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            if isinstance(error, AdmissionDenied):
                raise
            self.scheduler.health.storage_fault("VALIDATION_APPLICABILITY_STORAGE_FAILED")
            raise StorageError("VALIDATION_RECORD_CORRUPT") from error

    def _state(self, db: sqlite3.Connection, identity: GraphIdentity, validation_id: str) -> dict[str, Any]:
        run = db.execute("SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or identity != GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                                    run["graph_version"], run["state_schema_version"]):
            raise AdmissionDenied("VALIDATION_IDENTITY_CONFLICT")
        record = db.execute("SELECT * FROM validation_records WHERE id=? AND run_id=?",
                            (validation_id, identity.run_id)).fetchone()
        if record is None:
            raise AdmissionDenied("VALIDATION_RECORD_UNAVAILABLE")
        request = db.execute("SELECT * FROM validation_requests WHERE call_id=?", (record["call_id"],)).fetchone()
        capture = db.execute("SELECT * FROM validation_precaptures WHERE call_id=?", (record["call_id"],)).fetchone()
        call = db.execute("SELECT * FROM tool_calls WHERE id=?", (record["call_id"],)).fetchone()
        if request is None or capture is None or call is None:
            raise StorageError("VALIDATION_RECORD_INCOMPLETE")
        related = db.execute("SELECT v.call_id,v.supersedes_id,r.id FROM validation_requests v "
            "LEFT JOIN validation_records r ON r.call_id=v.call_id WHERE v.run_id=? AND v.scope_id=? "
            "ORDER BY v.rowid LIMIT 129", (identity.run_id, request["scope_id"])).fetchall()
        if len(related) > 128:
            raise AdmissionDenied("VALIDATION_HISTORY_LIMIT")
        # Accounting events can advance while validation samples the project.
        # The Run version and all business fields still fence applicability.
        run_state = dict(run)
        del run_state["last_event_seq"]
        return {"run": run_state, "record": dict(record), "request": dict(request),
                "capture": dict(capture), "call": dict(call), "related": [dict(row) for row in related]}

    @staticmethod
    def _reference(db: sqlite3.Connection, run_id: str, identifier: str, kind: str | None = None) -> ArtifactRef:
        row = db.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?", (identifier, run_id)).fetchone()
        if row is None or row["classification"] != "restricted_raw" or kind is not None and row["kind"] != kind:
            raise StorageError("VALIDATION_ARTIFACT_MISSING")
        return ArtifactRef(row["id"], row["content_hash"], row["size"], row["classification"])

    def _material(self, identity: GraphIdentity, state: dict[str, Any]) -> tuple[dict[str, bytes], ArtifactRef]:
        record, request, capture = state["record"], state["request"], state["capture"]
        documents, before = loads(record["documents"]), loads(capture["documents"])
        if type(documents) is not dict or not 1 <= len(documents) <= 64 or type(before) is not dict:
            raise StorageError("VALIDATION_DOCUMENT_LIMIT")
        if any(documents.get(name) != value for name, value in before.items()):
            raise StorageError("VALIDATION_CAPTURE_MISMATCH")
        references: dict[str, ArtifactRef] = {}
        with self.database.snapshot() as db:
            for name, value in documents.items():
                if type(name) is not str or type(value) is not dict or set(value) != {"reference", "kind"}:
                    raise StorageError("VALIDATION_DOCUMENT_CORRUPT")
                reference = ArtifactRef(**value["reference"])
                if self._reference(db, identity.run_id, reference.artifact_id, value["kind"]) != reference:
                    raise StorageError("VALIDATION_ARTIFACT_MISMATCH")
                references[name] = reference
            result_ref = self._reference(db, identity.run_id, record["result_ref"], "validation_result")
            references["request"] = self._reference(db, identity.run_id, request["request_ref"], "validation_request")
        if (references.get("result") != result_ref or "request" in documents
                or references["capture"].artifact_id != capture["capture_ref"]
                or any(ref.size_bytes > 16 * 1024 * 1024 for ref in references.values())
                or sum(ref.size_bytes for ref in references.values()) > 128 * 1024 * 1024):
            raise StorageError("VALIDATION_DOCUMENT_LIMIT")
        material = {name: self.store.read_internal(ref, run_id=identity.run_id) for name, ref in references.items()}
        if (material["request"] != request["document"].encode() or material["result"] != record["observed_result"].encode()
                or references["request"].sha256 != request["request_hash"]
                or record["request_hash"] != request["request_hash"] or capture["request_hash"] != request["request_hash"]
                or record["capture_id"] != capture["capture_id"] or record["supersedes_id"] != request["supersedes_id"]):
            raise StorageError("VALIDATION_RECORD_MISMATCH")
        return material, result_ref

    def _inspect(self, identity: GraphIdentity, state: dict[str, Any], requirements: ArtifactRef) -> ValidationApplicability:
        material, result_ref = self._material(identity, state)
        record, request, call, run = (state[key] for key in ("record", "request", "call", "run"))
        value, observed = loads(material["request"]), loads(material["result"])
        options, invocation = value["options"], loads(call["request"])
        original, config = options["request"], loads(run["config_snapshot"])
        if (options["identity"] != invocation["identity"] or options["call_id"] != call["id"]
                or request["run_id"] != identity.run_id or call["run_id"] != identity.run_id
                or value["arguments"] != invocation["arguments"] or observed["request_hash"] != request["request_hash"]
                or observed["capture_id"] != record["capture_id"]
                or original["requirements_ref"]["artifact_id"] != request["requirements_ref"]
                or options["source_ref"]["artifact_id"] != request["source_ref"]
                or original["selection"]["scope_id"] != request["scope_id"]
                or call["reservation_id"] != state["capture"]["reservation_id"]
                or options["workspace_id"] != config["workspace_id"]
                or options["root_identity"] != config["root_identity"]
                or options["execution_policy_digest"] != config["execution_policy_digest"]
                or call["result"] is None or loads(call["result"]) != observed["effective_result"]):
            raise StorageError("VALIDATION_ORIGINAL_CALL_MISMATCH")
        reasons = set(observed["uncertainty_reasons"])
        if any(type(reason) is not str or not reason for reason in reasons):
            raise StorageError("VALIDATION_REASONS_CORRUPT")
        if original["requirements_ref"] != asdict(requirements):
            reasons.add("VALIDATION_REQUIREMENTS_CHANGED")
        if (request["execution_epoch"], options["based_input_seq"], options["context_revision"]) != (
                identity.execution_epoch, run["applied_input_seq"], run["context_revision"]):
            reasons.add("VALIDATION_CONTEXT_CHANGED")
        if run["received_input_seq"] != run["applied_input_seq"]:
            reasons.add("VALIDATION_INPUTS_PENDING")
        related = state["related"]
        superseded = {row["supersedes_id"] for row in related if row["supersedes_id"] is not None}
        if record["id"] in superseded:
            reasons.add("VALIDATION_SUPERSEDED")
        if any(row["id"] is None for row in related):
            reasons.add("VALIDATION_RERUN_PENDING")
        if sum(row["id"] is not None and row["id"] not in superseded for row in related) > 1:
            reasons.add("VALIDATION_RERUN_AMBIGUOUS")
        limits = ValidationLimits(**original["limits"])
        self._original_documents(material, value, limits)
        expected = expected_environment(value, config["canonical_root"])
        if expected is not None and "evidence" in material:
            evidence = loads(material["evidence"])
            if evidence.get("expected_environment") != expected.document.sha256:
                raise StorageError("VALIDATION_EXPECTED_ENVIRONMENT_MISMATCH")
        outcome = self._test_outcome(material, observed, value, limits, reasons)
        fingerprints: tuple[str | None, str | None] = (None, None)
        try:
            fingerprints = self._current(config, original, material, reasons, limits)
        except (ValidationFactsError, WorkspaceError, ExecutionError, OSError):
            reasons.add("VALIDATION_CURRENT_FACTS_UNAVAILABLE")
        with self.database.snapshot() as db:
            final = self._state(db, identity, record["id"])
            if any(final[key] != state[key] for key in ("record", "request", "capture")):
                raise StorageError("VALIDATION_RECORD_CHANGED")
            if final != state:
                reasons.add("VALIDATION_STATE_CHANGED_DURING_OBSERVATION")
        health = self.scheduler.health.snapshot()
        if health.status != "healthy" or health.maintenance_reasons:
            reasons.add("VALIDATION_BACKEND_NOT_READY")
        status: ValidationStatus = "inconclusive" if reasons else outcome
        return ValidationApplicability(record["id"], call["id"], request["scope_id"], result_ref,
            outcome, status, tuple(sorted(reasons)), utc_timestamp(self.scheduler.clock()), *fingerprints)

    @staticmethod
    def _original_documents(material: dict[str, bytes], request: dict[str, Any], limits: ValidationLimits) -> None:
        for stage in ("before", "after"):
            name = "manifest_" + stage
            if name not in material:
                continue
            value = loads(material[name])
            selection = value["selection"]
            if selection != request["options"]["request"]["selection"]:
                raise StorageError("VALIDATION_SCOPE_MISMATCH")
            manifest = InputManifest(ManifestSelection(selection["scope_id"], tuple(selection["roots"]),
                tuple(selection["required_files"]), tuple(selection["excluded_roots"]), selection["version"]),
                FileIdentity(**value["root_identity"]), tuple(ManifestEntry(**{**entry,
                    "identity": None if entry["identity"] is None else FileIdentity(**entry["identity"])})
                    for entry in value["entries"]), value["coverage"], tuple(value["uncertainty_reasons"]),
                tuple(value["observed_changes"]), EvidenceDocument(material[name]),
                EvidenceDocument(material["input_" + stage]))
            validate_input_manifest(manifest, limits=limits)
        for name, content in material.items():
            if name in {"environment_before", "environment_after", "child_environment_before", "child_environment_after"}:
                environment_from_document(EvidenceDocument(content), limits=limits)
        if "evidence" not in material:
            return
        evidence = loads(material["evidence"])
        links = {"manifest_before": "manifest_before", "manifest_after": "manifest_after",
            "input_fingerprint_before": "input_before", "input_fingerprint_after": "input_after",
            "environment_before": "environment_before", "environment_after": "environment_after",
            "runner_sha256": "runner", "interpreter_sha256": "interpreter"}
        if any(evidence[key] != sha256(material[name]).hexdigest() for key, name in links.items()):
            raise StorageError("VALIDATION_EVIDENCE_MISMATCH")
        if (evidence["spec"]["call_id"] != request["options"]["call_id"]
                or evidence["spec"]["run_id"] != request["options"]["identity"]["run_id"]
                or evidence["report_nonce"] != request["report"]["nonce"]
                or evidence["report_path"] != request["report"]["path"]):
            raise StorageError("VALIDATION_EVIDENCE_MISMATCH")

    @staticmethod
    def _test_outcome(material: dict[str, bytes], observed: dict[str, Any], request: dict[str, Any],
                      limits: ValidationLimits, reasons: set[str]) -> ValidationStatus:
        if observed["report_verified"] is not True or "report" not in material:
            reasons.add("VALIDATION_REPORT_UNVERIFIED")
            return "inconclusive"
        report = parse_unittest_report(material["report"], limits=limits)
        if (material["child_environment_before"] != report.before_environment.document.content
                or material["child_environment_after"] != report.after_environment.document.content):
            raise StorageError("VALIDATION_CHILD_ENVIRONMENT_MISMATCH")
        counts = {key: getattr(report, key) for key in
                  ("tests", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")}
        if (counts != observed["counts"] or report.call_id != request["options"]["call_id"]
                or report.nonce != request["report"]["nonce"]
                or report.argv != (request["arguments"]["command"]["executable"],
                                   *request["arguments"]["command"]["argv"])):
            raise StorageError("VALIDATION_REPORT_MISMATCH")
        evidence = loads(material["evidence"])
        if evidence["report_sha256"] != sha256(material["report"]).hexdigest() or evidence["report_verified"] is not True:
            raise StorageError("VALIDATION_EVIDENCE_MISMATCH")
        reasons.update(evidence["uncertainty_reasons"])
        for stage in ("before", "after"):
            manifest = loads(material["manifest_" + stage])
            if manifest["coverage"] != "complete":
                reasons.add("VALIDATION_ORIGINAL_COVERAGE_INCOMPLETE")
        if evidence["observed_changes"]:
            reasons.add("VALIDATION_INPUT_CHANGED_DURING_EXECUTION")
        if report.skipped or report.expected_failures:
            reasons.add("VALIDATION_CASES_NOT_PASSED")
        physical = observed["physical"]
        failed = bool(report.failures or report.errors or report.unexpected_successes)
        if (physical is None or physical["observation"]["state"] != "stopped"
                or physical["observation"]["tree_stopped"] is not True
                or physical["observation"]["writers_drained"] is not True
                or physical["observation"]["active_processes"] != 0
                or physical["observation"]["exit_code"] != int(failed)
                or observed["effective_result"]["kind"] != "completed"
                or observed["effective_result"]["outcome"] not in {"succeeded", "failed"}
                or observed["disposed"] is not True):
            reasons.add("VALIDATION_PROCESS_UNVERIFIED")
        return "failed" if failed else "inconclusive" if report.skipped or report.expected_failures else "passed"

    def _current(self, config: dict[str, Any], request: dict[str, Any], material: dict[str, bytes],
                 reasons: set[str], limits: ValidationLimits) -> tuple[str, str]:
        value = request["selection"]
        selection = ManifestSelection(value["scope_id"], tuple(value["roots"]), tuple(value["required_files"]),
                                      tuple(value["excluded_roots"]), value["version"])
        validate_manifest_selection(selection, limits)
        value = request["environment"]
        environment = EnvironmentSelection(tuple(value["distributions"]), tuple(value["environment_names"]),
            tuple(tuple(item) for item in value["configuration"]), value["version"])
        deadline = time.monotonic() + 60

        def checkpoint() -> None:
            self.scheduler.lease.require_held()
            if time.monotonic() >= deadline:
                raise ValidationFactsError("VALIDATION_COLLECTION_TIMEOUT")

        workspace = WindowsWorkspace(config["canonical_root"], max_file_bytes=limits.max_file_bytes)
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != config["root_identity"]:
            raise ValidationFactsError("WORKSPACE_IDENTITY_CHANGED")
        current = ManifestCollector(workspace, selection=selection,
            access_guard=lambda path, operation: is_permitted_workspace_path(path), checkpoint=checkpoint, limits=limits).capture()
        original_request = loads(material["request"])
        expected = expected_environment(original_request, config["canonical_root"])
        if expected is None:
            environment_now = PythonEnvironmentCollector(selection=environment, limits=limits).capture_current()
        else:
            from devflow.tools.validation_evidence import ReportRequest

            report = ReportRequest(**{**original_request["report"], "environment": environment})
            identity = original_request["options"]["identity"]
            binding = capture_child_environment(run_id=identity["run_id"], workspace_id=config["workspace_id"],
                run_epoch=identity["execution_epoch"], execution_policy_digest=config["execution_policy_digest"],
                executable=request["executable"], root=config["canonical_root"], report=report, limits=limits,
                checkpoint=checkpoint)
            environment_now = environment_from_document(canonical_document(binding["environment"],
                maximum=limits.max_document_bytes), limits=limits)
            if environment_now.fingerprint != expected.fingerprint:
                reasons.add("VALIDATION_ENVIRONMENT_CHANGED")
            original_binding = original_request["environment_binding"]
            if (binding["runner_path"] != original_binding["runner_path"]
                    or binding["runner_sha256"] != original_binding["runner_sha256"]):
                reasons.add("VALIDATION_RUNNER_CHANGED")
        checkpoint()
        if current.coverage != "complete":
            reasons.add("VALIDATION_CURRENT_COVERAGE_INCOMPLETE")
        reasons.update(current.uncertainty_reasons)
        reasons.update(environment_now.uncertainty_reasons)
        if any(name not in material for name in ("input_before", "input_after", "child_environment_before", "child_environment_after")):
            reasons.add("VALIDATION_COMPARISON_INCOMPLETE")
        else:
            if current.input_fingerprint.content != material["input_before"] or material["input_before"] != material["input_after"]:
                reasons.add("VALIDATION_INPUT_CHANGED")
            before = environment_from_document(EvidenceDocument(material["child_environment_before"]), limits=limits)
            after = environment_from_document(EvidenceDocument(material["child_environment_after"]), limits=limits)
            if environment_now.fingerprint != before.fingerprint or before.fingerprint != after.fingerprint:
                reasons.add("VALIDATION_ENVIRONMENT_CHANGED")
        return current.input_fingerprint.sha256, environment_now.fingerprint.sha256
