"""Real SQLite and shared artifact setup for runtime use-case tests."""

from pathlib import Path
from shutil import which
import tempfile

from devflow.application.workspace_protection.service import WorkspaceProtectionService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from tests.support.sqlite import fresh_database
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.sqlite.repositories.workspace_protection import SqliteWorkspaceProtectionRepository
from devflow.infrastructure.workspace.protection.snapshots import ProtectionObjects
from devflow.infrastructure.execution.git_runner import GitCommandRunner
from devflow.infrastructure.workspace.git import VERIFIED_GIT_VERSIONS
from devflow.infrastructure.workspace.protection.scanner import WorkspaceScanner
from devflow.infrastructure.workspace.protection.shadow_git import ShadowGitRepository
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.health import HealthGate
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.workspace import FileIdentity
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.service import WorkspaceRoot


NOW = "2026-12-06T00:00:00Z"


class RuntimeFixture:
    def setup_runtime(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.lease = DataDirectoryLease(self.root).__enter__()
        self.addCleanup(self.lease.close)
        self.db = fresh_database(self.root / "business.sqlite3")
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.db),
                                        catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        protection_objects = ProtectionObjects(self.root / "workspace-protection")
        git = which("git")
        self.protection = WorkspaceProtectionService(
            transactions=self.db,
            store=self.store,
            objects=protection_objects,
            shadow_git=ShadowGitRepository(GitCommandRunner.discover(
                None if git is None else Path(git).resolve(), VERIFIED_GIT_VERSIONS), protection_objects),
            repository=SqliteWorkspaceProtectionRepository(self.db),
            registry=SqliteArtifactRegistry(self.db),
            workspace_factory=WindowsWorkspace,
            scanner=WorkspaceScanner(protection_objects),
        )
        self.catalog_manager = CatalogArtifactManagement(self.db, self.store, owner_id="catalog")
        manifest = {"catalog_id": "empty", "version": 1, "tools": []}
        publication = self.catalog_manager.prepare(canonical_bytes(manifest))
        with self.db.transaction() as tx:
            reference = self.catalog_manager.register(tx, publication, created_at=NOW)
            for workspace in ("one", "two"):
                tx.execute("INSERT INTO workspaces VALUES (?,?,?,?,?)",
                           (workspace, workspace, f"C:/{workspace}", "1:" + ("10" if workspace == "one" else "20"), NOW))
            for session, workspace in (("first", "one"), ("second", "one"), ("third", "two")):
                tx.execute("INSERT INTO sessions VALUES (?,?,?,NULL,?)", (session, workspace, session, NOW))
            tx.commit()
        self.catalog = {"catalog_id": "empty", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": reference}
        self.binding = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "secret")
        SqliteProviderConfigurations(self.db).register(self.binding, expected_version=None)
        self.service = RunService(self.db, self.catalog_manager.metadata, observe_root=lambda path: WorkspaceRoot(
            path, FileIdentity(1, 10 if path == "C:/one" else 20)))
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="worker")

    def new_run(self, session="first"):
        request = {"text": "Inspect workspace", "execution_mode": "controlled_local",
                   "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
                   "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                              "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                              "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.service.prepare(session, request, binding=self.binding, catalog=self.catalog,
                                        graph_version="runtime-fixture-v1", state_schema_version=1,
                                        capabilities=frozenset())
        return self.service.create(session, request, idempotency_key="create_" + session, prepared=prepared)
