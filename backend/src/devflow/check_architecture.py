"""Check dependency boundaries for the API and application packages."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import sys


_FORBIDDEN = {"devflow.infrastructure", "devflow.runtime"}


def violations(tree: ast.AST, package: str) -> list[tuple[int, str]]:
    """Check imports at every nesting level, including type-only references."""
    result: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            modules = [f"{base}.{alias.name}" for alias in node.names] if base == "devflow" else [base]
        else:
            continue
        for module in modules:
            prefix = ".".join(module.split(".")[:2])
            if prefix in _FORBIDDEN or (package.startswith("devflow.api") and module == "devflow.memory"):
                result.append((node.lineno, module))
    return result


def main() -> int:
    root = Path(__file__).parent
    errors: list[str] = []
    for layer in ("api", "application"):
        for source in sorted((root / layer).rglob("*.py")):
            package = ".".join(("devflow", *source.parent.relative_to(root).parts))
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for line, module in violations(tree, package):
                errors.append(f"{source}:{line}: forbidden {layer} dependency {module}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("API and application dependency boundaries passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
