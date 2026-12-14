"""Dependency direction checks for application modules."""

import ast
from pathlib import Path
import unittest


APPLICATION_ROOT = Path(__file__).resolve().parents[2] / "backend" / "src" / "devflow" / "application"


class ApplicationLayeringTests(unittest.TestCase):
    def test_application_modules_do_not_import_infrastructure(self):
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
                    if (module == "devflow.runtime" or module.startswith("devflow.runtime.")) and not module.startswith(
                            "devflow.runtime.ports"):
                        violations.append(f"{source.relative_to(APPLICATION_ROOT)}:{node.lineno}: {module}")

        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
