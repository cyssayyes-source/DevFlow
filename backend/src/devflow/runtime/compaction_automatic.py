"""Select bounded complete formal history under the original stopped reader."""

from typing import Any

from devflow.context.documents_v2 import decode_context_document
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.compaction_policy import CompactionPolicy
from devflow.runtime.compaction_records import load_compaction_record
from devflow.runtime.compaction_requests import CompactionModelRequests
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.logical_model import ModelLoopLimit
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.role_preparation import StoppedRolePreparation
from devflow.application.common.errors import StorageError


def select_formal_units(manifest: dict[str, Any], sizes: dict[str, int],
                        policy: CompactionPolicy) -> tuple[str, ...]:
    """A deterministic heuristic; publication still verifies every whole source."""
    capacity = manifest["capacity"]
    available = min(capacity["input_limit_tokens"], capacity["context_tokens"]
                    - capacity["max_output_tokens"] - capacity["margin_tokens"])
    if manifest["measurement"]["input_tokens"] * 100 < available * policy.trigger_percent:
        return ()
    units = manifest["units"]
    eligible = [unit["unit_id"] for unit in units if unit["unit_id"] in sizes]
    allowed = set(eligible[:len(eligible) - policy.retain_recent_groups]
                  if len(eligible) > policy.retain_recent_groups else ())
    selected: list[str] = []
    total = 0
    for unit in units:
        identifier = unit["unit_id"]
        if identifier not in allowed:
            if selected:
                break
            continue
        size = sizes[identifier]
        if len(selected) == 128 or size <= 0 or total + size > 512 * 1024:
            break
        selected.append(identifier)
        total += size
    return tuple(selected)


class AutomaticCompactionPreparation:
    def __init__(self, coordinator: GraphCoordinator, contexts: CompactionContextService,
                 policy: CompactionPolicy) -> None:
        if coordinator._scheduler is not contexts.scheduler or type(policy) is not CompactionPolicy:
            raise ValueError("Automatic compaction requires the original owner and frozen policy")
        self.coordinator, self.contexts, self.policy = coordinator, contexts, policy

    async def prepare(self, expected: GraphPosition) -> None:
        await self.coordinator.prepare_at_role_boundary(expected, self._prepare)

    def _prepare(self, facts: StoppedRolePreparation) -> None:
        preparation, sources = self.contexts.preparation, self.contexts.sources
        identity, request = facts.position.identity, facts.request
        with preparation._operation():
            original = preparation.prepare_original_context(identity, request)
            if isinstance(original, ModelLoopLimit):
                return
            with self.contexts.database.transaction() as tx:
                prior = load_compaction_record(tx, identity, request)
                if prior is not None:
                    if prior.boundary != facts:
                        raise AdmissionDenied("COMPACTION_ORIGIN_CHANGED")
                    unit_ids = tuple(unit.unit_id for unit in prior.selection.units)
                else:
                    row = tx.execute("SELECT manifest FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?",
                                     (identity.run_id, request.request_id)).fetchone()
                    if row is None:
                        raise StorageError("COMPACTION_CONTEXT_CORRUPT")
                    manifest = decode_context_document("ContextManifest", row["manifest"].encode())
                    run = preparation.selections._scope(tx, identity, request)
                    sizes: dict[str, int] = {}
                    for unit in manifest["units"]:
                        if not unit["selected"] or unit["mandatory"] or len(unit["source_ids"]) != 1:
                            continue
                        source_id = unit["source_ids"][0]
                        head = sources._head(tx, identity.run_id, source_id)
                        if head is None or head["kind"] != "formal_result":
                            continue
                        fact = sources._fact(tx, run, source_id, "formal_result")
                        sizes[unit["unit_id"]] = (len(fact.content) if fact.content is not None else
                            fact.reference.size_bytes if fact.reference is not None else 0)
                    unit_ids = select_formal_units(manifest, sizes, self.policy)
            if not unit_ids:
                return
            try:
                CompactionModelRequests(self.contexts)._prepare(facts, unit_ids=unit_ids)
            except AdmissionDenied as error:
                if error.code != "COMPACTION_SAME_SOURCES_SUPPRESSED":
                    raise
                # Only a verified prior decision suppresses another charged summary.
