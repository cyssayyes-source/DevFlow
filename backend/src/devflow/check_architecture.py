"""Check dependency boundaries for the incrementally migrated API routes."""

from __future__ import annotations

import ast
from pathlib import Path
import sys


_FORBIDDEN_PREFIXES = ("devflow.infrastructure",)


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
    violations: list[str] = []
    for source in sorted(route_root.rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for line, module in _imported_modules(tree):
            if module.startswith(_FORBIDDEN_PREFIXES):
                violations.append(f"{source}:{line}: forbidden route-layer dependency {module}")
    if violations:
        print("\n".join(violations), file=sys.stderr)
        return 1
    print("API route dependency boundaries passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
