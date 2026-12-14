"""Telemetry SDKs stay outside public ports, graphs and provider adapters."""

import ast
from pathlib import Path
import unittest


class TelemetryArchitectureTests(unittest.TestCase):
    def test_graph_provider_and_ports_do_not_import_telemetry_sdks(self):
        root = Path(__file__).resolve().parents[2] / "backend/src/devflow"
        paths = [root / "runtime/ports", root / "agent", root / "infrastructure/models"]
        for directory in paths:
            for path in directory.rglob("*.py"):
                if path in {
                    root / "runtime/ports/telemetry.py",
                    root / "runtime/ports/telemetry_product.py",
                }:
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    imports = []
                    if isinstance(node, ast.Import):
                        imports = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        imports = [node.module or ""]
                    for name in imports:
                        self.assertFalse(name.split(".")[0] in {"langfuse", "opentelemetry"}, str(path))
                        self.assertFalse(name.startswith("devflow.integrations.telemetry"), str(path))

    def test_pure_projector_has_no_storage_artifact_or_external_capabilities(self):
        root = Path(__file__).resolve().parents[2] / "backend/src/devflow"
        tree = ast.parse((root / "runtime/telemetry.py").read_text(encoding="utf-8"))
        allowed = {"__future__", "collections", "dataclasses", "datetime", "hashlib", "json", "re", "typing"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], allowed)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                self.assertTrue(
                    module in {"devflow.runtime.ports.telemetry", "devflow.integrations.telemetry.ports"}
                    or module.split(".")[0] in allowed,
                    module,
                )
