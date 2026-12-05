import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class ArchitectureTests(unittest.TestCase):
    def test_public_ports_have_no_framework_or_adapter_dependencies(self):
        ports = ROOT / "backend" / "src" / "devflow" / "runtime" / "ports"
        forbidden = ("fastapi", "langgraph", "langchain", "openai", "httpx", "sqlite3", "ctypes", "devflow.infrastructure")
        for path in ports.glob("*.py"):
            with self.subTest(path=path.name):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    modules = []
                    if isinstance(node, ast.Import):
                        modules = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        modules = [node.module or ""]
                    for module in modules:
                        self.assertFalse(any(module == prefix or module.startswith(prefix + ".")
                                             for prefix in forbidden), module)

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
