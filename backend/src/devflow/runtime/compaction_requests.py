"""Persist a separate compactor request under the original stopped graph owner."""

from dataclasses import asdict
from hashlib import sha256
from typing import Any

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import compaction
from devflow.runtime.compaction_context import CompactionContextService, RegisteredCompactionContext
from devflow.runtime.compaction_fallback_records import require_summary_not_suppressed
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.context.compaction_selection_port import PreparedCompactionSelection
from devflow.agent.state.role_preparation import StoppedRolePreparation
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp


_FORMAT = "devflow.compaction-model-request.v1"
_CORRUPT = "COMPACTION_MODEL_REQUEST_CORRUPT"


class CompactionModelRequests:
    """Internal registrar; only StoppedCompactionPreparation supplies graph facts.

    The row is distinct from ordinary per-Run role configuration and requests.
    It neither counts a logical step nor enables the preparation-only dispatch.
    """

    def __init__(self, contexts: CompactionContextService) -> None:
        self.contexts = contexts

    def _prepare(self, facts: StoppedRolePreparation, *, unit_ids: tuple[str, ...]) -> CompactionRequest:
        preparation = self.contexts.preparation
        identity, original = facts.position.identity, facts.request
        material = preparation.prepare_material(identity, original, unit_ids=unit_ids)
        with preparation._operation():
            with self.contexts.database.transaction() as tx:
                dispatch, count = self.contexts._current(tx, material)
                require_summary_not_suppressed(tx, material.original)
            registered = self.contexts._prepare(material)
            with self.contexts.database.transaction() as tx:
                self.contexts._same_current(tx, material, dispatch, count)
                result = self._register(tx, facts, material, registered)
                self.contexts.scheduler.require_ready()
                tx.commit()
            return result

    def _register(self, tx: SqliteUnitOfWork, facts: StoppedRolePreparation,
                  material: PreparedCompactionSelection, registered: RegisteredCompactionContext) -> CompactionRequest:
        identity, original = facts.position.identity, facts.request
        assembly_id = registered.context.guard.assembly_id
        context = compaction.summary_context(tx, identity.run_id, assembly_id)
        role = compaction.role_request(tx, identity.run_id, original.request_id)
        if (context is None or role is None or facts.origin.identity != identity
                or material.original.identity != identity or material.original.requested_role != original
                or role["origin"] != encode_graph_document(facts.origin).decode()
                or (role["role"], role["purpose_ref"], role["plan_step_id"],
                    role["based_input_seq"], role["context_revision"]) != (
                    original.role, facts.trigger_ref, facts.step_id, facts.applied_input_seq, facts.context_revision)
                or original.purpose_ref != facts.trigger_ref):
            raise StorageError(_CORRUPT)
        instruction = self.contexts.sources._reference(tx, context["instruction_ref"], identity.run_id, "restricted_raw")
        expected = self.contexts._binding(material, registered.context, registered.dispatch, instruction)
        encoded_context = canonical_bytes(expected)
        if (context["task_request_id"] != original.request_id
                or context["task_context_id"] != material.original.basis.sources.assembly_id
                or context["binding"].encode() != encoded_context
                or sha256(encoded_context).hexdigest() != context["binding_hash"]
                or context["binding_hash"] != registered.binding_sha256):
            raise StorageError(_CORRUPT)
        summary = ModelRoleRequest(assembly_id, "compactor", material.original.selection_id)
        encoded_request = encode_agent_document(summary).decode()
        binding: dict[str, Any] = {
            "format": _FORMAT, "boundary": asdict(facts), "summary_request": asdict(summary),
            "context_id": assembly_id, "context_binding_sha256": registered.binding_sha256,
            "context_ref": asdict(registered.context.input_ref),
            "dispatch_sha256": registered.dispatch.sha256,
            "task_request_sha256": sha256(canonical_bytes(dict(role))).hexdigest(),
            "limits_ref": material.original.config_hash,
        }
        encoded_binding = canonical_bytes(binding)
        digest = sha256(encoded_binding).hexdigest()
        identity_json = canonical_bytes(asdict(identity)).decode()
        origin_json = encode_graph_document(facts.position).decode()
        values = (assembly_id, identity.run_id, original.request_id, identity_json,
                  origin_json, encoded_request, encoded_binding.decode(), digest)
        prior = compaction.summary_for_task(tx, identity.run_id, original.request_id)
        if prior is None:
            require_summary_not_suppressed(tx, material.original)
            compaction.insert_request(
                tx, request_id=assembly_id, run_id=identity.run_id, task_id=original.request_id,
                identity=identity_json, origin=origin_json, request=encoded_request, binding=encoded_binding.decode(),
                binding_hash=digest, now=utc_timestamp(self.contexts.scheduler.clock()),
            )
        elif tuple(prior)[:-1] != values:
            raise StorageError(_CORRUPT)
        return CompactionRequest(identity, original, summary, registered.context.input_ref,
                                 registered.binding_sha256, "compaction_request_" + digest)
