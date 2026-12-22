"""Select bounded complete formal history under the original stopped reader."""

from collections.abc import Mapping
from typing import Any

from contracts.validation import loads
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.time import utc_timestamp
from devflow.application.context.compaction import selection_command
from devflow.application.context.compaction_automatic import generation_reason, turn_windows
from devflow.application.runs.history import ACTIVE_SELECTION
from devflow.context.builder import ContextError, freeze_tool_exposure
from devflow.context.compaction_history import minimum_turn_history
from devflow.context.compaction_input import CompactionInputError
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.compaction_selection_port import PreparedCompactionSelection, SelectedHistoricalUser
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite.repositories import agent_context
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.compaction_context import CompactionContextService, _message
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, measure_dispatch
from devflow.application.context.compaction_automatic import CompactionPolicy, select_formal_units as select_formal_units
from devflow.infrastructure.sqlite.repositories import compaction
from devflow.runtime.compaction_records import load_compaction_record
from devflow.runtime.compaction_requests import CompactionModelRequests
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.agent.state.ports import GraphPosition
from devflow.agent.state.role_preparation import StoppedRolePreparation
from devflow.application.common.errors import StorageError


class AutomaticCompactionPreparation:
    def __init__(self, coordinator: GraphCoordinator, contexts: CompactionContextService,
                 policy: CompactionPolicy) -> None:
        if coordinator.scheduler is not contexts.scheduler or type(policy) is not CompactionPolicy:
            raise ValueError("Automatic compaction requires the original owner and frozen policy")
        self.coordinator, self.contexts, self.policy = coordinator, contexts, policy

    async def prepare(self, expected: GraphPosition) -> None:
        await self.coordinator.prepare_at_role_boundary(expected, self._prepare)

    def _prepare(self, facts: StoppedRolePreparation) -> None:
        preparation, sources = self.contexts.preparation, self.contexts.sources
        identity, request = facts.position.identity, facts.request
        with preparation.operation():
            original = preparation.prepare_original_context(identity, request)
            if isinstance(original, ModelLoopLimit):
                return
            turns = False
            with self.contexts.database.transaction() as tx:
                prior = load_compaction_record(tx, identity, request)
                if prior is not None:
                    if prior.boundary != facts:
                        raise AdmissionDenied("COMPACTION_ORIGIN_CHANGED")
                    unit_ids = tuple(unit.unit_id for unit in prior.selection.units)
                else:
                    row = compaction.context_assembly(tx, identity.run_id, request.request_id)
                    if row is None:
                        raise StorageError("COMPACTION_CONTEXT_CORRUPT")
                    manifest = decode_context_document("ContextManifest", row["manifest"].encode())
                    run = preparation.selections._scope(tx, identity, request)
                    turns = manifest["policy_version"] == ACTIVE_SELECTION
                    sizes: dict[str, int] = {}
                    for unit in (() if turns else manifest["units"]):
                        if not unit["selected"] or unit["mandatory"] or len(unit["source_ids"]) != 1:
                            continue
                        source_id = unit["source_ids"][0]
                        head = sources._head(tx, identity.run_id, source_id)
                        if head is None or head["kind"] != "formal_result":
                            continue
                        fact = sources._fact(tx, run, source_id, "formal_result")
                        sizes[unit["unit_id"]] = (len(fact.content) if fact.content is not None else
                            fact.reference.size_bytes if fact.reference is not None else 0)
                    unit_ids = () if turns else select_formal_units(manifest, sizes, self.policy)
            if turns:
                unit_ids = self._turns(facts, manifest)
            if not unit_ids:
                return
            try:
                CompactionModelRequests(self.contexts)._prepare(facts, unit_ids=unit_ids)
            except AdmissionDenied as error:
                if error.code != "COMPACTION_SAME_SOURCES_SUPPRESSED":
                    raise
                # Only a verified prior decision suppresses another charged summary.

    def _turns(self, facts: StoppedRolePreparation, manifest: dict[str, Any]) -> tuple[str, ...]:
        preparation = self.contexts.preparation
        identity, request = facts.position.identity, facts.request
        with self.contexts.database.transaction() as tx:
            _, spec, _, count = preparation.require_original(tx, identity, request)
            maximum = read_run_limits(tx, identity.run_id).max_loops
            if maximum is None or maximum - count < 2:
                return ()
            snapshot = agent_context.snapshot_for_request(tx, identity.run_id, request.request_id)
            if snapshot is None:
                raise StorageError("COMPACTION_CONTEXT_CORRUPT")
            state = loads(snapshot["document"])
        value = spec.document()
        rate = value["estimate_policy"]["tokens_per_byte"]
        remaining = maximum - count - 1
        # A known plan gives a bounded forecast. An unknown future conversation does not.
        steps = state["plan"]["value"]["steps"] if state["plan"] else []
        index = next((i for i, step in enumerate(steps) if step["step_id"] == state["step_id"]), None)
        forecast = 0 if index is None else min(remaining, 2 * (len(steps) - index) + int(request.role == "actor"))
        windows = turn_windows(manifest, self.policy, rate)
        if not windows:
            return ()
        tools = self.contexts.sources.load_tool_material(identity.run_id, ArtifactRef(**value["tool_exposure_ref"]))
        for window in windows:
            # Try both halves if the first complete block is too large. Never
            # truncate an input or silently give up on every following turn.
            pending = [window.groups]
            while pending:
                groups = pending.pop()
                ids = tuple(uid for group in groups for uid in group)
                try:
                    loaded = preparation.selections._select(identity, request, ids,
                        selection_command(identity, request, ids), preview=True)
                    material = preparation.bind_material(loaded)
                    tokens = _input_cost(spec, manifest, material, tools)
                except (CompactionInputError, _TooLarge, AdmissionDenied) as error:
                    if isinstance(error, AdmissionDenied) and error.code not in {
                            "COMPACTION_COMPLETE_TURNS_REQUIRED", "COMPACTION_SOURCE_LIMIT"}:
                        raise
                    if len(groups) > 1:
                        middle = len(groups) // 2
                        pending.extend((groups[middle:], groups[:middle]))
                    continue
                minimum = len(minimum_turn_history(material.material, material.facts))
                saved = (sum(unit.size_bytes for unit in loaded.selection.units) - minimum) * rate
                saved -= value["max_output_tokens"]
                critical = any(
                    unit.origin_status != "succeeded" or isinstance(unit, SelectedHistoricalUser)
                    and (unit.input_entry_id is not None or unit.validation_status in {"failed", "inconclusive"})
                    for unit in loaded.selection.units
                )
                reason = generation_reason(saved=saved, input_tokens=tokens, output_limit=value["max_output_tokens"],
                    reuse_count=forecast, continuity_at_risk=critical and window.pressure_tokens > window.target_tokens)
                if reason:
                    decision = {"reason": reason, "pressure_tokens": window.pressure_tokens,
                        "target_tokens": window.target_tokens, "estimated_saved_tokens": saved,
                        "forecast_requests": forecast, "summary_input_tokens": tokens, "units": list(ids)}
                    with self.contexts.database.transaction() as tx:
                        preparation.require_original(tx, identity, request)
                        scope = "compaction_decision:" + identity.run_id
                        command = {"format": "closed-turn-decision.v1", "selection": loaded.sha256}
                        prior = tx.find_receipt(scope, request.request_id, command)
                        if prior is None:
                            tx.store_receipt(scope, request.request_id, command, 201, decision,
                                             utc_timestamp(self.contexts.scheduler.clock()))
                        elif prior.response_body != decision:
                            raise StorageError("COMPACTION_CONTEXT_CORRUPT")
                        tx.commit()
                    return ids
        return ()


