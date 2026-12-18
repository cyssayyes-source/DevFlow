"""Dependency direction checks for application modules."""

import ast
from pathlib import Path
import unittest


APPLICATION_ROOT = Path(__file__).resolve().parents[2] / "backend" / "src" / "devflow" / "application"
SOURCE_ROOT = APPLICATION_ROOT.parent


class ApplicationLayeringTests(unittest.TestCase):
    def test_runtime_uses_skill_catalog_port(self):
        for source in (SOURCE_ROOT / "runtime").glob("*.py"):
            text = source.read_text(encoding="utf-8")
            self.assertNotIn("devflow.skills.registry", text, source.name)

    def test_tool_cycle_accepts_application_gateway_port(self):
        source = (SOURCE_ROOT / "runtime" / "tool_cycle.py").read_text(encoding="utf-8")
        self.assertIn("ToolExecutionGateway", source)

    def test_tool_cycle_uses_public_gateway_capabilities(self):
        runtime = SOURCE_ROOT / "runtime"
        violations = []
        for name, protected in (
            ("tool_cycle.py", {"gateway"}),
            ("validation_tool_calls.py", {"gateway"}),
            ("desktop_controls.py", {"owner", "driver", "inputs", "human"}),
            ("execution_shutdown.py", {"owner", "driver", "supervisor", "models", "tools", "coordinator"}),
        ):
            source = runtime / name
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute) or not node.attr.startswith("_"):
                    continue
                receiver = node.value
                if ((isinstance(receiver, ast.Name) and receiver.id in protected)
                        or (isinstance(receiver, ast.Attribute) and receiver.attr in protected)):
                    violations.append(f"{name}:{node.lineno}: {ast.unparse(node)}")
        self.assertEqual(violations, [])

    def test_model_gateway_collaborators_use_public_capabilities(self):
        runtime = SOURCE_ROOT / "runtime"
        collaborators = (runtime / "agent_runtime.py", runtime / "model_retry.py",
                         *runtime.glob("compaction_*.py"))
        violations = []
        for source in collaborators:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute) or not node.attr.startswith("_"):
                    continue
                receiver = node.value
                if ((isinstance(receiver, ast.Name) and receiver.id in {"gateway", "coordinator"})
                        or isinstance(receiver, ast.Attribute) and receiver.attr in {"gateway", "coordinator"}):
                    violations.append(f"{source.name}:{node.lineno}: {ast.unparse(node)}")
        self.assertEqual(violations, [])

        models = ast.parse((runtime / "models.py").read_text(encoding="utf-8"))
        gateway = next(node for node in models.body if isinstance(node, ast.ClassDef) and node.name == "ModelGateway")
        public_capabilities = {node.name for node in gateway.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertTrue({"source_check", "tool_check", "checkpoint_check", "require_open", "read_step", "basis",
                         "check_tools", "current", "verify_result", "artifact", "charge", "validate_document",
                         "attempt_limits", "prepared", "track"} <= public_capabilities)

    def test_controlled_transport_has_canonical_entrypoints(self):
        from devflow.api.server import DesktopHttpServer as LegacyServer
        from devflow.api.transport.server import DesktopHttpServer
        from devflow.api.transport.protocol import HandshakeDecoder

        self.assertIs(LegacyServer, DesktopHttpServer)
        self.assertTrue(callable(HandshakeDecoder))

    def test_tools_use_application_git_fact_types(self):
        for name in ("process.py", "terminal.py"):
            text = (SOURCE_ROOT / "tools" / name).read_text(encoding="utf-8")
            self.assertNotIn("import GitCommand", text.split("from devflow.infrastructure.workspace.git", 1)[-1].split("\n", 1)[0], name)

    def test_tools_use_workspace_policy_for_text_decoding(self):
        for source in (SOURCE_ROOT / "tools").glob("*.py"):
            text = source.read_text(encoding="utf-8")
            self.assertNotIn("infrastructure.workspace.windows import decode_text", text, source.name)

    def test_catalogs_depend_on_native_tool_contracts_without_loading_gateway(self):
        runtime = SOURCE_ROOT / "runtime"
        for name in ("desktop_execution.py", "desktop_profile_preset.py", "native_catalog.py",
                     "native_agent_catalog.py"):
            source = runtime / name
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            imported = {
                node.module for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module is not None
            }
            with self.subTest(module=name):
                self.assertIn("devflow.tools.contracts", imported)
                self.assertNotIn("devflow.runtime.tools", imported)

    def test_agent_depends_on_checkpoint_port(self):
        violations = []
        for source in (SOURCE_ROOT / "agent").rglob("*.py"):
            text = source.read_text(encoding="utf-8")
            if "devflow.infrastructure.checkpoints" in text:
                violations.append(str(source.relative_to(SOURCE_ROOT)))
        self.assertEqual(violations, [])

    def test_agent_uses_canonical_state_ports_for_migrated_contracts(self):
        agent_root = SOURCE_ROOT / "agent"
        forbidden = (
            "devflow.runtime.ports.checkpoint_backup",
            "devflow.runtime.ports.checkpoint_binding",
            "devflow.runtime.ports.checkpoint_recovery",
            "devflow.runtime.ports.controlled_run",
            "devflow.runtime.ports.graph_boundary",
            "devflow.runtime.ports.graph_continuation",
            "devflow.runtime.ports.graph_recovery",
            "devflow.runtime.ports.resource_boundary",
            "devflow.runtime.ports.resource_graph",
            "devflow.runtime.ports.tool_control",
            "devflow.runtime.ports.logical_model",
            "devflow.runtime.ports.compaction_request",
            "devflow.runtime.ports.compaction_successor",
            "devflow.runtime.ports.compaction_boundary",
            "devflow.runtime.ports.compaction_link",
            "devflow.runtime.ports.compaction_adopted",
            "devflow.runtime.ports.compaction_fallback",
            "devflow.runtime.ports.compaction_fault",
            "devflow.runtime.ports.role_preparation",
        )
        violations = []
        for source in agent_root.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                module = node.module if isinstance(node, ast.ImportFrom) else None
                if module in forbidden:
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{node.lineno}: {module}")
        self.assertEqual(violations, [])

    def test_agent_never_imports_runtime_ports(self):
        violations = []
        for source in (SOURCE_ROOT / "agent").rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "devflow.runtime.ports" or node.module.startswith("devflow.runtime.ports."):
                        violations.append(f"{source.relative_to(SOURCE_ROOT)}:{node.lineno}: {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "devflow.runtime.ports" or alias.name.startswith("devflow.runtime.ports."):
                            violations.append(f"{source.relative_to(SOURCE_ROOT)}:{node.lineno}: {alias.name}")
        self.assertEqual(violations, [])

    def test_migrated_runtime_ports_are_not_used_by_production_modules(self):
        root = SOURCE_ROOT
        migrated = {
            "checkpoint_backup", "checkpoint_binding", "checkpoint_recovery",
            "controlled_run", "graph_boundary", "graph_continuation", "graph_recovery",
            "resource_boundary", "resource_graph", "tool_control", "logical_model",
            "compaction_request", "compaction_successor", "compaction_boundary",
            "compaction_link", "compaction_adopted", "compaction_fallback", "compaction_fault",
            "role_preparation", "compaction_candidate", "compaction_exchange", "compaction_facts",
            "compaction_history", "compaction_input", "compaction_instruction", "compaction_response",
            "compaction_selection", "compaction_sources", "compaction_summary",
        }
        violations = []
        for source in root.rglob("*.py"):
            if "runtime/ports" in source.as_posix() or "tests" in source.parts:
                continue
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                module = node.module if isinstance(node, ast.ImportFrom) else None
                if isinstance(node, ast.ImportFrom) and module == "devflow.runtime.scheduler":
                    if any(alias.name.startswith("_") for alias in node.names):
                        violations.append(f"{source.relative_to(root)}:{node.lineno}: private scheduler import")
                if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                    owner = node.value
                    if ((isinstance(owner, ast.Name) and owner.id == "scheduler")
                            or (isinstance(owner, ast.Attribute) and owner.attr in {"scheduler", "_scheduler"})):
                        violations.append(f"{source.relative_to(root)}:{node.lineno}: private scheduler access {node.attr}")
                if module and module.startswith("devflow.runtime.ports."):
                    name = module.rsplit(".", 1)[-1]
                    if name in migrated:
                        violations.append(f"{source.relative_to(root)}:{node.lineno}: {module}")
        self.assertEqual(violations, [])

    def test_migrated_services_delegate_sql_to_repositories(self):
        runtime = SOURCE_ROOT / "runtime"
        sources = sorted(runtime.rglob("*.py"))
        for source in sources:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            direct_sql = [
                node.lineno for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"execute", "executemany", "executescript", "read_one", "read_all"}
                and not (
                    (source.stem == "tools" and ast.unparse(node.func) in {"executor.execute", "self._process.execute"})
                    or (source.stem == "processes" and ast.unparse(node.func) == "self.process.execute")
                    or (source.stem == "tool_cycle" and ast.unparse(node.func) == "self.gateway.execute")
                )
            ]
            with self.subTest(service=source.stem):
                self.assertEqual(direct_sql, [])

    def test_graph_port_compatibility_preserves_concrete_types(self):
        from devflow.agent.state import ports
        from devflow.application.runs import graph
        from devflow.runtime.ports import graph as legacy

        for name in legacy.__all__:
            with self.subTest(name=name):
                self.assertIs(getattr(ports, name), getattr(graph, name))
                self.assertIs(getattr(legacy, name), getattr(graph, name))

    def test_legacy_ports_reexport_canonical_errors_and_workspace_facts(self):
        from devflow.application.common.errors import AdmissionDenied, ArtifactError, StorageError
        from devflow.runtime.ports.admission import AdmissionDenied as LegacyAdmissionDenied
        from devflow.runtime.ports.admission import RunAdmission as LegacyRunAdmission
        from devflow.runtime.ports.artifacts import ArtifactError as LegacyArtifactError
        from devflow.runtime.ports.storage import StorageError as LegacyStorageError
        from devflow.runtime.ports.workspace import FileSnapshot as LegacyFileSnapshot
        from devflow.workspaces.models import FileSnapshot
        from devflow.application.runs.admission import RunAdmission
        from devflow.runtime.ports.graph import GraphIdentity as LegacyGraphIdentity
        from devflow.agent.state.ports import GraphIdentity
        from devflow.runtime.ports.agent import AgentRuntime as LegacyAgentRuntime
        from devflow.agent.ports import AgentRuntime
        from devflow.runtime.ports.execution import ExecutionBackend as LegacyExecutionBackend
        from devflow.application.tool_execution.ports import ExecutionBackend
        from devflow.runtime.ports.backend_process import BackendProcessIdentity as LegacyBackendProcessIdentity
        from devflow.application.tool_execution.backend_process import BackendProcessIdentity
        from devflow.runtime.ports.validation_facts import EvidenceDocument as LegacyEvidenceDocument
        from devflow.tools.validation_facts import EvidenceDocument
        from devflow.runtime.ports.tools import ToolRef as LegacyToolRef
        from devflow.tools.types import ToolRef
        from devflow.runtime.ports.credentials import SecretValue as LegacySecretValue
        from devflow.application.common.credentials import SecretValue
        from devflow.runtime.ports.artifacts import ArtifactRef as LegacyArtifactRef
        from devflow.application.common.artifacts import ArtifactRef
        from devflow.runtime.ports.model import ModelBinding as LegacyModelBinding
        from devflow.application.models.ports import ModelBinding
        from devflow.runtime.ports.model_retry import RetryAfter as LegacyRetryAfter
        from devflow.application.models.retry import RetryAfter
        from devflow.runtime.ports.context import SourceVersion as LegacySourceVersion
        from devflow.context.ports import SourceVersion
        from devflow.runtime.ports.context_v2 import HistoricalRunResult as LegacyHistoricalRunResult
        from devflow.context.historical import HistoricalRunResult
        from devflow.runtime.ports.compaction_history import PreparedCompactionHistory as LegacyCompactionHistory
        from devflow.context.compaction_history_port import PreparedCompactionHistory
        from devflow.runtime.ports.compaction_summary import ParsedCompactionSummary as LegacyCompactionSummary
        from devflow.context.compaction_summary_port import ParsedCompactionSummary
        from devflow.runtime.ports.compaction_sources import PreparedCompactionSources as LegacyCompactionSources
        from devflow.context.compaction_source_ports import PreparedCompactionSources
        from devflow.runtime.ports.compaction_input import ParsedCompactionInput as LegacyCompactionInput
        from devflow.context.compaction_contracts import ParsedCompactionInput
        from devflow.runtime.ports.compaction_instruction import CompactionInstruction as LegacyCompactionInstruction
        from devflow.context.compaction_instruction_port import CompactionInstruction
        from devflow.runtime.ports.compaction_facts import LoadedCompactionFact as LegacyCompactionFact
        from devflow.context.compaction_fact_ports import LoadedCompactionFact
        from devflow.runtime.ports.compaction_selection import CompactionSourceSelection as LegacyCompactionSelection
        from devflow.context.compaction_selection_port import CompactionSourceSelection
        from devflow.runtime.ports.logical_model import PreparedLogicalModel as LegacyLogicalModel
        from devflow.agent.state.logical_model import PreparedLogicalModel
        from devflow.runtime.ports.compaction_successor import CompactionSuccessor as LegacyCompactionSuccessor
        from devflow.agent.state.compaction_successor import CompactionSuccessor
        from devflow.runtime.ports.compaction_fallback import CompactionFallback as LegacyCompactionFallback
        from devflow.agent.state.compaction_fallback import CompactionFallback
        from devflow.runtime.ports.role_preparation import StoppedRolePreparation as LegacyRolePreparation
        from devflow.agent.state.role_preparation import StoppedRolePreparation
        from devflow.runtime.ports.controlled_run import CONTROLLED_RUN_PROTOCOL as LegacyControlledProtocol
        from devflow.agent.state.controlled_run import CONTROLLED_RUN_PROTOCOL
        from devflow.runtime.ports.graph_recovery import UnenteredWaitProof as LegacyUnenteredWaitProof
        from devflow.agent.state.graph_recovery import UnenteredWaitProof
        from devflow.runtime.ports.resource_graph import ResourceBoundary as LegacyResourceBoundary
        from devflow.agent.state.resource import ResourceBoundary

        self.assertIs(LegacyAdmissionDenied, AdmissionDenied)
        self.assertIs(LegacyArtifactError, ArtifactError)
        self.assertIs(LegacyStorageError, StorageError)
        self.assertIs(LegacyFileSnapshot, FileSnapshot)
        self.assertIs(LegacyRunAdmission, RunAdmission)
        self.assertIs(LegacyGraphIdentity, GraphIdentity)
        self.assertIs(LegacyAgentRuntime, AgentRuntime)
        self.assertIs(LegacyExecutionBackend, ExecutionBackend)
        self.assertIs(LegacyBackendProcessIdentity, BackendProcessIdentity)
        self.assertIs(LegacyEvidenceDocument, EvidenceDocument)
        self.assertIs(LegacyToolRef, ToolRef)
        self.assertIs(LegacySecretValue, SecretValue)
        self.assertIs(LegacyArtifactRef, ArtifactRef)
        self.assertIs(LegacyModelBinding, ModelBinding)
        self.assertIs(LegacyRetryAfter, RetryAfter)
        self.assertIs(LegacySourceVersion, SourceVersion)
        self.assertIs(LegacyHistoricalRunResult, HistoricalRunResult)
        self.assertIs(LegacyCompactionHistory, PreparedCompactionHistory)
        self.assertIs(LegacyCompactionSummary, ParsedCompactionSummary)
        self.assertIs(LegacyCompactionSources, PreparedCompactionSources)
        self.assertIs(LegacyCompactionInput, ParsedCompactionInput)
        self.assertIs(LegacyCompactionInstruction, CompactionInstruction)
        self.assertIs(LegacyCompactionFact, LoadedCompactionFact)
        self.assertIs(LegacyCompactionSelection, CompactionSourceSelection)
        self.assertIs(LegacyLogicalModel, PreparedLogicalModel)
        self.assertIs(LegacyCompactionSuccessor, CompactionSuccessor)
        self.assertIs(LegacyCompactionFallback, CompactionFallback)
        self.assertIs(LegacyRolePreparation, StoppedRolePreparation)
        self.assertEqual(LegacyControlledProtocol, CONTROLLED_RUN_PROTOCOL)
        self.assertIs(LegacyUnenteredWaitProof, UnenteredWaitProof)
        self.assertIs(LegacyResourceBoundary, ResourceBoundary)

    def test_api_and_application_dependencies(self):
        from devflow.check_architecture import main

        self.assertEqual(main(), 0)

    def test_layer_guard_resolves_relative_and_nested_imports(self):
        from devflow.check_architecture import violations

        for package in ("devflow.api.routes", "devflow.application.runs"):
            for statement in (
                "import devflow.runtime.models as models",
                "from devflow import runtime",
                "from ... import infrastructure",
                "if TYPE_CHECKING:\n    from ...runtime import models",
                "def dispatch():\n    from devflow.infrastructure.sqlite import SqliteDatabase",
            ):
                with self.subTest(package=package, statement=statement):
                    self.assertTrue(violations(ast.parse(statement), package))
            self.assertEqual(violations(ast.parse("from . import local"), package), [])

    def test_layer_guard_covers_agent_tools_infrastructure_and_nested_memory_imports(self):
        from devflow.check_architecture import violations

        forbidden_imports = (
            ("devflow.agent.nodes", "from devflow.infrastructure.sqlite import SqliteDatabase"),
            ("devflow.agent.nodes", "from devflow.api.app import create_api_router"),
            ("devflow.infrastructure.sqlite", "from devflow.runtime.scheduler import RunScheduler"),
            ("devflow.infrastructure.sqlite", "from devflow.api.app import create_api_router"),
            ("devflow.tools.native", "from devflow.runtime.tools import ToolGateway"),
            ("devflow.tools.native", "from devflow.api.app import create_api_router"),
            ("devflow.api.routes", "from devflow.memory.layers import WorkingMemoryProjection"),
        )
        for package, statement in forbidden_imports:
            with self.subTest(package=package, statement=statement):
                self.assertTrue(violations(ast.parse(statement), package))

    def test_application_uses_canonical_graph_contracts(self):
        from devflow.agent.state.ports import GraphIdentity as CompatibilityGraphIdentity
        from devflow.application.runs.graph import GraphIdentity
        from devflow.check_architecture import violations

        self.assertIs(CompatibilityGraphIdentity, GraphIdentity)
        self.assertTrue(violations(ast.parse("from devflow.agent.state.ports import GraphIdentity"),
                                   "devflow.application.tool_execution"))

    def test_memory_workspace_version_compatibility_exports_infrastructure_adapter(self):
        from devflow.infrastructure.memory.workspace_version import WorkspaceMemoryVersions
        from devflow.memory.workspace_version import WorkspaceMemoryVersions as LegacyWorkspaceMemoryVersions

        self.assertIs(LegacyWorkspaceMemoryVersions, WorkspaceMemoryVersions)

    def test_api_does_not_import_private_sqlite_serialization(self):
        violations = []
        for source in (SOURCE_ROOT / "api").rglob("*.py"):
            text = source.read_text(encoding="utf-8")
            if "devflow.infrastructure.sqlite.database import _canonical_json" in text:
                violations.append(str(source.relative_to(SOURCE_ROOT)))
        self.assertEqual(violations, [])

    def test_api_observation_depends_on_application_read_port(self):
        api_root = SOURCE_ROOT / "api"
        violations = []
        for source in api_root.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "devflow.runtime.queries":
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{node.lineno}")
        self.assertEqual(violations, [])

    def test_workbench_api_depends_on_application_read_port(self):
        source = SOURCE_ROOT / "api" / "workbench.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertIn("devflow.application.workbench.queries", imports)
        self.assertNotIn("devflow.runtime.workbench", imports)

    def test_local_index_api_depends_on_application_management_port(self):
        source = SOURCE_ROOT / "api" / "local_index.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertIn("devflow.application.local_index.ports", imports)
        self.assertNotIn("devflow.runtime.local_index_management", imports)

    def test_api_uses_application_model_protocol(self):
        source = SOURCE_ROOT / "api" / "profiles.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertIn("devflow.application.models.protocol", imports)
        self.assertNotIn("devflow.runtime.models", imports)

    def test_profiles_api_does_not_depend_on_native_agent_catalog_implementation(self):
        source = SOURCE_ROOT / "api" / "profiles.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertNotIn("devflow.runtime.native_agent_catalog", imports)

    def test_workspace_validation_api_uses_application_policy_port(self):
        source = SOURCE_ROOT / "api" / "workspace_validation.py"
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertIn("devflow.application.workspace_validation.ports", imports)
        self.assertNotIn("devflow.runtime.workspace_validation", imports)

    def test_api_uses_public_lifecycle_execution_identity(self):
        violations = []
        for source in (SOURCE_ROOT / "api").rglob("*.py"):
            for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
                if "._execution" in line:
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])

    def test_api_does_not_cross_artifact_adapter_private_state(self):
        violations = []
        for source in (SOURCE_ROOT / "api").rglob("*.py"):
            for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
                if ("store._registry" in line or "_registry._database" in line
                        or "store._root" in line):
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])

    def test_api_does_not_cross_local_index_private_state(self):
        violations = []
        source = SOURCE_ROOT / "api" / "local_index.py"
        for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if "management._require_held" in line or "_runtime.lease" in line:
                violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])

    def test_api_does_not_cross_profile_private_state(self):
        violations = []
        source = SOURCE_ROOT / "api" / "profiles.py"
        for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if "intents._profile_loader" in line or "registry._source" in line:
                violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])

    def test_api_uses_health_capability_boundary(self):
        violations = []
        for source in (SOURCE_ROOT / "api").rglob("*.py"):
            for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
                if "from devflow.runtime.health import" in line:
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])

    def test_desktop_execution_does_not_construct_protection_adapters(self):
        source = SOURCE_ROOT / "runtime" / "desktop_execution.py"
        text = source.read_text(encoding="utf-8")
        for forbidden in (
            "ProtectionObjects(", "WorkspaceScanner(", "ShadowGitRepository(",
            "SqliteWorkspaceProtectionRepository(",
        ):
            self.assertNotIn(forbidden, text)
        bootstrap = (SOURCE_ROOT / "bootstrap.py").read_text(encoding="utf-8")
        for required in ("ProtectionObjects(", "WorkspaceScanner(", "ShadowGitRepository("):
            self.assertIn(required, bootstrap)

    def test_composition_adapters_are_constructed_only_by_bootstrap(self):
        root = SOURCE_ROOT
        forbidden = (
            "SqliteDatabase(", "LocalArtifactStore(", "WindowsExecutionBackend(",
            "ProtectionObjects(", "WorkspaceScanner(", "ShadowGitRepository(",
            "SqliteWorkspaceProtectionRepository(",
        )
        violations = []
        inspected_roots = (root / "api", root / "application", root / "tools", root / "agent")
        for inspected_root in inspected_roots:
            for source in inspected_root.rglob("*.py"):
                if "tests" in source.parts:
                    continue
                text = source.read_text(encoding="utf-8")
                for marker in forbidden:
                    if marker in text:
                        violations.append(f"{source.relative_to(root)}: {marker}")
        self.assertEqual(violations, [])

    def test_runtime_reuses_injected_artifact_registry(self):
        violations = []
        for source in (SOURCE_ROOT / "runtime").rglob("*.py"):
            for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
                if "SqliteArtifactRegistry(" in line:
                    violations.append(f"{source.relative_to(SOURCE_ROOT)}:{line_number}")
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
