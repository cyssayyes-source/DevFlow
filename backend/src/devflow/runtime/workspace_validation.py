"""Trusted workspace unittest policies and immutable per-Run acceptance selection."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
import sqlite3
from typing import Any, cast

from contracts.validation import loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.tools.types import ArtifactRef as WireRef
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection, ValidationLimits
from devflow.workspaces.models import WorkspaceError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.validation_applicability import ValidationApplicabilityService
from devflow.runtime.validation_records import ValidationRequest, _encoded
from devflow.runtime.validation_requirements import ValidationAssessment, ValidationRequirementsService


POLICY_PROFILE = "devflow.workspace-validation-policy.v1"
_EMPTY_POLICY = _encoded({"profile": POLICY_PROFILE, "scopes": []})
_PLACEHOLDER = ArtifactRef("validation_policy_template", "0" * 64, 0, "restricted_raw")
_MAX_VERSION = 9_007_199_254_740_991


@dataclass(frozen=True, slots=True)
class UnittestScope:
    executable: str
    selection: ManifestSelection
    environment: EnvironmentSelection
    report_directory: str
    start_directory: str = "."
    top_level_directory: str = "."
    pattern: str = "test*.py"
    timeout_seconds: int = 30
    max_output_bytes: int = 65536
    limits: ValidationLimits = field(default_factory=ValidationLimits)

    def request(self, requirements_ref: ArtifactRef, *, supersedes_id: str | None = None) -> ValidationRequest:
        return ValidationRequest(**asdict(self) | {
            "selection": self.selection, "environment": self.environment, "limits": self.limits,
            "requirements_ref": cast(WireRef, asdict(requirements_ref)), "supersedes_id": supersedes_id})

    @classmethod
    def module(cls, module: str, **options: Any) -> UnittestScope:
        """Select one module file through the original unittest discovery runner."""
        if type(module) is not str or re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module, re.ASCII) is None:
            raise ValueError("An explicit dotted unittest module is required")
        path = PurePosixPath(*module.split("."))
        return cls(**options, start_directory=str(path.parent), pattern=path.name + ".py")


def _scope(value: dict[str, Any]) -> UnittestScope:
    selection, environment = value["selection"], value["environment"]
    return UnittestScope(**{**value,
        "selection": ManifestSelection(selection["scope_id"], tuple(selection["roots"]),
            tuple(selection["required_files"]), tuple(selection["excluded_roots"]), selection["version"]),
        "environment": EnvironmentSelection(tuple(environment["distributions"]), tuple(environment["environment_names"]),
            tuple(tuple(item) for item in environment["configuration"]), environment["version"]),
        "limits": ValidationLimits(**value["limits"])})


def policy_document(scopes: tuple[UnittestScope, ...]) -> bytes:
    if type(scopes) is not tuple or len(scopes) > 16 or any(type(scope) is not UnittestScope for scope in scopes):
        raise AdmissionDenied("VALIDATION_POLICY_INVALID")
    if scopes:
        try:
            ValidationRequirementsService._selection(tuple(scope.request(_PLACEHOLDER) for scope in scopes), _PLACEHOLDER)
        except WorkspaceError as error:
            raise AdmissionDenied("VALIDATION_POLICY_INVALID") from error
        for scope in scopes:
            covered = any(root == "." or scope.start_directory == root or scope.start_directory.startswith(root + "/")
                          for root in scope.selection.roots)
            excluded = any(scope.start_directory == root or scope.start_directory.startswith(root + "/")
                           for root in scope.selection.excluded_roots)
            if not covered or excluded or type(scope.timeout_seconds) is not int or scope.timeout_seconds > 60 \
                    or type(scope.max_output_bytes) is not int or scope.max_output_bytes > 1024 * 1024:
                raise AdmissionDenied("VALIDATION_POLICY_INVALID")
    content = _encoded({"profile": POLICY_PROFILE,
        "scopes": [asdict(scope) for scope in sorted(scopes, key=lambda scope: scope.selection.scope_id)]})
    if len(content) > 1024 * 1024:
        raise AdmissionDenied("VALIDATION_POLICY_LIMIT")
    return content


def _decode(content: str, digest: str) -> tuple[UnittestScope, ...]:
    if len(content.encode()) > 1024 * 1024 or sha256(content.encode()).hexdigest() != digest:
        raise StorageError("VALIDATION_POLICY_CORRUPT")
    try:
        value = loads(content)
        if set(value) != {"profile", "scopes"} or value["profile"] != POLICY_PROFILE or type(value["scopes"]) is not list:
            raise ValueError("Invalid policy document")
        scopes = tuple(_scope(scope) for scope in value["scopes"])
        if policy_document(scopes) != content.encode():
            raise ValueError("Noncanonical policy document")
        return scopes
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise StorageError("VALIDATION_POLICY_CORRUPT") from error


@dataclass(frozen=True, slots=True)
class WorkspaceValidationPolicy:
    workspace_id: str
    version: int
    sha256: str
    scopes: tuple[UnittestScope, ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class FrozenRunValidation:
    run_id: str
    workspace_id: str
    policy_version: int | None
    policy_sha256: str
    scopes: tuple[UnittestScope, ...]
    requirements_ref: ArtifactRef | None

    def requests(self) -> tuple[ValidationRequest, ...]:
        if not self.scopes:
            return ()
        if self.requirements_ref is None:
            raise StorageError("VALIDATION_REQUIREMENTS_MISSING")
        return tuple(scope.request(self.requirements_ref) for scope in self.scopes)


@dataclass(frozen=True, slots=True)
class ValidationCompletionObservation:
    identity: GraphIdentity
    frozen: FrozenRunValidation | None
    assessment: ValidationAssessment | None
    source_stamp: bytes

    @property
    def status(self) -> str:
        return self.assessment.current_status if self.assessment else "not_run"


class WorkspaceValidationPolicies:
    """Configuration/freeze capability for trusted composition, never execution authority.

    An empty policy explicitly disables required tests for future Runs. Historical
    versions and each Run's selection are retained; reconfiguration is not a rerun.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore) -> None:
        self.scheduler, self.store, self.database = scheduler, store, scheduler.database
        self.registry = SqliteArtifactRegistry(self.database)
        self.requirements = ValidationRequirementsService(ValidationApplicabilityService(scheduler, store))

    def owns_artifacts(self, directory: Path) -> bool:
        """Require the original registration database and leased artifact directory."""
        registry = self.store.registry
        return (isinstance(registry, SqliteArtifactRegistry)
                and registry.database is self.database
                and self.store.root.resolve() == directory.resolve() / "artifacts")

    def _fault(self) -> None:
        self.scheduler.health.storage_fault("VALIDATION_POLICY_STORAGE_FAILED")

    @staticmethod
    def parse_scope(value: dict[str, Any]) -> UnittestScope:
        return _scope(value)

    @staticmethod
    def record_document(record: object) -> bytes:
        if type(record) is not WorkspaceValidationPolicy:
            raise StorageError("VALIDATION_POLICY_RECORD_CORRUPT")
        return _encoded(asdict(record))

    @staticmethod
    def _latest(db: sqlite3.Connection | SqliteUnitOfWork, workspace_id: str) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, db.execute("SELECT * FROM workspace_validation_policies "
            "WHERE workspace_id=? ORDER BY version DESC LIMIT 1", (workspace_id,)).fetchone())

    def configure(self, workspace_id: str, scopes: tuple[UnittestScope, ...], *,
                  expected_version: int | None, idempotency_key: str) -> WorkspaceValidationPolicy:
        validate("common.schema.json", workspace_id, "Id", version=2)
        validate("common.schema.json", idempotency_key, "Id", version=2)
        if expected_version is not None and (type(expected_version) is not int or not 1 <= expected_version < _MAX_VERSION):
            raise ValueError("An exact previous policy version is required")
        content = policy_document(scopes)
        request = {"workspace_id": workspace_id, "expected_version": expected_version, "policy": loads(content)}
        with self.scheduler.health.lifecycle.operation():
            try:
                with self.database.transaction() as tx:
                    self.scheduler.require_ready()
                    prior = tx.find_receipt("workspace_validation:" + workspace_id, idempotency_key, request)
                    if prior is not None:
                        version = prior.response_body["version"]
                        row = tx.execute("SELECT * FROM workspace_validation_policies WHERE workspace_id=? AND version=?",
                                         (workspace_id, version)).fetchone()
                        if row is None:
                            raise StorageError("VALIDATION_POLICY_RECEIPT_MISMATCH")
                        record = self._record(row)
                        if prior.response_body != {"workspace_id": record.workspace_id, "version": record.version,
                                                   "sha256": record.sha256}:
                            raise StorageError("VALIDATION_POLICY_RECEIPT_MISMATCH")
                        return record
                    if tx.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is None:
                        raise AdmissionDenied("WORKSPACE_NOT_AVAILABLE")
                    current = self._latest(tx, workspace_id)
                    if (current["version"] if current else None) != expected_version:
                        raise AdmissionDenied("VALIDATION_POLICY_VERSION_CONFLICT")
                    version, now = (expected_version or 0) + 1, utc_timestamp(self.scheduler.clock())
                    digest = sha256(content).hexdigest()
                    tx.execute("INSERT INTO workspace_validation_policies VALUES (?,?,?,?,?)",
                               (workspace_id, version, content.decode(), digest, now))
                    tx.store_receipt("workspace_validation:" + workspace_id, idempotency_key, request, 200,
                                     {"workspace_id": workspace_id, "version": version, "sha256": digest}, now)
                    tx.commit()
                return WorkspaceValidationPolicy(workspace_id, version, digest, _decode(content.decode(), digest), now)
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
                self._fault()
                raise

    @staticmethod
    def _record(row: sqlite3.Row) -> WorkspaceValidationPolicy:
        return WorkspaceValidationPolicy(row["workspace_id"], row["version"], row["policy_hash"],
            _decode(row["document"], row["policy_hash"]), row["created_at"])

    def current(self, workspace_id: str) -> WorkspaceValidationPolicy | None:
        validate("common.schema.json", workspace_id, "Id", version=2)
        with self.scheduler.health.lifecycle.operation():
            try:
                self.scheduler.require_ready()
                with self.database.snapshot() as db:
                    if db.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is None:
                        raise AdmissionDenied("WORKSPACE_NOT_AVAILABLE")
                    row = self._latest(db, workspace_id)
                return self._record(row) if row else None
            except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
                self._fault()
                raise

    @staticmethod
    def _frozen(db: sqlite3.Connection | SqliteUnitOfWork, run_id: str) -> FrozenRunValidation | None:
        row = db.execute("SELECT * FROM run_validation_policies WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        scopes = _decode(row["document"], row["policy_hash"])
        reference = None
        if row["requirements_ref"] is not None:
            ref = db.execute("SELECT * FROM artifacts WHERE id=? AND run_id=? AND kind='validation_requirements'",
                             (row["requirements_ref"], run_id)).fetchone()
            if ref is None or ref["classification"] != "restricted_raw":
                raise StorageError("VALIDATION_REQUIREMENTS_MISSING")
            reference = ArtifactRef(ref["id"], ref["content_hash"], ref["size"], ref["classification"])
        if bool(scopes) != (reference is not None):
            raise StorageError("VALIDATION_POLICY_CORRUPT")
        if row["policy_version"] is not None:
            original = db.execute("SELECT document,policy_hash FROM workspace_validation_policies "
                "WHERE workspace_id=? AND version=?", (row["workspace_id"], row["policy_version"])).fetchone()
            if original is None or tuple(original) != (row["document"], row["policy_hash"]):
                raise StorageError("VALIDATION_POLICY_CORRUPT")
        elif row["document"].encode() != _EMPTY_POLICY:
            raise StorageError("VALIDATION_POLICY_CORRUPT")
        return FrozenRunValidation(run_id, row["workspace_id"], row["policy_version"], row["policy_hash"], scopes, reference)

    def freeze_run(self, run_id: str) -> FrozenRunValidation:
        """Call after Run creation and before schedule; replay returns the original selection."""
        validate("common.schema.json", run_id, "Id", version=2)
        with self.scheduler.health.lifecycle.operation():
            try:
                self.scheduler.require_ready()
                with self.database.snapshot() as db:
                    prior = self._frozen(db, run_id)
                    if prior is not None:
                        return prior
                    run = db.execute("SELECT r.*,i.trigger_message_id FROM runs r JOIN run_inputs i ON i.run_id=r.id "
                                     "WHERE r.id=?", (run_id,)).fetchone()
                    if run is None or run["status"] != "queued" or run["execution_epoch"] != 0:
                        raise AdmissionDenied("VALIDATION_POLICY_FREEZE_REQUIRES_NEW_RUN")
                    policy = self._latest(db, run["workspace_id"])
                    content = policy["document"].encode() if policy else _EMPTY_POLICY
                    digest = policy["policy_hash"] if policy else sha256(content).hexdigest()
                    scopes = _decode(content.decode(), digest)
                publication = self.store.publish_raw(run_id, _encoded({
                    "profile": "devflow.run-validation-requirements.v1", "run_id": run_id,
                    "policy_sha256": digest, "trigger_message_id": run["trigger_message_id"]})) if scopes else None
                with self.database.transaction() as tx:
                    self.scheduler.require_ready()
                    prior = self._frozen(tx, run_id)
                    if prior is not None:
                        return prior
                    current = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                    latest = self._latest(tx, run["workspace_id"])
                    if (current is None or current["status"] != "queued" or current["execution_epoch"] != 0
                            or current["version"] != run["version"]
                            or (dict(latest) if latest else None) != (dict(policy) if policy else None)):
                        raise AdmissionDenied("VALIDATION_POLICY_FREEZE_BASIS_CHANGED")
                    now = utc_timestamp(self.scheduler.clock())
                    if publication is not None:
                        self.registry.register(tx, publication, kind="validation_requirements", created_at=now)
                    tx.execute("INSERT INTO run_validation_policies VALUES (?,?,?,?,?,?,?)", (
                        run_id, run["workspace_id"], policy["version"] if policy else None,
                        content.decode(), digest, publication.reference.artifact_id if publication else None, now))
                    result = self._frozen(tx, run_id)
                    if result is None:
                        raise StorageError("VALIDATION_POLICY_FREEZE_MISSING")
                    tx.commit()
                return result
            except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
                self._fault()
                raise

    def frozen(self, run_id: str) -> FrozenRunValidation | None:
        validate("common.schema.json", run_id, "Id", version=2)
        with self.scheduler.health.lifecycle.operation():
            try:
                self.scheduler.require_ready()
                with self.database.snapshot() as db:
                    result = self._frozen(db, run_id)
                if result and result.requirements_ref:
                    self.store.read_internal(result.requirements_ref, run_id=run_id)
                return result
            except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
                self._fault()
                raise

    def _stamp(self, db: sqlite3.Connection | SqliteUnitOfWork, identity: GraphIdentity,
               frozen: FrozenRunValidation | None) -> bytes:
        current = self._frozen(db, identity.run_id)
        if current != frozen:
            raise AdmissionDenied("VALIDATION_POLICY_CHANGED")
        if frozen is None or not frozen.scopes:
            run = db.execute("SELECT workspace_id FROM runs WHERE id=?", (identity.run_id,)).fetchone()
            if run is None:
                raise AdmissionDenied("VALIDATION_IDENTITY_CONFLICT")
            if frozen is None and self._latest(db, run["workspace_id"]) is not None:
                raise AdmissionDenied("VALIDATION_POLICY_NOT_FROZEN")
            return _encoded({"frozen": asdict(current) if current else None})
        selected = self.requirements._selection(frozen.requests(), cast(ArtifactRef, frozen.requirements_ref))
        return _encoded({"frozen": asdict(frozen), "state": self.requirements._state(
            cast(sqlite3.Connection, db), identity, selected)})

    def observe_completion(self, identity: GraphIdentity) -> ValidationCompletionObservation:
        """Bounded synchronous collection; the caller must retain and join its worker."""
        try:
            self.scheduler.require_ready()
            with self.database.snapshot() as db:
                frozen = self._frozen(db, identity.run_id)
                before = self._stamp(db, identity, frozen)
            assessment = None
            if frozen and frozen.scopes:
                assessment = self.requirements.inspect(identity, requirements_ref=cast(ArtifactRef, frozen.requirements_ref),
                                                       scopes=frozen.requests())
            with self.database.snapshot() as db:
                if self._stamp(db, identity, frozen) != before:
                    raise AdmissionDenied("VALIDATION_COMPLETION_BASIS_CHANGED")
            return ValidationCompletionObservation(identity, frozen, assessment, before)
        except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
            self._fault()
            raise

    def recheck_completion(self, tx: SqliteUnitOfWork, observation: ValidationCompletionObservation, *,
                           require_passed: bool = True) -> None:
        if observation.source_stamp != self._stamp(tx, observation.identity, observation.frozen):
            raise AdmissionDenied("VALIDATION_COMPLETION_BASIS_CHANGED")
        if (require_passed and observation.frozen and observation.frozen.scopes
                and observation.status != "passed"):
            raise AdmissionDenied("COMPLETION_VALIDATION_" + observation.status.upper())
