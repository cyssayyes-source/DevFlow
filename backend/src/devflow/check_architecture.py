"""Check import direction across the backend's primary architectural layers."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import sys


_FORBIDDEN_BY_LAYER = {
    "devflow.skills": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.context": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.runtime": {"devflow.api"},
    "devflow.api": {"devflow.infrastructure", "devflow.runtime", "devflow.memory"},
    "devflow.application": {"devflow.api", "devflow.infrastructure", "devflow.runtime", "devflow.agent.state.ports"},
    "devflow.agent": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.infrastructure": {"devflow.api", "devflow.runtime"},
    "devflow.workspaces": {
        "devflow.api", "devflow.application", "devflow.infrastructure", "devflow.runtime",
        "devflow.agent", "devflow.tools",
    },
    "devflow.tools": {"devflow.api", "devflow.runtime"},
}


def violations(tree: ast.AST, package: str) -> list[tuple[int, str]]:
    """Check imports at every nesting level, including type-only references."""
    forbidden = next(
        (modules for layer, modules in _FORBIDDEN_BY_LAYER.items()
         if package == layer or package.startswith(layer + ".")),
        {"devflow.infrastructure", "devflow.runtime"},
    )
    forbidden = forbidden | {"devflow.bootstrap"}
    result: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            # Include imported children so "from devflow.agent.state import ports"
            # cannot bypass a boundary defined on the child module.
            modules = [base, *(f"{base}.{alias.name}" for alias in node.names)]
        else:
            continue
        for module in modules:
            if any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden):
                result.append((node.lineno, module))
                if isinstance(node, ast.ImportFrom) and module == base:
                    break
    return result


def main() -> int:
    root = Path(__file__).parent
    errors: list[str] = []
    for namespace in _FORBIDDEN_BY_LAYER:
        layer = namespace.removeprefix("devflow.")
        for source in sorted((root / layer).rglob("*.py")):
            package = ".".join(("devflow", *source.parent.relative_to(root).parts))
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for line, module in violations(tree, package):
                errors.append(f"{source}:{line}: forbidden {layer} dependency {module}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Backend dependency boundaries passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
