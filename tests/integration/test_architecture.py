import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _forbidden_port_imports(source: str) -> tuple[str, ...]:
    forbidden = ("fastapi", "langgraph", "langchain", "deepagents", "openai", "httpx", "sqlite3", "ctypes",
                 "devflow.infrastructure")
    violations = []
    for node in ast.walk(ast.parse(source)):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        for module in modules:
            root = module.split(".", 1)[0]
            if (any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden)
                    or root.startswith(("langchain_", "deepagents_"))):
                violations.append(module)
    return tuple(violations)


class ArchitectureTests(unittest.TestCase):
    def test_public_ports_have_no_framework_or_adapter_dependencies(self):
        ports = ROOT / "backend" / "src" / "devflow" / "runtime" / "ports"
        for path in ports.glob("*.py"):
            with self.subTest(path=path.name):
                self.assertEqual(_forbidden_port_imports(path.read_text(encoding="utf-8")), ())

    def test_port_gate_rejects_framework_distribution_names_and_aliases(self):
        cases = {
            "import langchain_core.messages as messages": ("langchain_core.messages",),
            "from langchain_openai import ChatOpenAI": ("langchain_openai",),
            "from langchain_text_splitters import RecursiveCharacterTextSplitter": ("langchain_text_splitters",),
            "import deepagents, deepagents.backends": ("deepagents", "deepagents.backends"),
            "from deepagents_cli import main": ("deepagents_cli",),
            "if TYPE_CHECKING:\n    from langchain_core.runnables import Runnable": ("langchain_core.runnables",),
            "import sqlite3 as storage\nfrom devflow.infrastructure.sqlite import SqliteDatabase":
                ("sqlite3", "devflow.infrastructure.sqlite"),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(_forbidden_port_imports(source), expected)

    def test_port_gate_allows_plain_types_and_unrelated_names(self):
        source = ("from dataclasses import dataclass\nfrom typing import Protocol\n"
                  "from devflow.application.runs.graph import GraphIdentity\n"
                  "import langchainish, deepagent\n")
        self.assertEqual(_forbidden_port_imports(source), ())

    def test_production_does_not_import_test_adapters(self):
        source = ROOT / "backend" / "src" / "devflow"
        for path in source.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = []
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [node.module or ""]
                for module in modules:
                    self.assertFalse(module == "tests" or module.startswith("tests."), str(path))
