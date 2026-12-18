"""Explicit logical desktop startup with the reviewed combined native catalog."""

from __future__ import annotations

from datetime import datetime, timezone

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_execution import DesktopExecutionOptions
from devflow.runtime.desktop_profile_preset import AGENT_POLICY_ID, COMPACTION_POLICY_ID
from devflow.runtime.desktop_profiles import DesktopProfileRegistry
from devflow.runtime.health import HealthGate
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.tools.validation import canonical_bytes


def prepare_desktop_agent(database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                          store: LocalArtifactStore, *, index: LocalIndexRuntime | None = None,
                          compaction: bool = False,
                          ) -> tuple[DesktopExecutionOptions, DesktopProfileRegistry]:
    """Activate pristine combined entries, preserving operator decisions.

    Trusted Python composition selects this catalog; registration creates no
    Run or credential grant. Component catalogs and historical profiles remain
    separate. A restart never re-enables a later disabled or revoked tool.
    """
    if type(compaction) is not bool:
        raise ValueError("Select an explicit desktop compaction mode")
    lease.require_held()
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    manager = NativeAgentCatalog(database, store)
    with database.read_session(), database.write_session():
        installed = manager.install(created_at=now, index_context=None if index is None else index.context)
    if index is not None:
        index.select_build_tool(installed.tools["build_index"])
    registry = DesktopProfileRegistry(database, health, lease, installed, manager.metadata,
        logical=True, compaction=compaction)
    with registry.source(), database.read_session():
        registry.require_ready()
        states = tuple(manager.metadata.availability(tool) for tool in installed.tools.values())
        if any(state["status"] != "enabled" and (state["status"], state["revision"]) != ("disabled", 1)
                for state in states):
            raise AdmissionDenied("DESKTOP_AGENT_TOOL_UNAVAILABLE")
        initial = tuple(state for state in states if state["status"] == "disabled")
        if initial:
            artifacts = CatalogArtifactManagement(database, store, owner_id=installed.snapshot["catalog_id"])
            evidence = artifacts.prepare(canonical_bytes({
                "policy": COMPACTION_POLICY_ID if compaction else AGENT_POLICY_ID,
                "selection": "explicit_desktop_compaction_agent" if compaction else "explicit_python_logical_tools_agent",
                "catalog": installed.snapshot, "capabilities": ["workspace_read", "workspace_write", "process_execute"],
                "run_authorization": "original_main_send", "effects": "original_per_call_approval"}))
            with database.transaction() as tx:
                lease.require_held()
                reference = artifacts.register(tx, evidence, created_at=now)
                tx.commit()
            # Availability requires committed evidence. Enable the complete
            # initial set in one transaction after verifying every state above.
            with database.transaction() as tx:
                lease.require_held()
                registry.require_ready()
                for state in initial:
                    manager.metadata.set_availability(tx, state["tool"], expected_revision=1,
                        status="enabled", evidence_ref=reference, occurred_at=now)
                tx.commit()
        profiles = registry.snapshot()
    return DesktopExecutionOptions(profiles, installed.bindings,
        ApprovalRedactionPolicy("desktop_agent_v1", 1), model_protocol=ModelProtocol.ATTEMPT_V1,
        agent_catalog=installed), registry
