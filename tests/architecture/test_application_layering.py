"""Dependency direction checks for application modules."""

import ast
from pathlib import Path
import unittest


APPLICATION_ROOT = Path(__file__).resolve().parents[2] / "backend" / "src" / "devflow" / "application"
SOURCE_ROOT = APPLICATION_ROOT.parent


class ApplicationLayeringTests(unittest.TestCase):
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

    def test_application_modules_follow_dependency_direction(self):
        violations: list[str] = []
        for source in APPLICATION_ROOT.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                modules = ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                if isinstance(node, ast.Import):
                    modules.extend(alias.name for alias in node.names)
                for module in modules:
                    if module == "devflow.infrastructure" or module.startswith("devflow.infrastructure."):
                        violations.append(f"{source.relative_to(APPLICATION_ROOT)}:{node.lineno}: {module}")
                    if module == "devflow.runtime" or module.startswith("devflow.runtime."):
                        violations.append(f"{source.relative_to(APPLICATION_ROOT)}:{node.lineno}: {module}")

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


if __name__ == "__main__":
    unittest.main()
