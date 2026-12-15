"""Durable whole-source observations for future compaction, with no model I/O.

Only already selected optional formal results are supported. The receipt does
not mark a protocol segment removable, create a summary, or admit a successor.
"""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import sqlite3
from typing import Any, TYPE_CHECKING

from contracts.validation import loads, validate
from devflow.context.builder import canonical_bytes
from devflow.context.documents_v2 import decode_context_document, validate_prepared_context
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.context.compaction_selection_port import (
    CompactionSourceSelection, LoadedCompactionSelection, SelectedFormalResult,
)
from devflow.context.compaction_source_ports import CompactionLeafSource
from devflow.context.ports import InputMeasurement, PreparedContext, ToolExposureSnapshot
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.sources import AcquiredSource

if TYPE_CHECKING:
    from devflow.runtime.agent_sources import AgentSourceService


POLICY_ID = "formal-history-source-selection.v1"
_FORMAT = "devflow.compaction-source-selection.v1"
_CORRUPT = "COMPACTION_SELECTION_CORRUPT"
_MAX_BYTES = 512 * 1024


def _command(identity: GraphIdentity, request: ModelRoleRequest, unit_ids: tuple[str, ...]) -> dict[str, Any]:
    return {"identity": asdict(identity), "request": asdict(request),
            "unit_ids": list(unit_ids), "policy_id": POLICY_ID}


