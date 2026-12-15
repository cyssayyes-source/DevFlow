"""Check dependency boundaries for the incrementally migrated API routes."""

from __future__ import annotations

import ast
from pathlib import Path
import sys


_FORBIDDEN_ROUTE_PREFIXES = ("devflow.infrastructure",)
_FORBIDDEN_API_PREFIXES = ("devflow.infrastructure", "devflow.runtime.desktop_runtime")
_FORBIDDEN_APPLICATION_PREFIXES = ("devflow.infrastructure",)
_FORBIDDEN_API_AGGREGATES = ("devflow.memory",)


def _imported_modules(tree: ast.AST) -> list[tuple[int, str]]:
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imports.append((node.lineno, node.module))
    return imports


def main() -> int:
    route_root = Path(__file__).parent / "api" / "routes"
    application_root = Path(__file__).parent / "application"
    api_root = Path(__file__).parent / "api"
    violations: list[str] = []
    for source in sorted(route_root.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for line, module in _imported_modules(tree):
            if module.startswith(_FORBIDDEN_ROUTE_PREFIXES):
                violations.append(f"{source}:{line}: forbidden route-layer dependency {module}")
    for source in sorted(api_root.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for line, module in _imported_modules(tree):
            if module.startswith(_FORBIDDEN_API_PREFIXES):
                violations.append(f"{source}:{line}: forbidden API dependency {module}")
            elif module in _FORBIDDEN_API_AGGREGATES:
                violations.append(f"{source}:{line}: forbidden API aggregate dependency {module}")

    for source in sorted(application_root.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for line, module in _imported_modules(tree):
            if module.startswith(_FORBIDDEN_APPLICATION_PREFIXES):
                violations.append(f"{source}:{line}: forbidden application dependency {module}")
            elif module == "devflow.runtime" or module.startswith("devflow.runtime."):
                violations.append(f"{source}:{line}: forbidden application dependency {module}")
    if violations:
        print("\n".join(violations), file=sys.stderr)
        return 1
    print("API route dependency boundaries passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
