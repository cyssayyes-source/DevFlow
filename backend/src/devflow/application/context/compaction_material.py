"""Bind complete formal history and verify its immutable registration on replay."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal, cast

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.context.compaction import POLICY_ID, TURN_POLICY_ID, require_complete_turns
from devflow.application.common.ports import BusinessUnitOfWork, CommandReceipt
from devflow.application.common.time import utc_timestamp
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_formal import prepare_formal_result_fact
from devflow.context.compaction_input import prepare_compaction_data
from devflow.context.compaction_selection_port import (
    LoadedCompactionSelection, PreparedCompactionSelection, SelectedHistoricalUser,
)
from devflow.context.compaction_source_ports import SourceExcerpt
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.context.historical import HistoricalRunResult
from devflow.memory.short_term_context import history_kind, historical_guard

MATERIAL_CORRUPT = "COMPACTION_MATERIAL_CORRUPT"


def bind_material(loaded: LoadedCompactionSelection, *, server_now: datetime) -> PreparedCompactionSelection:
    """Build deterministic bytes; the caller separately verifies source authority."""
    selection = loaded.selection
    identity = selection.identity
    context = {
        "run_id": identity.run_id,
        "workspace_id": selection.workspace_id,
        "execution_epoch": identity.execution_epoch,
        "based_input_seq": selection.basis.applied_input_seq,
        "context_revision": selection.basis.context_revision,
    }
    if selection.policy_id == TURN_POLICY_ID:
        require_complete_turns(selection.units)
    elif selection.policy_id != POLICY_ID or any(isinstance(u, SelectedHistoricalUser) for u in selection.units):
        raise AdmissionDenied("COMPACTION_FORMAL_RESULT_REQUIRED")
    guard = historical_guard(selection)
    material = prepare_compaction_sources(
        source_guard=guard,
        context=context,
        current_sources=guard.sources,
        originals=tuple(replace(original, kind=history_kind(unit))
                        for unit, original in zip(selection.units, loaded.originals, strict=True)),
        excerpts=tuple(
            SourceExcerpt(unit.unit_id, unit.source.source_id, 0, unit.size_bytes) for unit in selection.units
        ),
        server_now=server_now,
    )
    validation = {unit.origin_run_id: unit.validation_status
                  for unit in selection.units if isinstance(unit, SelectedHistoricalUser)}
    facts = tuple(
        prepare_formal_result_fact(
            material=material,
            context=context,
            validation_status=validation.get(unit.origin_run_id),
            result=HistoricalRunResult(
                unit.origin_run_id,
                cast(Literal["succeeded", "failed", "cancelled"], unit.origin_status),
                unit.message_id,
                unit.message_id,
                unit.message_version,
                unit.source.sha256,
                selection.session_id,
                selection.workspace_id,
                unit.source,
                original.original.decode("utf-8"),
            ),
        )
        for unit, original in zip(selection.units, loaded.originals, strict=True)
        if not isinstance(unit, SelectedHistoricalUser)
    )
    data = prepare_compaction_data(material=material, context=context, facts=facts)
    return PreparedCompactionSelection(selection, loaded.sha256, material, facts, data, "")


@dataclass(frozen=True)
class MaterialReceipt:
    scope: str
    request_id: str
    command: dict[str, Any]
    response: dict[str, Any]
    digest: str

    def _require_match(self, prior: CommandReceipt | None, error_code: str) -> None:
        if (
            prior is None
            or prior.response_status != 201
            or canonical_bytes(prior.response_body) != canonical_bytes(self.response)
        ):
            raise StorageError(error_code)

    def register(self, tx: BusinessUnitOfWork, now: datetime) -> None:
        prior = tx.find_receipt(self.scope, self.request_id, self.command)
        if prior is None:
            tx.store_receipt(self.scope, self.request_id, self.command, 201, self.response, utc_timestamp(now))
        else:
            self._require_match(prior, MATERIAL_CORRUPT)

    def verify(self, tx: BusinessUnitOfWork, *, error_code: str = MATERIAL_CORRUPT) -> None:
        self._require_match(tx.find_receipt(self.scope, self.request_id, self.command), error_code)


def material_receipt(result: PreparedCompactionSelection) -> MaterialReceipt:
    selection, material, data, facts = result.original, result.material, result.data, result.facts
    binding = {
        "format": "devflow.compaction-material-binding.v1",
        "selection_sha256": result.selection_sha256,
        "material_sha256": material.material_sha256,
        "data": {
            "sha256": data.sha256,
            "size_bytes": len(data.content),
            "context_sha256": data.context_sha256,
            "material_sha256": data.material_sha256,
            "facts_sha256": data.facts_sha256,
        },
        "facts": [
            {
                "source_id": fact.source_id,
                "kind": fact.kind,
                "reference": asdict(fact.reference),
                "size_bytes": len(fact.content),
            }
            for fact in facts
        ],
    }
    digest = sha256(canonical_bytes(binding)).hexdigest()
    command = {
        "selection_id": selection.selection_id,
        "selection_sha256": result.selection_sha256,
        "format": binding["format"],
    }
    response = loads(canonical_bytes({"sha256": digest, **binding}))
    return MaterialReceipt(
        "compaction_material:" + selection.identity.run_id,
        selection.requested_role.request_id,
        command,
        response,
        digest,
    )