class _TooLarge(Exception):
    pass


def _input_cost(original: FrozenModelDispatchSpec, manifest: dict[str, Any],
                material: PreparedCompactionSelection, tools: Mapping[str, bytes]) -> int:
    """Project the actual tool-free request in memory without publishing a selection or sending it."""
    value = original.document()
    snapshot = freeze_tool_exposure(role="compactor", catalog=value["tool_catalog"],
        profile_sha256=manifest["model_profile_sha256"], entries=())
    ref = dict(value["tool_exposure_ref"], sha256=snapshot.sha256, size_bytes=len(snapshot.document_bytes))
    dispatch = FrozenModelDispatchSpec.create_compaction(original, exposure_ref=ref)
    bundle = {"schema_version": 2, "contract_version": "model.v2", "context": manifest["context"],
        "model_profile": value["model_binding"]["profile"], "role": "compactor",
        "tool_catalog": value["tool_catalog"], "tool_exposure_ref": ref, "tool_exposure_digest": snapshot.sha256,
        "messages": [_message("system", compaction_instruction().content), _message("user", material.data.content)]}
    try:
        measurement = measure_dispatch(dispatch, bundle, {**tools, ref["artifact_id"]: snapshot.document_bytes})
    except ContextError as error:
        if error.code != "CONTEXT_LIMIT_EXCEEDED":
            raise
        raise _TooLarge() from error
    capacity = manifest["capacity"]
    if (capacity["max_messages"] < 2 or measurement.input_tokens > manifest["input_budget_tokens"]
            or measurement.request_bytes > capacity["max_request_bytes"]):
        raise _TooLarge()
    return measurement.input_tokens
