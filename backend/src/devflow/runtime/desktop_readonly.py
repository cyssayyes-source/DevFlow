"""Fixed opt-in CLI policy; configuration and per-Run grants remain separate."""

from __future__ import annotations

from datetime import datetime, timezone

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_execution import DesktopExecutionOptions
from devflow.runtime.desktop_profiles import DesktopProfileRegistry
from devflow.runtime.health import HealthGate
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.tools.validation import canonical_bytes


def prepare_desktop_readonly(database: SqliteDatabase, health: HealthGate, lease: DataDirectoryLease,
                             store: LocalArtifactStore, *, logical: bool = False
                             ) -> tuple[DesktopExecutionOptions, DesktopProfileRegistry]:
    """Install exact packaged reads and activate only pristine initial entries.

    Later operator disable/revoke decisions are never overwritten on restart.
    No profile, credential or Run is created by this trusted startup selection.
    """
    if type(logical) is not bool:
        raise ValueError("Select an explicit desktop limit mode")
    lease.require_held()
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    manager = NativeReadCatalog(database, store)
    with database.read_session():
        installed = manager.install(created_at=now)
    registry = DesktopProfileRegistry(database, health, lease, installed, manager.metadata, logical=logical)
    with registry._source(), database.read_session():
        states = tuple(manager.metadata.availability(tool) for tool in installed.tools.values())
        if any(state["status"] != "enabled" and (state["status"], state["revision"]) != ("disabled", 1)
                for state in states):
            raise AdmissionDenied("DESKTOP_READONLY_TOOL_UNAVAILABLE")
        initial = tuple(state for state in states if state["status"] == "disabled")
        if initial:
            artifacts = CatalogArtifactManagement(database, store, owner_id=installed.snapshot["catalog_id"])
            evidence = artifacts.prepare(canonical_bytes({
                "policy": "desktop-readonly-logical-v1" if logical else "desktop-readonly-v1",
                "selection": "explicit_desktop_logical_agent" if logical else "explicit_desktop_readonly_agent",
                "catalog": installed.snapshot, "capabilities": ["workspace_read"],
                **({"run_authorization": "original_main_send"} if logical else {"requires_native_run_confirmation": True})}))
            with database.transaction() as tx:
                lease.require_held()
                reference = artifacts.register(tx, evidence, created_at=now)
                tx.commit()
            # Availability requires an already committed source artifact. Only
            # the following transaction makes all three tools available.
            with database.transaction() as tx:
                lease.require_held()
                for state in initial:
                    manager.metadata.set_availability(tx, state["tool"], expected_revision=1,
                        status="enabled", evidence_ref=reference, occurred_at=now)
                tx.commit()
        profiles = registry.snapshot()
    return DesktopExecutionOptions(profiles, installed.bindings,
        ApprovalRedactionPolicy("desktop_readonly_v1", 1),
        model_protocol=ModelProtocol.ATTEMPT_V1 if logical else ModelProtocol.GENERIC_V2), registry