class CompactionSelectionService:
    """Retain exact existing sources at an admitted, settled business boundary."""

    def __init__(self, scheduler: RunScheduler, sources: AgentSourceService) -> None:
        if sources.scheduler is not scheduler or sources.database is not scheduler.database:
            raise ValueError("Compaction selection requires the original source owner")
        self.scheduler, self.sources, self.database = scheduler, sources, scheduler.database

    def select(self, identity: GraphIdentity, request: ModelRoleRequest, *,
               unit_ids: tuple[str, ...]) -> LoadedCompactionSelection:
        """Record one contiguous whole-source selection for an original role request.

        Reentry reloads the same receipt and checks current sources again. It
        never reselects under the original key or updates an existing input.
        """
        if (type(identity) is not GraphIdentity or type(request) is not ModelRoleRequest
                or request.role not in {"planner", "actor", "evaluator", "reporter"}
                or type(unit_ids) is not tuple or not 1 <= len(unit_ids) <= 128
                or any(type(value) is not str for value in unit_ids) or len(set(unit_ids)) != len(unit_ids)):
            raise ValueError("A bounded original role and ordered unit selection are required")
        for identifier in (identity.run_id, request.request_id, request.purpose_ref, *unit_ids):
            validate("common.schema.json", identifier, "Id", version=2)
        command = _command(identity, request, unit_ids)
        with self.scheduler.health.lifecycle.operation():
            try:
                return self._select(identity, request, unit_ids, command)
            except AdmissionDenied as error:
                if error.code in {"CONTEXT_REGISTRATION_CORRUPT", "CONTEXT_MESSAGE_CORRUPT", "CONTEXT_SOURCE_CORRUPT"}:
                    self._fault()
                    raise StorageError(_CORRUPT) from error
                raise
            except IdempotencyConflict:
                raise
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
                self._fault()
                raise StorageError(_CORRUPT) from error
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self._fault()
                raise

    def _fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("COMPACTION_SELECTION_STORAGE_FAILED")

    def check_current(self, tx: SqliteUnitOfWork, loaded: LoadedCompactionSelection) -> None:
        """Recheck the original receipt/source facts in the caller's final UoW.

        The caller owns storage-fault handling. This reads registered metadata;
        it cannot replace the original artifact I/O performed by select().
        """
        selection = loaded.selection
        units = tuple(unit.unit_id for unit in selection.units)
        command = _command(selection.identity, selection.requested_role, units)
        current, _, _ = self._snapshot(tx, selection.identity, selection.requested_role,
                                      units, command, self.scheduler.clock())
        if current != selection:
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        body = {"format": _FORMAT, "selection": asdict(selection)}
        digest = sha256(canonical_bytes(body)).hexdigest()
        receipt = tx.find_receipt("compaction_selection:" + selection.identity.run_id,
                                  selection.requested_role.request_id, command)
        if (digest != loaded.sha256 or receipt is None or receipt.response_status != 201
                or canonical_bytes(receipt.response_body) != canonical_bytes({"sha256": digest, **body})):
            raise StorageError(_CORRUPT)

    def _scope(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest) -> sqlite3.Row:
        self.scheduler.require_ready()
        self.scheduler._admit(tx, identity)
        run = self.sources._run(tx, identity.run_id)
        self.sources._identity(run, identity)
        role = tx.execute("SELECT * FROM agent_role_requests WHERE run_id=? AND id=?",
                          (identity.run_id, request.request_id)).fetchone()
        if role is None or (role["role"], role["purpose_ref"], role["identity"]) != (
                request.role, request.purpose_ref, canonical_bytes(asdict(identity)).decode()):
            raise AdmissionDenied("COMPACTION_ROLE_REQUEST_MISMATCH")
        if (role["based_input_seq"], role["context_revision"]) != (run["applied_input_seq"], run["context_revision"]):
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
        # A receipt is only a source observation; even so, unfinished original
        # work must not be mistaken for an eligible historical boundary.
        if (tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status<>'settled' LIMIT 1",
                       (identity.run_id,)).fetchone()
                or tx.execute("SELECT 1 FROM model_attempts a LEFT JOIN model_retirements r "
                    "ON r.id=a.local_retirement_ref WHERE a.run_id=? AND (a.status IN ('reserved','requesting') "
                    "OR r.attempt_id IS NULL OR r.attempt_id<>a.id OR r.execution_epoch<>a.execution_epoch "
                    "OR r.worker_id<>a.worker_id OR r.request_task_done<>1 OR r.provider_closed<>1) LIMIT 1",
                    (identity.run_id,)).fetchone()
                or tx.execute("SELECT 1 FROM tool_calls WHERE run_id=? AND "
                    "(status IN ('planned','started','unknown')) LIMIT 1", (identity.run_id,)).fetchone()
                or tx.execute("SELECT 1 FROM role_tool_groups g LEFT JOIN tool_group_results r "
                    "ON r.group_ref=g.group_ref AND r.run_id=g.run_id WHERE g.run_id=? "
                    "AND r.group_ref IS NULL LIMIT 1", (identity.run_id,)).fetchone()):
            raise AdmissionDenied("COMPACTION_UNSETTLED_HISTORY")
        return run

    def _snapshot(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
                  unit_ids: tuple[str, ...], command: dict[str, Any], now: datetime
                  ) -> tuple[CompactionSourceSelection, dict[str, Any], tuple[AcquiredSource, ...]]:
        run = self._scope(tx, identity, request)
        return self._source_snapshot(tx, run, identity, request, unit_ids, command, now)

    def _check_registered_sources(self, tx: SqliteUnitOfWork, selection: CompactionSourceSelection,
                                  now: datetime) -> None:
        """Check an already verified record during its own active model work.

        This deliberately cannot register or choose a selection. Admission and
        the stopped-boundary requirement remain in select/check_current.
        """
        identity, request = selection.identity, selection.requested_role
        units = tuple(unit.unit_id for unit in selection.units)
        command = _command(identity, request, units)
        run = self.sources._run(tx, identity.run_id)
        self.sources._identity(run, identity)
        current, _, _ = self._source_snapshot(tx, run, identity, request, units, command, now)
        if canonical_bytes(asdict(current)) != canonical_bytes(asdict(selection)):
            raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")

    def _source_snapshot(self, tx: SqliteUnitOfWork, run: sqlite3.Row, identity: GraphIdentity,
                         request: ModelRoleRequest, unit_ids: tuple[str, ...],
                         command: dict[str, Any], now: datetime
                         ) -> tuple[CompactionSourceSelection, dict[str, Any], tuple[AcquiredSource, ...]]:
        basis = self.sources.basis_for(tx, request.request_id, identity)
        row = tx.execute("SELECT * FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?",
                         (identity.run_id, request.request_id)).fetchone()
        if row is None:
            raise AdmissionDenied("COMPACTION_CONTEXT_REQUIRED")
        registered = self.sources._registered(tx, row)
        manifest = decode_context_document("ContextManifest", row["manifest"].encode())
        if (manifest["role"] != request.role or manifest["context"] != loads(row["context"])
                or row["identity"] != canonical_bytes(asdict(identity)).decode()):
            raise StorageError(_CORRUPT)
        indices = [index for index, unit in enumerate(manifest["units"]) if unit["unit_id"] in unit_ids]
        if (len(indices) != len(unit_ids) or indices != list(range(indices[0], indices[0] + len(indices)))
                or tuple(manifest["units"][index]["unit_id"] for index in indices) != unit_ids):
            raise AdmissionDenied("COMPACTION_CONTIGUOUS_UNITS_REQUIRED")
        units, acquired, total = [], [], 0
        seen = set()
        for index in indices:
            unit = manifest["units"][index]
            if not unit["selected"] or unit["mandatory"] or len(unit["source_ids"]) != 1:
                raise AdmissionDenied("COMPACTION_OPTIONAL_WHOLE_UNIT_REQUIRED")
            source_id = unit["source_ids"][0]
            head = self.sources._head(tx, identity.run_id, source_id)
            if head is None or head["kind"] != "formal_result" or source_id in seen:
                raise AdmissionDenied("COMPACTION_FORMAL_RESULT_REQUIRED")
            source = self.sources._current(tx, run, source_id, now)
            if source not in basis.sources.sources:
                raise StorageError(_CORRUPT)
            fact = self.sources._fact(tx, run, source_id, "formal_result")
            provenance = loads(fact.provenance)
            message, origin = provenance["message"], provenance["formal_result"]
            size = len(fact.content) if fact.content is not None else fact.reference.size_bytes if fact.reference else 0
            total += size
            if size == 0 or total > _MAX_BYTES:
                raise AdmissionDenied("COMPACTION_SOURCE_LIMIT")
            units.append(SelectedFormalResult(unit["unit_id"], unit["ordinal"], unit["unit_sha256"], source,
                origin["id"], origin["status"], message["id"], message["version"], size, fact.reference))
            # Inline bytes are already committed. Artifact bytes are loaded only
            # after leaving this transaction and checked against the same fact.
            acquired.append(AcquiredSource(identity.run_id, "formal_result", source,
                fact.content if fact.content is not None else b"", fact.provenance))
            seen.add(source_id)
        selection = CompactionSourceSelection("selection_" + sha256(canonical_bytes(command)).hexdigest(), POLICY_ID,
            identity, request, run["workspace_id"], run["session_id"], run["config_hash"], basis,
            registered.input_ref, registered.manifest_ref, registered.assembly_ref, registered.exposure_ref, tuple(units))
        if len(canonical_bytes(asdict(selection))) > 1_048_576:
            raise AdmissionDenied("COMPACTION_SELECTION_LIMIT")
        return selection, manifest, tuple(acquired)

    def _select(self, identity: GraphIdentity, request: ModelRoleRequest, unit_ids: tuple[str, ...],
                command: dict[str, Any]) -> LoadedCompactionSelection:
        scope = "compaction_selection:" + identity.run_id
        with self.database.transaction() as tx:
            prior = tx.find_receipt(scope, request.request_id, command)
            selection, manifest, acquired = self._snapshot(tx, identity, request, unit_ids, command, self.scheduler.clock())
            body = {"format": _FORMAT, "selection": asdict(selection)}
            content = canonical_bytes(body)
            digest = sha256(content).hexdigest()
            response = {"sha256": digest, **loads(content)}
            if prior is not None and (prior.response_status != 201 or canonical_bytes(prior.response_body) != canonical_bytes(response)):
                raise StorageError(_CORRUPT)
        documents = []
        for reference in (selection.input_ref, selection.manifest_ref, selection.assembly_ref, selection.exposure_ref):
            original = self.sources.artifacts.read_internal(reference, run_id=identity.run_id)
            if len(original) != reference.size_bytes or sha256(original).hexdigest() != reference.sha256:
                raise ArtifactIntegrityError("Compaction original context differs from its registration")
            documents.append(original)
        bundle_bytes, manifest_bytes, assembly_bytes, exposure_bytes = documents
        prepared = PreparedContext(bundle_bytes, selection.input_ref.sha256, manifest_bytes, selection.manifest_ref.sha256,
            selection.basis.sources, InputMeasurement(**manifest["measurement"]),
            ToolExposureSnapshot(exposure_bytes, selection.exposure_ref.sha256), assembly_bytes, selection.assembly_ref.sha256)
        validate_prepared_context(prepared)
        if canonical_bytes(manifest) != manifest_bytes:
            raise StorageError(_CORRUPT)
        bundle = loads(bundle_bytes)
        originals, loaded = [], []
        for unit, source in zip(selection.units, acquired, strict=True):
            original = source.content if unit.original_ref is None else self.sources.artifacts.read_internal(
                unit.original_ref, run_id=unit.origin_run_id)
            if len(original) != unit.size_bytes or sha256(original).hexdigest() != unit.source.sha256:
                raise ArtifactIntegrityError("Compaction original source differs from its registration")
            original.decode("utf-8", errors="strict")
            loaded.append(AcquiredSource(source.run_id, source.kind, source.source, original, source.provenance))
            originals.append(CompactionLeafSource(unit.source.source_id, "message", original))
        with self.database.transaction() as tx:
            current, current_manifest, current_acquired = self._snapshot(
                tx, identity, request, unit_ids, command, self.scheduler.clock())
            if current != selection or current_manifest != manifest or current_acquired != acquired:
                raise AdmissionDenied("COMPACTION_CONTEXT_CHANGED")
            self.sources._units(tx, self.sources._run(tx, identity.run_id), manifest, bundle, self.scheduler.clock())
            for unit, source in zip(selection.units, loaded, strict=True):
                expected = self.sources.prepare_unit(source, unit_id=unit.unit_id, ordinal=unit.ordinal,
                                                     server_now=self.scheduler.clock())
                if sha256(canonical_bytes(expected.messages)).hexdigest() != unit.unit_sha256:
                    raise StorageError(_CORRUPT)
            known = tx.find_receipt(scope, request.request_id, command)
            if known is not None:
                if known.response_status != 201 or canonical_bytes(known.response_body) != canonical_bytes(response):
                    raise StorageError(_CORRUPT)
            else:
                tx.store_receipt(scope, request.request_id, command, 201, response, utc_timestamp(self.scheduler.clock()))
            self.scheduler.require_ready()
            tx.commit()
        return LoadedCompactionSelection(selection, digest, tuple(originals))
